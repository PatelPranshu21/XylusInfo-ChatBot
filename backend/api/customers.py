"""
Customer Account Authentication, Profile & Tenant-Owned Website Management APIs (Phase 2 & 3).
"""
import logging
import re
import secrets
import uuid
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.database.models import Customer, Website, WebsiteSource, Conversation, CrawlJob, WebsitePage
from backend.database.postgres import get_db
from backend.database.qdrant import qdrant_service
from backend.security.authentication import (
    hash_password,
    verify_password,
    create_customer_token,
    verify_customer_token,
    get_current_customer_claims,
    verify_admin_key,
)
from backend.ingestion.crawl_manager import crawl_manager
from backend.ingestion.crawler import normalize_url

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/customers", tags=["Customer Accounts"])

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=255)
    password: str = Field(..., min_length=8, max_length=128)
    full_name: str = Field(default="", max_length=255)
    company_name: str = Field(default="", max_length=255)


class LoginRequest(BaseModel):
    email: str
    password: str


class RefreshRequest(BaseModel):
    refresh_token: str


class ProfileUpdateRequest(BaseModel):
    full_name: Optional[str] = Field(default=None, max_length=255)
    company_name: Optional[str] = Field(default=None, max_length=255)


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str = Field(..., min_length=8, max_length=128)


class PasswordResetRequest(BaseModel):
    email: str


class CustomerCreateWebsiteRequest(BaseModel):
    website_name: str = Field(..., min_length=2, max_length=255)
    domain: str = Field(..., min_length=3, max_length=255)
    website_url: str = Field(..., min_length=8, max_length=1024)
    support_url: Optional[str] = None
    welcome_message: Optional[str] = None


class AdminAssociateWebsiteRequest(BaseModel):
    customer_id: str
    website_id: str


class SyncSettingsRequest(BaseModel):
    sync_enabled: bool
    sync_interval_hours: int = Field(default=168, ge=168, le=168)


def _get_active_customer(claims: dict, db: Session) -> Customer:
    try:
        c_uuid = uuid.UUID(claims["sub"])
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid customer identity.")
    customer = db.query(Customer).filter(Customer.id == c_uuid).first()
    if not customer or customer.status != "active":
        raise HTTPException(status_code=403, detail="Account is inactive or not found.")
    return customer


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register_customer(payload: RegisterRequest, db: Session = Depends(get_db)):
    email_norm = payload.email.strip().lower()
    if not EMAIL_REGEX.match(email_norm):
        raise HTTPException(status_code=400, detail="Invalid email address format.")

    existing = db.query(Customer).filter(Customer.email == email_norm).first()
    if existing:
        raise HTTPException(status_code=409, detail="An account with this email already exists.")

    customer = Customer(
        id=uuid.uuid4(),
        email=email_norm,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name.strip(),
        company_name=payload.company_name.strip(),
        status="active",
        email_verified=False,
        verification_token=secrets.token_urlsafe(32),
    )
    db.add(customer)
    db.commit()
    db.refresh(customer)

    access_token = create_customer_token(str(customer.id), customer.email, token_type="access")
    refresh_token = create_customer_token(str(customer.id), customer.email, token_type="refresh")
    return {
        "customer": {
            "id": str(customer.id),
            "email": customer.email,
            "full_name": customer.full_name,
            "company_name": customer.company_name,
            "email_verified": customer.email_verified,
            "status": customer.status,
        },
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
    }


@router.post("/login")
def login_customer(payload: LoginRequest, db: Session = Depends(get_db)):
    email_norm = payload.email.strip().lower()
    customer = db.query(Customer).filter(Customer.email == email_norm).first()
    if not customer or not verify_password(payload.password, customer.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    if customer.status != "active":
        raise HTTPException(status_code=403, detail="Account is suspended or inactive.")

    customer.last_login_at = datetime.now(timezone.utc)
    db.commit()

    return {
        "customer": {
            "id": str(customer.id),
            "email": customer.email,
            "full_name": customer.full_name,
            "company_name": customer.company_name,
            "email_verified": customer.email_verified,
            "status": customer.status,
        },
        "access_token": create_customer_token(str(customer.id), customer.email, token_type="access"),
        "refresh_token": create_customer_token(str(customer.id), customer.email, token_type="refresh"),
        "token_type": "bearer",
    }


@router.post("/refresh")
def refresh_customer_token(payload: RefreshRequest, db: Session = Depends(get_db)):
    claims = verify_customer_token(payload.refresh_token, expected_type="refresh")
    customer = _get_active_customer(claims, db)
    return {
        "access_token": create_customer_token(str(customer.id), customer.email, token_type="access"),
        "token_type": "bearer",
    }


@router.post("/logout")
def logout_customer(_claims: dict = Depends(get_current_customer_claims)):
    """Stateless JWT logout confirmation (client discards access & refresh tokens)."""
    return {"status": "logged_out"}


@router.get("/me")
def get_my_profile(claims: dict = Depends(get_current_customer_claims), db: Session = Depends(get_db)):
    customer = _get_active_customer(claims, db)
    return {
        "id": str(customer.id),
        "email": customer.email,
        "full_name": customer.full_name,
        "company_name": customer.company_name,
        "email_verified": customer.email_verified,
        "status": customer.status,
        "created_at": customer.created_at.isoformat() if customer.created_at else None,
    }


@router.put("/me")
def update_my_profile(
    payload: ProfileUpdateRequest,
    claims: dict = Depends(get_current_customer_claims),
    db: Session = Depends(get_db),
):
    customer = _get_active_customer(claims, db)
    if payload.full_name is not None:
        customer.full_name = payload.full_name.strip()
    if payload.company_name is not None:
        customer.company_name = payload.company_name.strip()
    db.commit()
    return {
        "id": str(customer.id),
        "email": customer.email,
        "full_name": customer.full_name,
        "company_name": customer.company_name,
    }


@router.post("/change-password")
def change_password(
    payload: ChangePasswordRequest,
    claims: dict = Depends(get_current_customer_claims),
    db: Session = Depends(get_db),
):
    customer = _get_active_customer(claims, db)
    if not verify_password(payload.current_password, customer.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect.")
    customer.password_hash = hash_password(payload.new_password)
    db.commit()
    return {"status": "password_updated"}


@router.post("/password-reset/request")
def request_password_reset(payload: PasswordResetRequest, db: Session = Depends(get_db)):
    """Always returns 200 to prevent email enumeration; generates a reset token if account exists."""
    email_norm = payload.email.strip().lower()
    customer = db.query(Customer).filter(Customer.email == email_norm).first()
    if customer and customer.status == "active":
        customer.password_reset_token = secrets.token_urlsafe(32)
        db.commit()
    return {"status": "if_account_exists_reset_instructions_sent"}


@router.get("/websites")
def list_my_websites(claims: dict = Depends(get_current_customer_claims), db: Session = Depends(get_db)):
    customer = _get_active_customer(claims, db)
    websites = (
        db.query(Website)
        .filter(Website.customer_id == customer.id)
        .order_by(Website.created_at.desc())
        .all()
    )
    items = []
    for w in websites:
        latest_job = crawl_manager.get_latest_job(w.id, db)
        conv_count = db.query(Conversation).filter(Conversation.website_id == w.id).count()
        try:
            doc_chunks = qdrant_service.count_website_chunks(str(w.id))
        except Exception:
            doc_chunks = 0
        items.append({
            "id": str(w.id),
            "public_website_id": w.public_website_id,
            "website_name": w.website_name,
            "domain": w.domain,
            "website_url": w.website_url,
            "support_url": w.support_url,
            "status": w.status,
            "crawl_status": latest_job.status if latest_job else "not_started",
            "pages_crawled": latest_job.pages_crawled if latest_job else 0,
            "chunks_indexed": doc_chunks,
            "conversation_count": conv_count,
            "created_at": w.created_at.isoformat() if w.created_at else None,
        })
    return {"websites": items}


@router.post("/websites", status_code=status.HTTP_201_CREATED)
def create_my_website(
    payload: CustomerCreateWebsiteRequest,
    claims: dict = Depends(get_current_customer_claims),
    db: Session = Depends(get_db),
):
    customer = _get_active_customer(claims, db)
    norm_url = normalize_url(payload.website_url.strip())
    pub_id = f"pub_{secrets.token_hex(12)}"
    w = Website(
        id=uuid.uuid4(),
        public_website_id=pub_id,
        customer_id=customer.id,
        website_name=payload.website_name.strip(),
        domain=payload.domain.strip().lower(),
        website_url=norm_url,
        support_url=payload.support_url.strip() if payload.support_url else None,
        welcome_message=payload.welcome_message or f"Hi! Ask me anything about {payload.website_name.strip()}.",
        status="active",
    )
    db.add(w)
    db.commit()
    db.refresh(w)
    return {
        "id": str(w.id),
        "public_website_id": w.public_website_id,
        "website_name": w.website_name,
        "domain": w.domain,
        "website_url": w.website_url,
        "status": w.status,
    }


@router.get("/websites/{website_id}")
def get_my_website_details(
    website_id: str,
    claims: dict = Depends(get_current_customer_claims),
    db: Session = Depends(get_db),
):
    customer = _get_active_customer(claims, db)
    try:
        w_uuid = uuid.UUID(website_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid website UUID.")

    w = db.query(Website).filter(Website.id == w_uuid, Website.customer_id == customer.id).first()
    if not w:
        raise HTTPException(status_code=404, detail="Website not found.")

    latest_job = crawl_manager.get_latest_job(w.id, db)
    sources = db.query(WebsiteSource).filter(WebsiteSource.website_id == w.id).count()
    conversations = db.query(Conversation).filter(Conversation.website_id == w.id).count()
    return {
        "id": str(w.id),
        "public_website_id": w.public_website_id,
        "website_name": w.website_name,
        "domain": w.domain,
        "website_url": w.website_url,
        "support_url": w.support_url,
        "status": w.status,
        "sources_count": sources,
        "conversations_count": conversations,
        "latest_crawl": {
            "id": str(latest_job.id),
            "status": latest_job.status,
            "pages_discovered": latest_job.pages_discovered,
            "pages_crawled": latest_job.pages_crawled,
            "pages_failed": latest_job.pages_failed,
            "total_chunks": latest_job.total_chunks,
        } if latest_job else None,
    }


@router.post("/admin/associate-website")
def admin_associate_website(
    payload: AdminAssociateWebsiteRequest,
    db: Session = Depends(get_db),
    _admin: str = Depends(verify_admin_key),
):
    """
    Safe, explicit admin-only association of a legacy website to a verified customer account.
    Preserves website.id and public_website_id.
    """
    try:
        c_uuid = uuid.UUID(payload.customer_id)
        w_uuid = uuid.UUID(payload.website_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid UUID format.")

    customer = db.query(Customer).filter(Customer.id == c_uuid).first()
    website = db.query(Website).filter(Website.id == w_uuid).first()
    if not customer or not website:
        raise HTTPException(status_code=404, detail="Customer or website not found.")

    website.customer_id = customer.id
    db.commit()
    return {
        "status": "associated",
        "website_id": str(website.id),
        "public_website_id": website.public_website_id,
        "customer_id": str(customer.id),
    }


@router.get("/websites/{website_id}/sync-status")
def get_website_sync_status(
    website_id: str,
    claims: dict = Depends(get_current_customer_claims),
    db: Session = Depends(get_db),
):
    """Return automatic weekly content sync configuration, status, and last sync summary."""
    customer = _get_active_customer(claims, db)
    try:
        w_uuid = uuid.UUID(website_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid website UUID.")

    w = db.query(Website).filter(Website.id == w_uuid, Website.customer_id == customer.id).first()
    if not w:
        raise HTTPException(status_code=404, detail="Website not found.")

    return {
        "website_id": str(w.id),
        "public_website_id": w.public_website_id,
        "sync_enabled": bool(getattr(w, "sync_enabled", False)),
        "sync_interval_hours": int(getattr(w, "sync_interval_hours", 168) or 168),
        "sync_status": getattr(w, "sync_status", "idle") or "idle",
        "last_synced_at": w.last_synced_at.isoformat() if getattr(w, "last_synced_at", None) else None,
        "next_sync_at": w.next_sync_at.isoformat() if getattr(w, "next_sync_at", None) else None,
        "last_sync_summary": getattr(w, "last_sync_summary", None),
    }


@router.post("/websites/{website_id}/sync", status_code=status.HTTP_202_ACCEPTED)
def trigger_website_sync(
    website_id: str,
    claims: dict = Depends(get_current_customer_claims),
    db: Session = Depends(get_db),
):
    """Allow an authenticated website owner to trigger a manual incremental sync."""
    customer = _get_active_customer(claims, db)
    try:
        w_uuid = uuid.UUID(website_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid website UUID.")

    w = db.query(Website).filter(Website.id == w_uuid, Website.customer_id == customer.id).first()
    if not w:
        raise HTTPException(status_code=404, detail="Website not found.")

    from backend.ingestion.sync_manager import trigger_manual_sync

    res = trigger_manual_sync(w.id, db)
    if not res.get("accepted"):
        raise HTTPException(status_code=409, detail="A crawl or sync job is already in progress for this website.")
    return {"website_id": str(w.id), "status": res["status"]}


@router.put("/websites/{website_id}/sync-settings")
def update_website_sync_settings(
    website_id: str,
    payload: SyncSettingsRequest,
    claims: dict = Depends(get_current_customer_claims),
    db: Session = Depends(get_db),
):
    """Enable or disable automatic weekly content sync (168h interval) for an owned website."""
    from datetime import timedelta

    customer = _get_active_customer(claims, db)
    try:
        w_uuid = uuid.UUID(website_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid website UUID.")

    w = db.query(Website).filter(Website.id == w_uuid, Website.customer_id == customer.id).first()
    if not w:
        raise HTTPException(status_code=404, detail="Website not found.")

    w.sync_enabled = bool(payload.sync_enabled)
    w.sync_interval_hours = 168
    if w.sync_enabled and not w.next_sync_at:
        w.next_sync_at = datetime.now(timezone.utc) + timedelta(hours=168)
    db.commit()
    return {
        "website_id": str(w.id),
        "sync_enabled": w.sync_enabled,
        "sync_interval_hours": w.sync_interval_hours,
        "next_sync_at": w.next_sync_at.isoformat() if w.next_sync_at else None,
    }


@router.get("/admin/overview")
def admin_websites_overview(
    db: Session = Depends(get_db),
    _admin: str = Depends(verify_admin_key),
):
    """
    Internal Admin-Only Dashboard overview across all websites/tenants.
    Returns indexed chunks, indexed pages, weekly sync config/summary, and recent crawl history.
    """
    websites = db.query(Website).order_by(Website.sync_enabled.desc(), Website.created_at.desc()).all()
    items = []
    for w in websites:
        try:
            total_chunks = qdrant_service.count_website_chunks(str(w.id))
        except Exception:
            total_chunks = 0

        tracked_pages = db.query(WebsitePage).filter(WebsitePage.website_id == w.id).count()
        recent_jobs = (
            db.query(CrawlJob)
            .filter(CrawlJob.website_id == w.id)
            .order_by(CrawlJob.created_at.desc())
            .limit(5)
            .all()
        )
        latest_crawled_pages = recent_jobs[0].pages_crawled if recent_jobs else 0
        total_pages = tracked_pages if tracked_pages > 0 else latest_crawled_pages

        items.append({
            "id": str(w.id),
            "public_website_id": w.public_website_id,
            "website_name": w.website_name,
            "domain": w.domain,
            "website_url": w.website_url,
            "status": w.status,
            "total_chunks": total_chunks,
            "total_pages": total_pages,
            "sync_enabled": bool(getattr(w, "sync_enabled", False)),
            "sync_interval_hours": int(getattr(w, "sync_interval_hours", 168) or 168),
            "sync_status": getattr(w, "sync_status", "idle") or "idle",
            "last_synced_at": w.last_synced_at.isoformat() if getattr(w, "last_synced_at", None) else None,
            "next_sync_at": w.next_sync_at.isoformat() if getattr(w, "next_sync_at", None) else None,
            "last_sync_summary": getattr(w, "last_sync_summary", None),
            "recent_crawls": [
                {
                    "id": str(j.id),
                    "status": j.status,
                    "pages_discovered": j.pages_discovered,
                    "pages_crawled": j.pages_crawled,
                    "pages_failed": j.pages_failed,
                    "total_chunks": j.total_chunks,
                    "completed_at": j.completed_at.isoformat() if j.completed_at else None,
                }
                for j in recent_jobs
            ],
        })
    return {"websites": items, "total_websites": len(items)}


@router.post("/admin/websites/{website_id}/sync", status_code=status.HTTP_202_ACCEPTED)
def admin_trigger_website_sync(
    website_id: str,
    db: Session = Depends(get_db),
    _admin: str = Depends(verify_admin_key),
):
    """Internal Admin-Only manual Sync Now trigger for a specific website."""
    try:
        w_uuid = uuid.UUID(website_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid website UUID.")

    w = db.query(Website).filter(Website.id == w_uuid).first()
    if not w:
        raise HTTPException(status_code=404, detail="Website not found.")

    from backend.ingestion.sync_manager import trigger_manual_sync

    res = trigger_manual_sync(w.id, db)
    if not res.get("accepted"):
        raise HTTPException(status_code=409, detail="A crawl or sync job is already in progress for this website.")
    return {"website_id": str(w.id), "status": res["status"]}


@router.put("/admin/websites/{website_id}/sync-settings")
def admin_update_website_sync_settings(
    website_id: str,
    payload: SyncSettingsRequest,
    db: Session = Depends(get_db),
    _admin: str = Depends(verify_admin_key),
):
    """Internal Admin-Only toggle for weekly website content sync."""
    from datetime import timedelta

    try:
        w_uuid = uuid.UUID(website_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid website UUID.")

    w = db.query(Website).filter(Website.id == w_uuid).first()
    if not w:
        raise HTTPException(status_code=404, detail="Website not found.")

    w.sync_enabled = bool(payload.sync_enabled)
    w.sync_interval_hours = 168
    if w.sync_enabled and not w.next_sync_at:
        w.next_sync_at = datetime.now(timezone.utc) + timedelta(hours=168)
    db.commit()
    return {
        "website_id": str(w.id),
        "sync_enabled": w.sync_enabled,
        "sync_interval_hours": w.sync_interval_hours,
        "next_sync_at": w.next_sync_at.isoformat() if w.next_sync_at else None,
    }
