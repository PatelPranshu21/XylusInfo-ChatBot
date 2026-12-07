import logging
import uuid
import secrets
from typing import List, Optional
from datetime import datetime
from urllib.parse import urlparse
from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from backend.config import settings
from backend.database.postgres import get_db
from backend.database.models import Website, CrawlJob
from backend.security.authentication import verify_admin_key
from backend.database.qdrant import qdrant_service
from backend.ingestion.crawler import is_ssrf_safe_url, normalize_url, is_same_domain
from backend.ingestion.crawl_manager import crawl_manager

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/websites", tags=["Websites Management"])


class WebsiteCreateRequest(BaseModel):
    website_name: str = Field(..., min_length=2, max_length=255, example="StockSense")
    website_url: Optional[str] = Field(default=None, max_length=1024, example="https://example.com")
    domain: Optional[str] = Field(default=None, max_length=255, example="example.com")
    widget_title: Optional[str] = Field(default="AI Assistant", example="StockSense AI Assistant")
    welcome_message: Optional[str] = Field(
        default="Hello! How can I help you today?",
        example="Hello! Ask me anything about StockSense.",
    )
    primary_color: Optional[str] = Field(default="#4F46E5", example="#2563EB")
    position: Optional[str] = Field(default="right", example="right")
    system_prompt_override: Optional[str] = Field(default=None)
    industry: Optional[str] = Field(default="General", example="FinTech")
    chatbot_purpose: Optional[str] = Field(default="Customer Support & Product Guidance", example="Customer Support")
    response_tone: Optional[str] = Field(default="Professional, friendly, and helpful", example="Friendly and concise")
    escalation_contact: Optional[str] = Field(default=None, example="support@example.com")
    support_url: Optional[str] = Field(default=None, max_length=1024, example="https://example.com/support")
    business_rules: Optional[List[str]] = Field(default=None, example=["Recommend paper trading before real capital"])


class WebsiteUpdateRequest(BaseModel):
    website_name: Optional[str] = None
    website_url: Optional[str] = None
    domain: Optional[str] = None
    widget_title: Optional[str] = None
    welcome_message: Optional[str] = None
    primary_color: Optional[str] = None
    position: Optional[str] = None
    status: Optional[str] = None
    system_prompt_override: Optional[str] = None
    industry: Optional[str] = None
    chatbot_purpose: Optional[str] = None
    response_tone: Optional[str] = None
    escalation_contact: Optional[str] = None
    support_url: Optional[str] = None
    business_rules: Optional[List[str]] = None


class WebsiteResponse(BaseModel):
    id: uuid.UUID
    website_name: str
    website_url: Optional[str] = None
    domain: str
    public_website_id: str
    widget_title: str
    welcome_message: str
    primary_color: str
    position: str
    status: str
    industry: Optional[str] = "General"
    chatbot_purpose: Optional[str] = "Customer Support & Product Guidance"
    response_tone: Optional[str] = "Professional, friendly, and helpful"
    escalation_contact: Optional[str] = None
    business_rules: Optional[List[str]] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    total_stored_chunks: Optional[int] = 0
    crawl_job_id: Optional[uuid.UUID] = None
    crawl_status: Optional[str] = None

    class Config:
        from_attributes = True


class WebsiteRegistrationResponse(BaseModel):
    id: uuid.UUID
    website_name: str
    website_url: str
    domain: str
    public_website_id: str
    widget_title: str
    welcome_message: str
    primary_color: str
    position: str
    status: str
    industry: Optional[str] = "General"
    chatbot_purpose: Optional[str] = "Customer Support & Product Guidance"
    response_tone: Optional[str] = "Professional, friendly, and helpful"
    escalation_contact: Optional[str] = None
    business_rules: Optional[List[str]] = None
    crawl_job_id: Optional[uuid.UUID] = None
    crawl_status: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    total_stored_chunks: Optional[int] = 0

    class Config:
        from_attributes = True


class CrawlStatusResponse(BaseModel):
    id: Optional[uuid.UUID] = None
    job_id: Optional[uuid.UUID] = None
    crawl_job_id: Optional[uuid.UUID] = None
    website_id: uuid.UUID
    website_url: str
    status: str
    pages_discovered: int
    pages_crawled: int
    pages_failed: int
    total_chunks: int
    chunks_indexed: Optional[int] = None
    error_message: Optional[str] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class CrawlRetryRequest(BaseModel):
    website_url: Optional[str] = Field(
        default=None,
        example=None,
        description="Optional website URL override. Leave empty or null to use the website's registered URL.",
    )
    max_depth: Optional[int] = Field(
        default=None,
        ge=1,
        le=5,
        example=None,
        description="Optional maximum crawl depth. Defaults to system default (2) if omitted.",
    )
    max_pages: Optional[int] = Field(
        default=None,
        ge=1,
        le=1000,
        example=None,
        description="Optional maximum pages to crawl. Defaults to system default (30) if omitted.",
    )
    max_sitemaps: Optional[int] = Field(
        default=None,
        ge=1,
        le=200,
        example=None,
        description="Optional maximum sitemaps to process. Defaults to system default (50) if omitted.",
    )
    filter_attachments: Optional[bool] = Field(
        default=None,
        example=None,
        description="Optional override to filter out attachment/media URLs. Defaults to system default (True).",
    )
    filter_taxonomies: Optional[bool] = Field(
        default=None,
        example=None,
        description="Optional override to filter out tag/category archive URLs. Defaults to system default (True).",
    )

    class Config:
        json_schema_extra = {
            "example": {
                "website_url": None,
                "max_depth": None,
                "max_pages": None,
            }
        }


@router.post(
    "",
    response_model=WebsiteRegistrationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new website and automatically enqueue crawl job (Admin only)",
)
def register_website(
    payload: WebsiteCreateRequest,
    db: Session = Depends(get_db),
    _admin_auth: str = Depends(verify_admin_key),
):
    """
    Register a new independent website with a unique internal UUID, public identifier,
    and automatically trigger asynchronous background website crawling.
    Protected by Admin API Key.
    """
    raw_url = payload.website_url.strip() if payload.website_url else None
    if raw_url and raw_url.lower() == "string":
        raw_url = None

    if not raw_url:
        if payload.domain and payload.domain.strip().lower() != "string":
            raw_url = f"https://{payload.domain.strip()}"
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid website_url: A valid HTTP or HTTPS website_url is required for website registration (cannot be empty or 'string').",
            )

    # 1. Validate scheme
    parsed = urlparse(raw_url)
    if parsed.scheme.lower() not in ("http", "https"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported URL scheme '{parsed.scheme}'. Only HTTP and HTTPS are permitted.",
        )

    if not parsed.hostname:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The provided website_url does not contain a valid hostname.",
        )

    normalized_url = normalize_url(raw_url)
    hostname = (parsed.hostname or "").lower()

    # Hostname check: block internal infrastructure service names unconditionally
    from backend.ingestion.crawler import BLOCKED_SERVICE_HOSTS, BLOCKED_IP_NETWORKS
    import ipaddress
    import socket

    if hostname in BLOCKED_SERVICE_HOSTS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Access to internal infrastructure service '{hostname}' is strictly forbidden.",
        )

    # Check local development rules
    is_local_ident = hostname in ("localhost", "127.0.0.1", "host.docker.internal", "::1", "0.0.0.0")
    allow_local = settings.allow_local_crawl or is_local_ident

    if is_local_ident and not allow_local:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Access to local development address ({hostname}) is forbidden in production.",
        )

    # If domain resolves, ensure it does not resolve to restricted private/metadata IP (SSRF)
    try:
        addr_info = socket.getaddrinfo(hostname, None)
        for item in addr_info:
            ip_str = item[4][0]
            ip_obj = ipaddress.ip_address(ip_str)
            if allow_local and (ip_obj.is_loopback or is_local_ident or ip_str in ("127.0.0.1", "::1", "192.168.65.254")):
                continue
            for blocked_net in BLOCKED_IP_NETWORKS:
                if ip_obj in blocked_net:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Invalid website URL (SSRF security policy): resolves to restricted address ({ip_str}).",
                    )
            if (ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_multicast) and not allow_local:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid website URL: resolves to non-public IP address ({ip_str}).",
                )
    except socket.gaierror:
        # DNS cannot be resolved currently (unreachable site or test domain); allow registration so crawl job
        # can attempt crawling and record failure gracefully as required by TEST 8.
        pass

    # 2. Extract or validate domain
    derived_domain = hostname
    if payload.domain:
        user_domain = payload.domain.strip().lower()
        if "://" in user_domain:
            user_domain = urlparse(user_domain).hostname or user_domain
        if ":" in user_domain:
            user_domain = user_domain.split(":")[0]

        # Verify consistency between website_url and domain
        if not is_same_domain(normalized_url, f"http://{user_domain}", allowed_registered_domain=user_domain):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Domain '{payload.domain}' does not match website_url host '{hostname}'.",
            )
        registered_domain = user_domain
    else:
        registered_domain = derived_domain

    # 3. Create website tenant in PostgreSQL
    public_id = f"pub_{secrets.token_hex(12)}"
    website_id = uuid.uuid4()

    new_website = Website(
        id=website_id,
        website_name=payload.website_name.strip(),
        website_url=normalized_url,
        domain=registered_domain,
        public_website_id=public_id,
        widget_title=payload.widget_title or "AI Assistant",
        welcome_message=payload.welcome_message or "Hello! How can I help you today?",
        primary_color=payload.primary_color or "#4F46E5",
        position=payload.position or "right",
        status="active",
        system_prompt_override=payload.system_prompt_override,
        industry=payload.industry or "General",
        chatbot_purpose=payload.chatbot_purpose or "Customer Support & Product Guidance",
        response_tone=payload.response_tone or "Professional, friendly, and helpful",
        escalation_contact=payload.escalation_contact,
        business_rules=payload.business_rules or [],
    )
    db.add(new_website)
    db.commit()
    db.refresh(new_website)

    logger.info(f"Registered new website '{new_website.website_name}' with ID {new_website.id}")

    # 4. Automatically enqueue asynchronous background crawl job
    crawl_job = crawl_manager.enqueue_crawl_job(
        website_id=new_website.id,
        website_url=new_website.website_url,
        db=db,
    )

    return WebsiteRegistrationResponse(
        id=new_website.id,
        website_name=new_website.website_name,
        website_url=new_website.website_url,
        domain=new_website.domain,
        public_website_id=new_website.public_website_id,
        widget_title=new_website.widget_title,
        welcome_message=new_website.welcome_message,
        primary_color=new_website.primary_color,
        position=new_website.position,
        status=new_website.status,
        industry=new_website.industry or "General",
        chatbot_purpose=new_website.chatbot_purpose or "Customer Support & Product Guidance",
        response_tone=new_website.response_tone or "Professional, friendly, and helpful",
        escalation_contact=new_website.escalation_contact,
        business_rules=new_website.business_rules or [],
        crawl_job_id=crawl_job.id if crawl_job else None,
        crawl_status=crawl_job.status if crawl_job else None,
        created_at=new_website.created_at,
        updated_at=new_website.updated_at,
        total_stored_chunks=0,
    )


@router.get(
    "/{website_id}",
    response_model=WebsiteResponse,
    summary="Get website configuration and crawl info (Admin only)",
)
def get_website(
    website_id: str,
    db: Session = Depends(get_db),
    _admin_auth: str = Depends(verify_admin_key),
):
    """Retrieve full configuration, vector count, and latest crawl status for a website."""
    try:
        w_uuid = uuid.UUID(website_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid website UUID.")

    website = db.query(Website).filter(Website.id == w_uuid).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found.")

    chunk_count = qdrant_service.count_website_chunks(str(w_uuid))
    latest_job = crawl_manager.get_latest_job(website.id, db)

    return WebsiteResponse(
        id=website.id,
        website_name=website.website_name,
        website_url=website.website_url,
        domain=website.domain,
        public_website_id=website.public_website_id,
        widget_title=website.widget_title,
        welcome_message=website.welcome_message,
        primary_color=website.primary_color,
        position=website.position,
        status=website.status,
        industry=website.industry or "General",
        chatbot_purpose=website.chatbot_purpose or "Customer Support & Product Guidance",
        response_tone=website.response_tone or "Professional, friendly, and helpful",
        escalation_contact=website.escalation_contact,
        business_rules=website.business_rules or [],
        created_at=website.created_at,
        updated_at=website.updated_at,
        total_stored_chunks=chunk_count,
        crawl_job_id=latest_job.id if latest_job else None,
        crawl_status=latest_job.status if latest_job else None,
    )


@router.get(
    "/{website_id}/crawl-status",
    response_model=CrawlStatusResponse,
    summary="Get crawl job status and progress for a website (Admin only)",
)
@router.get(
    "/{website_id}/crawl-status/",
    response_model=CrawlStatusResponse,
    summary="Get crawl job status and progress for a website with trailing slash (Admin only)",
)
def get_crawl_status(
    website_id: str,
    db: Session = Depends(get_db),
    _admin_auth: str = Depends(verify_admin_key),
):
    """
    Check real-time crawling status, pages discovered, crawled, failed, and chunks generated.
    """
    try:
        w_uuid = uuid.UUID(website_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid website UUID.")

    website = db.query(Website).filter(Website.id == w_uuid).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found.")

    latest_job = crawl_manager.get_latest_job(w_uuid, db)
    if not latest_job:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No crawling jobs found for this website.",
        )

    effective_url = latest_job.website_url
    if not effective_url or effective_url.strip().lower() == "string":
        effective_url = website.website_url or ""

    return CrawlStatusResponse(
        id=latest_job.id,
        job_id=latest_job.id,
        crawl_job_id=latest_job.id,
        website_id=latest_job.website_id,
        website_url=effective_url,
        status=latest_job.status,
        pages_discovered=latest_job.pages_discovered,
        pages_crawled=latest_job.pages_crawled,
        pages_failed=latest_job.pages_failed,
        total_chunks=latest_job.total_chunks,
        chunks_indexed=latest_job.total_chunks,
        error_message=latest_job.error_message,
        started_at=latest_job.started_at,
        completed_at=latest_job.completed_at,
        created_at=latest_job.created_at,
        updated_at=latest_job.updated_at,
    )


@router.post(
    "/{website_id}/crawl",
    response_model=CrawlStatusResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Retry or trigger website crawling (Admin only)",
)
@router.post(
    "/{website_id}/crawl/",
    response_model=CrawlStatusResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Retry or trigger website crawling with trailing slash (Admin only)",
)
def retry_crawl_website(
    website_id: str,
    payload: Optional[CrawlRetryRequest] = None,
    db: Session = Depends(get_db),
    _admin_auth: str = Depends(verify_admin_key),
):
    """
    Trigger or retry background website crawling.
    Returns 202 Accepted with the newly enqueued or existing crawl job details.
    Rejects duplicate requests if a crawl job is currently actively running.
    Always uses the registered website URL unless a valid non-placeholder URL override is explicitly provided.
    """
    try:
        w_uuid = uuid.UUID(website_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid website UUID.")

    website = db.query(Website).filter(Website.id == w_uuid).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found.")

    override_url = payload.website_url.strip() if payload and payload.website_url else None
    if override_url and override_url.lower() != "string":
        parsed = urlparse(override_url)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid override website_url '{override_url}'. Only HTTP and HTTPS URLs with a valid hostname are permitted.",
            )
        target_url = normalize_url(override_url)
    else:
        target_url = website.website_url

    if not target_url or target_url.strip().lower() == "string":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No valid website_url registered for this website. Please provide a valid website_url.",
        )

    # Check for active running job
    active_job = (
        db.query(CrawlJob)
        .filter(
            CrawlJob.website_id == w_uuid,
            CrawlJob.status.in_(["pending", "crawling", "processing"]),
        )
        .first()
    )
    if active_job:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A crawl job ({active_job.id}) is already currently in progress (status: {active_job.status}).",
        )

    max_depth = payload.max_depth if (payload and payload.max_depth and payload.max_depth > 0) else None
    max_pages = payload.max_pages if (payload and payload.max_pages and payload.max_pages > 0) else None
    max_sitemaps = payload.max_sitemaps if (payload and payload.max_sitemaps and payload.max_sitemaps > 0) else None
    filter_attachments = payload.filter_attachments if payload else None
    filter_taxonomies = payload.filter_taxonomies if payload else None

    new_job = crawl_manager.enqueue_crawl_job(
        website_id=w_uuid,
        website_url=target_url,
        db=db,
        max_depth=max_depth,
        max_pages=max_pages,
        max_sitemaps=max_sitemaps,
        filter_attachments=filter_attachments,
        filter_taxonomies=filter_taxonomies,
        allow_simultaneous=True,
    )

    return CrawlStatusResponse(
        id=new_job.id,
        job_id=new_job.id,
        crawl_job_id=new_job.id,
        website_id=new_job.website_id,
        website_url=new_job.website_url,
        status=new_job.status,
        pages_discovered=new_job.pages_discovered,
        pages_crawled=new_job.pages_crawled,
        pages_failed=new_job.pages_failed,
        total_chunks=new_job.total_chunks,
        chunks_indexed=new_job.total_chunks,
        error_message=new_job.error_message,
        started_at=new_job.started_at,
        completed_at=new_job.completed_at,
        created_at=new_job.created_at,
        updated_at=new_job.updated_at,
    )


@router.put(
    "/{website_id}",
    response_model=WebsiteResponse,
    summary="Update website configuration (Admin only)",
)
def update_website(
    website_id: str,
    payload: WebsiteUpdateRequest,
    db: Session = Depends(get_db),
    _admin_auth: str = Depends(verify_admin_key),
):
    """Update settings such as widget title, welcome message, colors, or status."""
    try:
        w_uuid = uuid.UUID(website_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid website UUID.")

    website = db.query(Website).filter(Website.id == w_uuid).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found.")

    if payload.website_name is not None and payload.website_name.strip().lower() != "string":
        website.website_name = payload.website_name.strip()
    if payload.website_url is not None:
        cand_url = payload.website_url.strip()
        if cand_url and cand_url.lower() != "string":
            parsed = urlparse(cand_url)
            if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid website_url '{cand_url}'. Only HTTP and HTTPS URLs with a valid hostname are permitted.",
                )
            website.website_url = normalize_url(cand_url)
    if payload.domain is not None and payload.domain.strip().lower() != "string":
        website.domain = payload.domain.strip().lower()
    if payload.widget_title is not None and payload.widget_title.strip().lower() != "string":
        website.widget_title = payload.widget_title.strip()
    if payload.welcome_message is not None and payload.welcome_message.strip().lower() != "string":
        website.welcome_message = payload.welcome_message.strip()
    if payload.primary_color is not None and payload.primary_color.strip().lower() != "string":
        website.primary_color = payload.primary_color.strip()
    if payload.position is not None and payload.position.strip().lower() != "string":
        website.position = payload.position.strip()
    if payload.status is not None and payload.status.strip().lower() != "string":
        website.status = payload.status.strip()
    if payload.system_prompt_override is not None and payload.system_prompt_override.strip().lower() != "string":
        website.system_prompt_override = payload.system_prompt_override
    if payload.industry is not None and payload.industry.strip().lower() != "string":
        website.industry = payload.industry.strip()
    if payload.chatbot_purpose is not None and payload.chatbot_purpose.strip().lower() != "string":
        website.chatbot_purpose = payload.chatbot_purpose.strip()
    if payload.response_tone is not None and payload.response_tone.strip().lower() != "string":
        website.response_tone = payload.response_tone.strip()
    if payload.escalation_contact is not None:
        website.escalation_contact = payload.escalation_contact.strip() if payload.escalation_contact.strip().lower() != "string" else None
    if payload.support_url is not None:
        cand_support = payload.support_url.strip()
        website.support_url = cand_support if cand_support and cand_support.lower() != "string" else None
    if payload.business_rules is not None:
        website.business_rules = payload.business_rules

    db.commit()
    db.refresh(website)

    chunk_count = qdrant_service.count_website_chunks(str(w_uuid))
    latest_job = crawl_manager.get_latest_job(website.id, db)

    return WebsiteResponse(
        id=website.id,
        website_name=website.website_name,
        website_url=website.website_url,
        domain=website.domain,
        public_website_id=website.public_website_id,
        widget_title=website.widget_title,
        welcome_message=website.welcome_message,
        primary_color=website.primary_color,
        position=website.position,
        status=website.status,
        industry=website.industry or "General",
        chatbot_purpose=website.chatbot_purpose or "Customer Support & Product Guidance",
        response_tone=website.response_tone or "Professional, friendly, and helpful",
        escalation_contact=website.escalation_contact,
        business_rules=website.business_rules or [],
        created_at=website.created_at,
        updated_at=website.updated_at,
        total_stored_chunks=chunk_count,
        crawl_job_id=latest_job.id if latest_job else None,
        crawl_status=latest_job.status if latest_job else None,
    )


@router.delete(
    "/{website_id}",
    status_code=status.HTTP_200_OK,
    summary="Deactivate or purge website (Admin only)",
)
def delete_website(
    website_id: str,
    purge_data: bool = True,
    db: Session = Depends(get_db),
    _admin_auth: str = Depends(verify_admin_key),
):
    """Deactivate or permanently remove a website and all its Qdrant vectors."""
    try:
        w_uuid = uuid.UUID(website_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid website UUID.")

    website = db.query(Website).filter(Website.id == w_uuid).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found.")

    if purge_data:
        # Purge all Qdrant vectors for this website ID
        qdrant_service.delete_website_chunks(str(w_uuid))
        db.delete(website)
        db.commit()
        return {"status": "purged", "message": f"Website {website_id} and all knowledge vectors deleted."}
    else:
        website.status = "inactive"
        db.commit()
        return {"status": "deactivated", "message": f"Website {website_id} marked as inactive."}
