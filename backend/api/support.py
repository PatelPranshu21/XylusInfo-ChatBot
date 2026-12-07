"""
Smart Human Support Request API & Persistent Chat Transcript Session Events.
"""
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.config import settings
from backend.database.models import Conversation, SupportRequest, Visitor, Website
from backend.database.postgres import get_db
from backend.security.authentication import verify_session_token
from backend.services.email_service import build_support_notification_email
from backend.services.transcript_worker import enqueue_email_idempotent

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Support & Transcripts"])

_EMAIL_REGEX = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$")

# Explicit human-support escalation intent patterns (never triggered by normal Q&A or vague "not working")
_HUMAN_SUPPORT_PATTERNS = (
    r"\bcontact\s+(?:human\s+)?support\b",
    r"\bneed\s+(?:a\s+)?human\b",
    r"\btalk\s+to\s+(?:a\s+)?(?:human|agent|person|support|representative|someone)\b",
    r"\bspeak\s+(?:to|with)\s+(?:a\s+)?(?:human|agent|person|support|representative|someone)\b",
    r"\braise\s+(?:a\s+)?(?:support\s+)?ticket\b",
    r"\bopen\s+(?:a\s+)?(?:support\s+)?ticket\b",
    r"\bcreate\s+(?:a\s+)?(?:support\s+)?ticket\b",
    r"\bsubmit\s+(?:a\s+)?(?:support\s+)?(?:ticket|request)\b",
    r"\bsupport\s+(?:form|ticket)\b",
    r"\bhuman\s+(?:support|help|assistance|agent)\b",
    r"\bteam\s+to\s+contact\s+me\b",
    r"\bsomeone\s+from\s+your\s+team\b",
    r"\btried\s+everything\b.*\bstill\b",
    r"\bescalate\b.*\bsupport\b",
)

# Multi-signal persistent unresolved technical issue detectors (>= 2 distinct categories -> escalate)
_REPEATED_TROUBLESHOOTING_PATTERNS = (
    r"\btried\b.{0,40}\b(?:several|multiple|many)\s+times\b",
    r"\balready\s+tried\b",
    r"\btried\s+again\b",
    r"\bcleared\s+(?:my\s+)?(?:browser\s+)?cache\b",
    r"\breinstall(?:ed|ing)\b",
    r"\bafter\s+(?:several|multiple)\s+attempts\b",
)
_PERSISTENT_FAILURE_PATTERNS = (
    r"\b(?:issue|problem)\s+(?:still\s+)?persists?\b",
    r"\bstill\s+persists?\b",
    r"\bstill\s+(?:not\s+saving|not\s+working|doesn't\s+work|does\s+not\s+work|failing)\b",
    r"\b(?:settings?|changes?)\s+(?:are\s+)?not\s+(?:being\s+)?saved\b",
    r"\b(?:won't|will\s+not)\s+save\b",
    r"\bkeeps\s+failing\b",
)
_BLOCKED_USAGE_PATTERNS = (
    r"\bunable\s+to\s+use\b",
    r"\b(?:can't|cannot)\s+use\b",
    r"\bcompletely\s+broken\b",
    r"\bunusable\b",
)


def is_human_support_intent(message: str) -> bool:
    """
    Deterministic intent detector for human-support escalation:
    1. Explicit requests for human support / tickets.
    2. Persistent unresolved technical issues (>= 2 distinct signals across repeated
       troubleshooting attempts, persistent failure/settings not saving, and blocked usage).
    Normal plugin questions, single-symptom troubleshooting, and vague 'it's not working'
    messages return False so they receive documentation or a short diagnostic question first.
    """
    q = (message or "").strip().lower()
    if not q or len(q) < 6:
        return False
    if any(re.search(pat, q) for pat in _HUMAN_SUPPORT_PATTERNS):
        return True

    signal_categories = 0
    if any(re.search(pat, q) for pat in _REPEATED_TROUBLESHOOTING_PATTERNS):
        signal_categories += 1
    if any(re.search(pat, q) for pat in _PERSISTENT_FAILURE_PATTERNS):
        signal_categories += 1
    if any(re.search(pat, q) for pat in _BLOCKED_USAGE_PATTERNS):
        signal_categories += 1

    return signal_categories >= 2


def generate_support_reference_id(db: Session) -> str:
    """Generate a collision-safe human-readable reference ID like XYL-2026-A1B2C3."""
    year = datetime.now(timezone.utc).year
    for _ in range(10):
        suffix = uuid.uuid4().hex[:6].upper()
        ref = f"XYL-{year}-{suffix}"
        exists = db.query(SupportRequest.id).filter(SupportRequest.reference_id == ref).first()
        if not exists:
            return ref
    return f"XYL-{year}-{uuid.uuid4().hex[:8].upper()}"


class SupportRequestPayload(BaseModel):
    session_token: str = Field(..., min_length=10)
    name: str = Field(..., min_length=1, max_length=255)
    email: str = Field(..., min_length=5, max_length=320)
    plugin_name: str = Field(..., min_length=1, max_length=255)
    subject: str = Field(..., min_length=2, max_length=255)
    description: str = Field(..., min_length=5, max_length=5000)


class SupportRequestResponse(BaseModel):
    reference_id: str
    status: str
    message: str


class SessionEventPayload(BaseModel):
    session_token: str = Field(..., min_length=10)
    event_type: Literal["close", "inactivity", "resume", "activity"]


class SessionEventResponse(BaseModel):
    session_id: str
    transcript_status: str
    scheduled_at: Optional[datetime] = None


@router.post(
    "/api/support/request",
    response_model=SupportRequestResponse,
    summary="Submit a human support request from the chatbot widget",
)
def submit_support_request(
    payload: SupportRequestPayload,
    db: Session = Depends(get_db),
):
    token_payload = verify_session_token(payload.session_token)
    website_id_str = token_payload.get("sub")
    session_id = token_payload.get("sid")
    visitor_id = (token_payload.get("vid") or "").strip() or None

    if not website_id_str or not session_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid session token.")

    try:
        w_uuid = uuid.UUID(website_id_str)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid website ID in token.")

    website = db.query(Website).filter(Website.id == w_uuid).first()
    if not website or website.status != "active":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Website is inactive.")

    clean_name = payload.name.strip()
    clean_email = payload.email.strip().lower()
    clean_plugin = payload.plugin_name.strip()
    clean_subject = payload.subject.strip()
    clean_desc = payload.description.strip()

    if not clean_name or not clean_plugin or not clean_subject or not clean_desc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="All required fields must be filled.")
    if not _EMAIL_REGEX.match(clean_email):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Please enter a valid email address.")

    now = datetime.now(timezone.utc)
    conv = (
        db.query(Conversation)
        .filter(Conversation.website_id == w_uuid, Conversation.session_id == session_id)
        .first()
    )

    ref_id = generate_support_reference_id(db)

    # Atomic transaction: persist SupportRequest + update Conversation + enqueue EmailOutbox
    support_req = SupportRequest(
        id=uuid.uuid4(),
        reference_id=ref_id,
        website_id=w_uuid,
        conversation_id=conv.id if conv else None,
        session_id=session_id,
        visitor_id=visitor_id,
        customer_name=clean_name,
        customer_email=clean_email,
        plugin_name=clean_plugin,
        subject=clean_subject,
        description=clean_desc,
        status="open",
    )
    db.add(support_req)

    if conv:
        conv.customer_name = clean_name
        conv.customer_email = clean_email
        conv.last_activity_at = now
        if conv.transcript_status == "pending_finalization":
            conv.transcript_status = "active"
            conv.transcript_scheduled_at = None

    support_email = (getattr(settings, "xylus_support_email", "") or "").strip()
    if support_email:
        email_subj, html_body, text_body = build_support_notification_email(
            website_name=website.website_name,
            reference_id=ref_id,
            customer_name=clean_name,
            customer_email=clean_email,
            plugin_name=clean_plugin,
            subject=clean_subject,
            description=clean_desc,
            session_id=session_id,
            created_at=now,
        )
        enqueue_email_idempotent(
            db,
            idempotency_key=f"support:{ref_id}",
            website_id=w_uuid,
            support_request_id=support_req.id,
            conversation_id=conv.id if conv else None,
            email_type="support_notification",
            recipient_email=support_email,
            subject=email_subj,
            html_body=html_body,
            text_body=text_body,
        )

    db.commit()

    return SupportRequestResponse(
        reference_id=ref_id,
        status="open",
        message=(
            f"Your support request has been submitted successfully. "
            f"Your reference ID is {ref_id}. Our support team will review your request."
        ),
    )


@router.post(
    "/api/chat/session-event",
    response_model=SessionEventResponse,
    summary="Schedule or cancel persistent 3-minute chat transcript finalization",
)
def handle_session_event(
    payload: SessionEventPayload,
    db: Session = Depends(get_db),
):
    token_payload = verify_session_token(payload.session_token)
    website_id_str = token_payload.get("sub")
    session_id = token_payload.get("sid")
    visitor_id = (token_payload.get("vid") or "").strip() or None

    if not website_id_str or not session_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid session token.")

    try:
        w_uuid = uuid.UUID(website_id_str)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid website ID in token.")

    conv = (
        db.query(Conversation)
        .filter(Conversation.website_id == w_uuid, Conversation.session_id == session_id)
        .first()
    )
    if not conv:
        return SessionEventResponse(session_id=session_id, transcript_status="active", scheduled_at=None)

    now = datetime.now(timezone.utc)
    delay_sec = int(getattr(settings, "transcript_delay_seconds", 180) or 180)

    # Sync customer_email from Visitor if missing
    if not conv.customer_email and visitor_id:
        vis = (
            db.query(Visitor)
            .filter(Visitor.website_id == w_uuid, Visitor.visitor_id == visitor_id)
            .first()
        )
        if vis and vis.email:
            conv.customer_email = vis.email

    if conv.transcript_status == "finalized":
        return SessionEventResponse(
            session_id=session_id,
            transcript_status="finalized",
            scheduled_at=conv.transcript_scheduled_at,
        )

    if payload.event_type in ("close", "inactivity"):
        conv.transcript_status = "pending_finalization"
        conv.transcript_scheduled_at = now + timedelta(seconds=delay_sec)
    else:
        # "resume" or "activity" cancels pending finalization and resets inactivity timer
        conv.transcript_status = "active"
        conv.transcript_scheduled_at = None
        conv.last_activity_at = now

    db.commit()
    return SessionEventResponse(
        session_id=session_id,
        transcript_status=conv.transcript_status,
        scheduled_at=conv.transcript_scheduled_at,
    )
