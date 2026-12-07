import uuid
from datetime import datetime
from typing import List, Optional, Any
from sqlalchemy import (
    Boolean,
    Column,
    String,
    Text,
    Integer,
    DateTime,
    ForeignKey,
    JSON,
    Index,
    func,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()


class Website(Base):
    __tablename__ = "websites"

    id = Column(PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    customer_id = Column(PG_UUID(as_uuid=True), ForeignKey("customers.id", ondelete="SET NULL"), index=True, nullable=True)
    website_name = Column(String(255), nullable=False)
    website_url = Column(String(1024), nullable=True)
    domain = Column(String(255), nullable=False)
    public_website_id = Column(String(64), unique=True, index=True, nullable=False)
    widget_title = Column(String(255), default="AI Assistant", nullable=False)
    welcome_message = Column(Text, default="Hello! How can I help you today?", nullable=False)
    primary_color = Column(String(32), default="#4F46E5", nullable=False)
    position = Column(String(16), default="right", nullable=False)
    status = Column(String(32), default="active", nullable=False)
    sync_enabled = Column(Boolean, default=False, nullable=False)
    sync_interval_hours = Column(Integer, default=168, nullable=False)
    last_synced_at = Column(DateTime(timezone=True), nullable=True)
    next_sync_at = Column(DateTime(timezone=True), nullable=True)
    last_sync_summary = Column(JSON, nullable=True)
    sync_status = Column(String(32), default="idle", nullable=False)
    system_prompt_override = Column(Text, nullable=True)
    industry = Column(String(128), nullable=True, default="General")
    chatbot_purpose = Column(String(255), nullable=True, default="Customer Support & Product Guidance")
    response_tone = Column(String(64), nullable=True, default="Professional, friendly, and helpful")
    escalation_contact = Column(String(255), nullable=True)
    support_url = Column(String(1024), nullable=True)
    business_rules = Column(JSON, nullable=True, default=list)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    sources = relationship("WebsiteSource", back_populates="website", cascade="all, delete-orphan")
    conversations = relationship("Conversation", back_populates="website", cascade="all, delete-orphan")
    visitors = relationship("Visitor", back_populates="website", cascade="all, delete-orphan")
    crawl_jobs = relationship("CrawlJob", back_populates="website", cascade="all, delete-orphan", order_by="desc(CrawlJob.created_at)")


class CrawlJob(Base):
    __tablename__ = "crawl_jobs"

    id = Column(PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    website_id = Column(PG_UUID(as_uuid=True), ForeignKey("websites.id", ondelete="CASCADE"), index=True, nullable=False)
    website_url = Column(String(1024), nullable=False)
    status = Column(String(32), default="pending", nullable=False)  # pending, crawling, processing, completed, partially_completed, failed
    pages_discovered = Column(Integer, default=0, nullable=False)
    pages_crawled = Column(Integer, default=0, nullable=False)
    pages_failed = Column(Integer, default=0, nullable=False)
    total_chunks = Column(Integer, default=0, nullable=False)
    error_message = Column(Text, nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    website = relationship("Website", back_populates="crawl_jobs")

    @property
    def job_id(self):
        return self.id

    @property
    def crawl_job_id(self):
        return self.id

    __table_args__ = (
        Index("idx_crawl_jobs_website_status", "website_id", "status"),
    )


class WebsiteSource(Base):
    __tablename__ = "website_sources"

    id = Column(PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    website_id = Column(PG_UUID(as_uuid=True), ForeignKey("websites.id", ondelete="CASCADE"), index=True, nullable=False)
    source_type = Column(String(32), nullable=False)  # "document", "crawl"
    source_reference = Column(String(1024), nullable=False)  # filename or URL
    document_name = Column(String(255), nullable=True)
    content_hash = Column(String(64), nullable=True, index=True)
    total_chunks = Column(Integer, default=0, nullable=False)
    status = Column(String(32), default="pending", nullable=False)  # "pending", "processing", "completed", "failed"
    error_message = Column(Text, nullable=True)
    meta_info = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    website = relationship("Website", back_populates="sources")

    __table_args__ = (
        Index("idx_website_sources_tenant", "website_id", "status"),
    )


class Visitor(Base):
    __tablename__ = "visitors"

    id = Column(PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    website_id = Column(PG_UUID(as_uuid=True), ForeignKey("websites.id", ondelete="CASCADE"), index=True, nullable=False)
    visitor_id = Column(String(128), index=True, nullable=False)
    email = Column(String(320), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    website = relationship("Website", back_populates="visitors")

    __table_args__ = (
        Index("idx_visitors_website_visitor", "website_id", "visitor_id", unique=True),
    )


class Conversation(Base):
    __tablename__ = "conversations"

    id = Column(PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    website_id = Column(PG_UUID(as_uuid=True), ForeignKey("websites.id", ondelete="CASCADE"), index=True, nullable=False)
    session_id = Column(String(128), index=True, nullable=False)
    visitor_id = Column(String(128), index=True, nullable=True)
    title = Column(String(255), nullable=True)
    customer_name = Column(String(255), nullable=True)
    customer_email = Column(String(320), nullable=True)
    transcript_status = Column(String(32), default="active", nullable=False)  # active, pending_finalization, finalized
    transcript_scheduled_at = Column(DateTime(timezone=True), nullable=True)
    transcript_finalized_at = Column(DateTime(timezone=True), nullable=True)
    last_activity_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    website = relationship("Website", back_populates="conversations")
    messages = relationship("Message", back_populates="conversation", cascade="all, delete-orphan", order_by="Message.created_at")

    __table_args__ = (
        Index("idx_conv_website_session", "website_id", "session_id", unique=True),
        Index("idx_conv_website_visitor", "website_id", "visitor_id"),
    )


class Message(Base):
    __tablename__ = "messages"

    id = Column(PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    conversation_id = Column(PG_UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), index=True, nullable=False)
    role = Column(String(32), nullable=False)  # "user", "assistant", "system"
    content = Column(Text, nullable=False)
    sources = Column(JSON, nullable=True)
    resources_meta = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    conversation = relationship("Conversation", back_populates="messages")


class Customer(Base):
    """SaaS customer account owning zero or more websites/tenants."""
    __tablename__ = "customers"

    id = Column(PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email = Column(String(255), unique=True, index=True, nullable=False)
    password_hash = Column(String(512), nullable=False)
    full_name = Column(String(255), default="", nullable=False)
    company_name = Column(String(255), default="", nullable=False)
    status = Column(String(32), default="active", nullable=False)  # active, suspended, deleted
    email_verified = Column(Boolean, default=False, nullable=False)
    verification_token = Column(String(128), nullable=True)
    password_reset_token = Column(String(128), nullable=True)
    last_login_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class WebsitePage(Base):
    """Per-page content hash and sync state tracking for incremental website synchronization."""
    __tablename__ = "website_pages"

    id = Column(PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    website_id = Column(PG_UUID(as_uuid=True), ForeignKey("websites.id", ondelete="CASCADE"), index=True, nullable=False)
    normalized_url = Column(String(1024), nullable=False)
    content_hash = Column(String(64), nullable=True)
    etag = Column(String(255), nullable=True)
    last_modified = Column(String(255), nullable=True)
    last_http_status = Column(Integer, nullable=True)
    consecutive_404_count = Column(Integer, default=0, nullable=False)
    last_checked_at = Column(DateTime(timezone=True), nullable=True)
    last_updated_at = Column(DateTime(timezone=True), nullable=True)
    page_status = Column(String(32), default="active", nullable=False)  # active, deleted, error
    last_error = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    __table_args__ = (
        Index("uq_website_pages_website_url", "website_id", "normalized_url", unique=True),
        Index("idx_website_pages_status", "website_id", "page_status"),
    )


class SupportRequest(Base):
    """Human support escalation ticket submitted via the chatbot widget."""
    __tablename__ = "support_requests"

    id = Column(PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    reference_id = Column(String(32), unique=True, index=True, nullable=False)
    website_id = Column(PG_UUID(as_uuid=True), ForeignKey("websites.id", ondelete="CASCADE"), index=True, nullable=False)
    conversation_id = Column(PG_UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="SET NULL"), index=True, nullable=True)
    session_id = Column(String(128), index=True, nullable=False)
    visitor_id = Column(String(128), nullable=True)
    customer_name = Column(String(255), nullable=False)
    customer_email = Column(String(320), nullable=False)
    plugin_name = Column(String(255), nullable=False)
    subject = Column(String(255), nullable=False)
    description = Column(Text, nullable=False)
    status = Column(String(32), default="open", nullable=False)  # open, in_progress, resolved, closed
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    __table_args__ = (
        Index("idx_support_requests_tenant_status", "website_id", "status"),
    )


class EmailOutbox(Base):
    """Persistent, idempotent email delivery & retry queue (support notifications + chat transcripts)."""
    __tablename__ = "email_outbox"

    id = Column(PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    idempotency_key = Column(String(255), unique=True, index=True, nullable=False)
    website_id = Column(PG_UUID(as_uuid=True), ForeignKey("websites.id", ondelete="CASCADE"), index=True, nullable=False)
    conversation_id = Column(PG_UUID(as_uuid=True), nullable=True)
    support_request_id = Column(PG_UUID(as_uuid=True), nullable=True)
    email_type = Column(String(64), nullable=False)  # support_notification, transcript_customer, transcript_support
    recipient_email = Column(String(320), nullable=False)
    subject = Column(String(500), nullable=False)
    html_body = Column(Text, nullable=False)
    text_body = Column(Text, nullable=False)
    status = Column(String(32), default="pending", nullable=False)  # pending, sending, sent, failed
    attempts = Column(Integer, default=0, nullable=False)
    max_attempts = Column(Integer, default=5, nullable=False)
    next_attempt_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    last_error = Column(Text, nullable=True)
    sent_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    __table_args__ = (
        Index("idx_email_outbox_status_next", "status", "next_attempt_at"),
    )
