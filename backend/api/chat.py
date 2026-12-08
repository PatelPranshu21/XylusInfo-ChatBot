import logging
import uuid
from typing import List, Optional, Dict, Any
from datetime import datetime
from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session

from backend.database.postgres import get_db
from backend.database.models import Website, Conversation, Message, CrawlJob
from backend.database.qdrant import qdrant_service
from backend.security.authentication import verify_session_token
from backend.security.rate_limiter import rate_limit_chat
from backend.rag.resources import (
    extract_verified_resources,
    resolve_website_support_url,
    should_show_support_cta,
)
from backend.graph.workflow import run_chatbot_workflow

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/chat", tags=["Conversational Chat"])


class ChatMessageRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000, example="What are the admission requirements?")
    session_token: str = Field(..., example="eyJhbGciOiJIUzI1NiIsIn...")


class SourceCitation(BaseModel):
    document_name: Optional[str] = None
    page_number: Optional[int] = None
    source_url: Optional[str] = None
    score: Optional[float] = None


class ResourceLink(BaseModel):
    title: str
    url: str
    source: Optional[str] = None


class DocImage(BaseModel):
    url: str
    alt: str = "Documentation screenshot"
    source_url: Optional[str] = None


class ChatMessageResponse(BaseModel):
    answer: str
    sources: List[SourceCitation]
    doc_images: List[DocImage] = []
    helpful_resources: List[ResourceLink] = []
    youtube_videos: List[ResourceLink] = []
    support_url: Optional[str] = None
    show_support_cta: bool = False
    show_support_form: bool = False
    detected_plugin: Optional[str] = None
    created_at: Optional[datetime] = None
    session_id: str
    conversation_id: str
    error_code: Optional[str] = None


class ConversationSummary(BaseModel):
    session_id: str
    title: str
    preview: str
    last_message_at: datetime
    message_count: int


class ConversationListResponse(BaseModel):
    website_name: str
    conversations: List[ConversationSummary]


class ConversationSearchHit(BaseModel):
    session_id: str
    title: str
    snippet: str
    date: datetime


class ConversationSearchResponse(BaseModel):
    query: str
    results: List[ConversationSearchHit]


class HistoryMessage(BaseModel):
    id: uuid.UUID
    role: str
    content: str
    sources: Optional[List[Dict[str, Any]]] = None
    doc_images: List[DocImage] = []
    helpful_resources: List[ResourceLink] = []
    youtube_videos: List[ResourceLink] = []
    support_url: Optional[str] = None
    show_support_cta: bool = False
    created_at: datetime

    class Config:
        from_attributes = True


class ChatHistoryResponse(BaseModel):
    session_id: str
    website_name: str
    messages: List[HistoryMessage]


@router.post(
    "/message",
    response_model=ChatMessageResponse,
    summary="Send a chat message via LangGraph workflow",
)
async def send_message(
    request: Request,
    payload: ChatMessageRequest,
    db: Session = Depends(get_db),
):
    """
    Main chat endpoint called by the JavaScript widget.
    Validates scoped session token, enforces tenant boundary, applies rate limits,
    runs LangGraph RAG workflow, persists conversation and messages in PostgreSQL,
    and returns grounded answer with source citations.
    """
    # 0. Enforce rate limiting
    await rate_limit_chat(request, payload.session_token)

    # 0.5 Ensure local embedding model startup pre-warm has completed before handling chat
    from backend.ingestion.embeddings import embedding_service
    if not embedding_service.is_ready:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The AI assistant is warming up. Please try again in a few seconds.",
        )

    # 1. Validate scoped session token
    token_payload = verify_session_token(payload.session_token)
    website_id_str = token_payload.get("sub")
    session_id = token_payload.get("sid")
    visitor_id = (token_payload.get("vid") or "").strip() or None

    if not website_id_str or not session_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed session token missing tenant subject or session ID.",
        )

    try:
        w_uuid = uuid.UUID(website_id_str)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid website ID in token.")

    # 2. Verify website exists and is active
    website = db.query(Website).filter(Website.id == w_uuid).first()
    if not website or website.status != "active":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Chatbot is inactive for this website.",
        )

    # 3. Get or create conversation record isolated strictly by website_id AND session_id
    conversation = (
        db.query(Conversation)
        .filter(
            Conversation.website_id == w_uuid,
            Conversation.session_id == session_id,
        )
        .first()
    )
    if not conversation:
        initial_title = payload.message.strip()[:80]
        conversation = Conversation(
            id=uuid.uuid4(),
            website_id=w_uuid,
            session_id=session_id,
            visitor_id=visitor_id,
            title=initial_title,
        )
        db.add(conversation)
        db.commit()
        db.refresh(conversation)
    else:
        changed = False
        if visitor_id and not conversation.visitor_id:
            conversation.visitor_id = visitor_id
            changed = True
        if not conversation.title:
            conversation.title = payload.message.strip()[:80]
            changed = True
        if changed:
            db.commit()

    # 4. Fetch past messages for conversational history
    past_messages = (
        db.query(Message)
        .filter(Message.conversation_id == conversation.id)
        .order_by(Message.created_at.asc())
        .limit(10)
        .all()
    )
    history_list = [{"role": m.role, "content": m.content} for m in past_messages]

    # 5. Persist user question & reset transcript inactivity/close finalization timer
    from datetime import timezone as _tz
    now_utc = datetime.now(_tz.utc)
    conversation.last_activity_at = now_utc
    if conversation.transcript_status == "pending_finalization":
        conversation.transcript_status = "active"
        conversation.transcript_scheduled_at = None
    if not conversation.customer_email and visitor_id:
        from backend.database.models import Visitor
        vis_rec = (
            db.query(Visitor)
            .filter(Visitor.website_id == w_uuid, Visitor.visitor_id == visitor_id)
            .first()
        )
        if vis_rec and vis_rec.email:
            conversation.customer_email = vis_rec.email

    user_msg = Message(
        id=uuid.uuid4(),
        conversation_id=conversation.id,
        role="user",
        content=payload.message.strip(),
    )
    db.add(user_msg)
    db.commit()

    # 5.2 Deterministic human-support escalation intent check (zero extra LLM call)
    from backend.api.support import is_human_support_intent
    if is_human_support_intent(payload.message.strip()):
        from backend.rag.plugin_aliases import resolve_plugin_reference
        ref = resolve_plugin_reference(payload.message.strip(), history_list)
        resolved_list = ref.get("resolved_plugins") or []
        detected_plugin = resolved_list[0] if len(resolved_list) == 1 else None
        support_prompt_answer = (
            "Our support team can help with this. "
            "Please share a few details in the form below so we can look into it."
        )
        assistant_msg = Message(
            id=uuid.uuid4(),
            conversation_id=conversation.id,
            role="assistant",
            content=support_prompt_answer,
            sources=[],
            resources_meta={"show_support_form": True, "detected_plugin": detected_plugin},
        )
        db.add(assistant_msg)
        db.commit()
        db.refresh(assistant_msg)
        return ChatMessageResponse(
            answer=support_prompt_answer,
            sources=[],
            doc_images=[],
            helpful_resources=[],
            youtube_videos=[],
            support_url=resolve_website_support_url(db, website),
            show_support_cta=False,
            show_support_form=True,
            detected_plugin=detected_plugin,
            created_at=assistant_msg.created_at,
            session_id=session_id,
            conversation_id=str(conversation.id),
        )

    # 5.5 Check if website knowledge is still being prepared by an active crawl job
    active_crawl = (
        db.query(CrawlJob)
        .filter(
            CrawlJob.website_id == w_uuid,
            CrawlJob.status.in_(["pending", "crawling", "processing"]),
        )
        .first()
    )
    chunk_count = qdrant_service.count_website_chunks(str(w_uuid))
    if chunk_count == 0 and active_crawl:
        answer_text = (
            f"I am currently crawling and indexing the {website.website_name} knowledge base. "
            "Please give me a moment to finish learning the content and ask again shortly!"
        )
        assistant_msg = Message(
            id=uuid.uuid4(),
            conversation_id=conversation.id,
            role="assistant",
            content=answer_text,
            sources=[],
        )
        db.add(assistant_msg)
        db.commit()
        db.refresh(assistant_msg)

        return ChatMessageResponse(
            answer=answer_text,
            sources=[],
            created_at=assistant_msg.created_at,
            session_id=session_id,
            conversation_id=str(conversation.id),
        )

    # 6. Execute LangGraph workflow
    workflow_output = run_chatbot_workflow(
        website_id=str(w_uuid),
        website_name=website.website_name,
        session_id=session_id,
        user_question=payload.message.strip(),
        conversation_history=history_list,
        system_prompt_override=website.system_prompt_override,
        industry=getattr(website, "industry", "General"),
        chatbot_purpose=getattr(website, "chatbot_purpose", "Customer Support & Product Guidance"),
        response_tone=getattr(website, "response_tone", "Professional, friendly, and helpful"),
        escalation_contact=getattr(website, "escalation_contact", None),
        business_rules=getattr(website, "business_rules", []),
    )

    answer_text = workflow_output.get("answer", "")
    sources_data = workflow_output.get("sources", [])
    raw_doc_images = workflow_output.get("doc_images") or []
    classification = workflow_output.get("classification", "website_specific")
    llm_error_code = workflow_output.get("llm_error_code")

    # Never attach knowledge-base resources, screenshots, or support CTA to purely conversational intents
    if classification in ("greeting", "small_talk_wellbeing", "small_talk_activity", "thanks", "farewell") or llm_error_code:
        helpful_docs, youtube_vids = [], []
        doc_images_data: List[Dict[str, Any]] = []
        support_url = None
        show_support = False
    else:
        helpful_docs, youtube_vids = extract_verified_resources(
            sources=sources_data,
            website_domain=website.domain,
            user_question=payload.message.strip(),
            answer_text=answer_text,
        )
        seen_img_urls = set()
        doc_images_data = []
        for img in raw_doc_images:
            if not isinstance(img, dict):
                continue
            img_url = (img.get("url") or "").strip()
            if not img_url.startswith(("http://", "https://")) or img_url in seen_img_urls:
                continue
            seen_img_urls.add(img_url)
            doc_images_data.append({
                "url": img_url,
                "alt": (img.get("alt") or "Documentation screenshot").strip()[:160],
                "source_url": (img.get("source_url") or "").strip() or None,
            })
            if len(doc_images_data) >= 2:
                break
        support_url = resolve_website_support_url(db, website)
        show_support = should_show_support_cta(answer_text, sources_data)

    resources_meta_payload = {
        "doc_images": doc_images_data,
        "helpful_resources": helpful_docs,
        "youtube_videos": youtube_vids,
        "support_url": support_url,
        "show_support_cta": show_support,
    }

    # 7. Persist assistant response with sources and verified resource metadata
    assistant_msg = Message(
        id=uuid.uuid4(),
        conversation_id=conversation.id,
        role="assistant",
        content=answer_text,
        sources=sources_data,
        resources_meta=resources_meta_payload,
    )
    db.add(assistant_msg)
    db.commit()
    db.refresh(assistant_msg)

    formatted_sources = [
        SourceCitation(
            document_name=s.get("document_name"),
            page_number=s.get("page_number"),
            source_url=s.get("source_url"),
            score=s.get("score"),
        )
        for s in sources_data
    ]

    return ChatMessageResponse(
        answer=answer_text,
        sources=formatted_sources,
        doc_images=[DocImage(**img) for img in doc_images_data],
        helpful_resources=[ResourceLink(**d) for d in helpful_docs],
        youtube_videos=[ResourceLink(**v) for v in youtube_vids],
        support_url=support_url,
        show_support_cta=show_support,
        created_at=assistant_msg.created_at,
        session_id=session_id,
        conversation_id=str(conversation.id),
        error_code=llm_error_code,
    )


def _extract_bearer_token(authorization: Optional[str]) -> str:
    """Extract JWT from 'Authorization: Bearer <token>' header without query-string fallback."""
    if not authorization or not isinstance(authorization, str):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization Bearer token.",
        )
    parts = authorization.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Authorization header format. Expected 'Bearer <token>'.",
        )
    return parts[1].strip()


def _parse_website_uuid(website_id_str: Optional[str]) -> uuid.UUID:
    """Validate and convert tenant website_id claim to UUID without exposing internal errors."""
    if not website_id_str or not isinstance(website_id_str, str):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed session token: missing tenant identifier.",
        )
    try:
        return uuid.UUID(website_id_str.strip())
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid website identifier format in session token.",
        )


def _format_transcript_text(website_name: str, conversation: Conversation, messages: List[Message]) -> str:
    """Format a clean, plain-text conversation transcript without internal metadata or secrets."""
    start_str = conversation.created_at.strftime("%Y-%m-%d %H:%M UTC") if conversation.created_at else "Unknown"
    lines = [
        f"{website_name} - Conversation Transcript",
        f"Started: {start_str}",
        "=" * 56,
        "",
    ]
    for m in messages:
        role_label = "Customer" if m.role == "user" else f"{website_name} Assistant"
        ts = m.created_at.strftime("%Y-%m-%d %H:%M:%S UTC") if m.created_at else ""
        lines.append(f"[{ts}] {role_label}:")
        lines.append((m.content or "").strip())
        lines.append("")
    return "\n".join(lines).strip() + "\n"


@router.get(
    "/conversations",
    response_model=ConversationListResponse,
    summary="List previous conversations for the current visitor and website",
)
def list_visitor_conversations(
    authorization: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """Return previous conversations scoped strictly to (website_id, visitor_id) via Bearer token."""
    token = _extract_bearer_token(authorization)
    token_payload = verify_session_token(token)
    w_uuid = _parse_website_uuid(token_payload.get("sub"))
    visitor_id = (token_payload.get("vid") or "").strip()

    website = db.query(Website).filter(Website.id == w_uuid).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found.")

    if not visitor_id:
        return ConversationListResponse(website_name=website.website_name, conversations=[])

    convs = (
        db.query(Conversation)
        .filter(
            Conversation.website_id == w_uuid,
            Conversation.visitor_id == visitor_id,
        )
        .order_by(Conversation.updated_at.desc())
        .limit(50)
        .all()
    )
    if not convs:
        return ConversationListResponse(website_name=website.website_name, conversations=[])

    # Single batched query for all messages in these conversations (eliminates N+1 queries)
    conv_ids = [c.id for c in convs]
    all_msgs = (
        db.query(Message)
        .filter(Message.conversation_id.in_(conv_ids))
        .order_by(Message.created_at.asc())
        .all()
    )
    msgs_by_conv: Dict[uuid.UUID, List[Message]] = {}
    for m in all_msgs:
        msgs_by_conv.setdefault(m.conversation_id, []).append(m)

    items: List[ConversationSummary] = []
    for conv in convs:
        msgs = msgs_by_conv.get(conv.id, [])
        if not msgs:
            continue
        first_user = next((m.content for m in msgs if m.role == "user"), msgs[0].content)
        last_msg = msgs[-1]
        title = (conv.title or first_user or "Conversation").strip()[:80]
        preview = (last_msg.content or "").strip().replace("\n", " ")[:120]
        items.append(
            ConversationSummary(
                session_id=conv.session_id,
                title=title,
                preview=preview,
                last_message_at=last_msg.created_at,
                message_count=len(msgs),
            )
        )

    return ConversationListResponse(website_name=website.website_name, conversations=items)


@router.get(
    "/conversations/search",
    response_model=ConversationSearchResponse,
    summary="Search current visitor's previous conversations using PostgreSQL",
)
def search_visitor_conversations(
    q: str = Query(..., min_length=1, max_length=200),
    authorization: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """Keyword search across messages belonging ONLY to (website_id, visitor_id) via Bearer token."""
    token = _extract_bearer_token(authorization)
    token_payload = verify_session_token(token)
    w_uuid = _parse_website_uuid(token_payload.get("sub"))
    visitor_id = (token_payload.get("vid") or "").strip()
    query_clean = q.strip()

    if not visitor_id or not query_clean:
        return ConversationSearchResponse(query=query_clean, results=[])

    pattern = f"%{query_clean}%"

    matches = (
        db.query(Message, Conversation)
        .join(Conversation, Message.conversation_id == Conversation.id)
        .filter(
            Conversation.website_id == w_uuid,
            Conversation.visitor_id == visitor_id,
            Message.content.ilike(pattern),
        )
        .order_by(Message.created_at.desc())
        .limit(30)
        .all()
    )

    seen_sessions = set()
    hits: List[ConversationSearchHit] = []
    for msg, conv in matches:
        if conv.session_id in seen_sessions:
            continue
        seen_sessions.add(conv.session_id)
        text = (msg.content or "").strip().replace("\n", " ")
        idx = text.lower().find(query_clean.lower())
        if idx != -1:
            start = max(0, idx - 35)
            end = min(len(text), idx + len(query_clean) + 65)
            snippet = ("..." if start > 0 else "") + text[start:end] + ("..." if end < len(text) else "")
        else:
            snippet = text[:120]
        hits.append(
            ConversationSearchHit(
                session_id=conv.session_id,
                title=(conv.title or "Conversation")[:80],
                snippet=snippet,
                date=msg.created_at,
            )
        )

    return ConversationSearchResponse(query=query_clean, results=hits)


@router.get(
    "/conversations/{session_id}/transcript",
    summary="Download clean plain-text transcript for an owned conversation",
)
def download_conversation_transcript(
    session_id: str,
    authorization: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """Validate (website_id, visitor_id/session_id) ownership via Bearer token and return .txt transcript."""
    token = _extract_bearer_token(authorization)
    token_payload = verify_session_token(token)
    w_uuid = _parse_website_uuid(token_payload.get("sub"))
    token_session_id = token_payload.get("sid")
    visitor_id = (token_payload.get("vid") or "").strip()

    website = db.query(Website).filter(Website.id == w_uuid).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found.")

    conversation = (
        db.query(Conversation)
        .filter(
            Conversation.website_id == w_uuid,
            Conversation.session_id == session_id,
        )
        .first()
    )
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found.")

    owns_by_session = token_session_id == session_id
    owns_by_visitor = bool(visitor_id and conversation.visitor_id and conversation.visitor_id == visitor_id)
    if not (owns_by_session or owns_by_visitor):
        raise HTTPException(status_code=403, detail="You do not have access to this conversation.")

    messages = (
        db.query(Message)
        .filter(Message.conversation_id == conversation.id)
        .order_by(Message.created_at.asc())
        .all()
    )
    transcript = _format_transcript_text(website.website_name, conversation, messages)
    date_tag = (conversation.created_at or datetime.utcnow()).strftime("%Y-%m-%d")
    filename = f"conversation-transcript-{date_tag}.txt"

    return PlainTextResponse(
        content=transcript,
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get(
    "/history/{session_id}",
    response_model=ChatHistoryResponse,
    summary="Get conversation history for a session",
)
def get_chat_history(
    session_id: str,
    authorization: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """Retrieve message history for an active session with tenant and visitor verification via Bearer token."""
    token = _extract_bearer_token(authorization)
    token_payload = verify_session_token(token)
    w_uuid = _parse_website_uuid(token_payload.get("sub"))
    token_session_id = token_payload.get("sid")
    visitor_id = (token_payload.get("vid") or "").strip()

    website = db.query(Website).filter(Website.id == w_uuid).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found.")

    conversation = (
        db.query(Conversation)
        .filter(
            Conversation.website_id == w_uuid,
            Conversation.session_id == session_id,
        )
        .first()
    )

    if not conversation:
        if token_session_id != session_id:
            raise HTTPException(status_code=403, detail="Session ID does not match token.")
        return ChatHistoryResponse(
            session_id=session_id,
            website_name=website.website_name,
            messages=[],
        )

    owns_by_session = token_session_id == session_id
    owns_by_visitor = bool(visitor_id and conversation.visitor_id and conversation.visitor_id == visitor_id)
    if not (owns_by_session or owns_by_visitor):
        raise HTTPException(status_code=403, detail="Session ID does not match token or visitor.")

    messages = (
        db.query(Message)
        .filter(Message.conversation_id == conversation.id)
        .order_by(Message.created_at.asc())
        .all()
    )

    history_items: List[HistoryMessage] = []
    for m in messages:
        r_docs: List[ResourceLink] = []
        r_vids: List[ResourceLink] = []
        r_images: List[DocImage] = []
        r_support_url: Optional[str] = None
        r_show_cta = False
        if m.role == "assistant":
            meta = getattr(m, "resources_meta", None)
            if isinstance(meta, dict):
                r_docs = [ResourceLink(**d) for d in (meta.get("helpful_resources") or []) if isinstance(d, dict) and d.get("url")]
                r_vids = [ResourceLink(**v) for v in (meta.get("youtube_videos") or []) if isinstance(v, dict) and v.get("url")]
                r_images = [
                    DocImage(
                        url=img["url"],
                        alt=img.get("alt") or "Documentation screenshot",
                        source_url=img.get("source_url"),
                    )
                    for img in (meta.get("doc_images") or [])
                    if isinstance(img, dict) and isinstance(img.get("url"), str) and img["url"].startswith(("http://", "https://"))
                ][:2]
                r_support_url = meta.get("support_url")
                r_show_cta = bool(meta.get("show_support_cta", False))
            elif m.sources:
                # Backward compatibility for older messages persisted before resources_meta existed
                old_docs, old_vids = extract_verified_resources(m.sources, website_domain=website.domain)
                r_docs = [ResourceLink(**d) for d in old_docs]
                r_vids = [ResourceLink(**v) for v in old_vids]
        history_items.append(
            HistoryMessage(
                id=str(m.id),
                role=m.role,
                content=m.content,
                sources=m.sources,
                doc_images=r_images,
                helpful_resources=r_docs,
                youtube_videos=r_vids,
                support_url=r_support_url,
                show_support_cta=r_show_cta,
                created_at=m.created_at,
            )
        )

    return ChatHistoryResponse(
        session_id=session_id,
        website_name=website.website_name,
        messages=history_items,
    )
