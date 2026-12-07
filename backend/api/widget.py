import logging
import uuid
from typing import Optional
from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from backend.database.postgres import get_db
from backend.database.models import Visitor
from backend.security.tenant import resolve_website_by_public_id
from backend.security.authentication import create_session_token
from backend.security.rate_limiter import rate_limit_session
from backend.rag.resources import is_valid_email, resolve_website_support_url
from backend.config import settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/widget", tags=["Widget Public API"])


class WidgetConfigResponse(BaseModel):
    public_website_id: str
    website_name: str
    widget_title: str
    welcome_message: str
    primary_color: str
    position: str
    support_url: Optional[str] = None


class SessionInitRequest(BaseModel):
    public_website_id: str = Field(..., example="pub_1234567890abcdef")
    session_id: Optional[str] = Field(default=None, example="user_session_abc")
    visitor_id: Optional[str] = Field(default=None, max_length=128, example="vis_1234567890abcdef")
    email: Optional[str] = Field(default=None, max_length=320, example="visitor@example.com")


class SessionInitResponse(BaseModel):
    session_token: str
    session_id: str
    visitor_id: Optional[str] = None
    email: Optional[str] = None
    website_name: str
    support_url: Optional[str] = None
    expires_in_minutes: int


@router.get(
    "/config/{public_website_id}",
    response_model=WidgetConfigResponse,
    summary="Get public widget UI configuration",
)
def get_widget_config(
    public_website_id: str,
    origin: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """
    Public endpoint fetched by the embedded JavaScript widget on initial page load.
    Validates website public ID and origin, and returns display settings.
    """
    website = resolve_website_by_public_id(
        db=db,
        public_website_id=public_website_id,
        request_origin=origin,
        enforce_origin=False,  # Relax origin check for public config so iframe/demo can load styling
    )
    support_url = resolve_website_support_url(db, website)

    return WidgetConfigResponse(
        public_website_id=website.public_website_id,
        website_name=website.website_name,
        widget_title=website.widget_title,
        welcome_message=website.welcome_message,
        primary_color=website.primary_color,
        position=website.position,
        support_url=support_url,
    )


@router.post(
    "/session",
    response_model=SessionInitResponse,
    summary="Initialize or refresh a scoped chatbot session",
)
async def initialize_session(
    request: Request,
    payload: SessionInitRequest,
    origin: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """
    Resolves public website ID to internal UUID, verifies domain origin,
    enforces rate limits per client IP, associates optional visitor_id/email,
    and returns a cryptographically signed, scoped session JWT.
    """
    await rate_limit_session(request, payload.public_website_id)
    website = resolve_website_by_public_id(
        db=db,
        public_website_id=payload.public_website_id,
        request_origin=origin,
        enforce_origin=True,
    )

    from backend.security.validation import validate_customer_email

    clean_email: Optional[str] = None
    if payload.email is not None and payload.email.strip():
        clean_email = validate_customer_email(payload.email)

    clean_visitor_id = (payload.visitor_id or "").strip() or None
    saved_email = clean_email
    if clean_visitor_id:
        visitor = (
            db.query(Visitor)
            .filter(
                Visitor.website_id == website.id,
                Visitor.visitor_id == clean_visitor_id,
            )
            .first()
        )
        if not visitor:
            visitor = Visitor(
                id=uuid.uuid4(),
                website_id=website.id,
                visitor_id=clean_visitor_id,
                email=clean_email,
            )
            db.add(visitor)
            db.commit()
            db.refresh(visitor)
        elif clean_email and visitor.email != clean_email:
            visitor.email = clean_email
            db.commit()
            db.refresh(visitor)
        saved_email = visitor.email

    # Enforce valid allowed-provider email before starting a new conversation/session
    if not payload.session_id and not saved_email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enter a valid email address.",
        )

    client_session_id = payload.session_id or f"sess_{uuid.uuid4().hex}"

    token = create_session_token(
        website_id=str(website.id),
        public_website_id=website.public_website_id,
        session_id=client_session_id,
        origin=origin,
        visitor_id=clean_visitor_id,
    )
    support_url = resolve_website_support_url(db, website)

    return SessionInitResponse(
        session_token=token,
        session_id=client_session_id,
        visitor_id=clean_visitor_id,
        email=saved_email,
        website_name=website.website_name,
        support_url=support_url,
        expires_in_minutes=settings.session_token_expire_minutes,
    )
