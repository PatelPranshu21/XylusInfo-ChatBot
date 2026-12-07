"""
Persistent background worker for:
1. Transcript finalization (3-minute delay after close or inactivity, recoverable across restarts).
2. Idempotent dual-recipient transcript email queueing (customer + support).
3. EmailOutbox delivery with exponential backoff retries.
"""
import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import and_, update
from sqlalchemy.orm import Session

from backend.config import settings
from backend.database.models import Conversation, EmailOutbox, Message, SupportRequest, Visitor, Website
from backend.database.postgres import SyncSessionLocal
from backend.services.email_service import (
    SMTPNotConfiguredError,
    build_transcript_email,
    email_service,
)

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def enqueue_email_idempotent(
    db: Session,
    *,
    idempotency_key: str,
    website_id: uuid.UUID,
    email_type: str,
    recipient_email: str,
    subject: str,
    html_body: str,
    text_body: str,
    conversation_id: Optional[uuid.UUID] = None,
    support_request_id: Optional[uuid.UUID] = None,
) -> Optional[EmailOutbox]:
    """Insert an EmailOutbox row if idempotency_key does not already exist."""
    existing = (
        db.query(EmailOutbox)
        .filter(EmailOutbox.idempotency_key == idempotency_key)
        .first()
    )
    if existing:
        return existing

    row = EmailOutbox(
        id=uuid.uuid4(),
        idempotency_key=idempotency_key,
        website_id=website_id,
        conversation_id=conversation_id,
        support_request_id=support_request_id,
        email_type=email_type,
        recipient_email=recipient_email.strip(),
        subject=subject[:500],
        html_body=html_body,
        text_body=text_body,
        status="pending",
        attempts=0,
        max_attempts=max(1, int(getattr(settings, "email_max_retries", 5) or 5)),
        next_attempt_at=_utcnow(),
    )
    db.add(row)
    return row


def finalize_due_conversations(db: Session, now: Optional[datetime] = None) -> int:
    """
    Atomically finalize conversations whose 3-minute close or inactivity window has elapsed.
    Enqueues idempotent transcript emails for BOTH customer and support.
    Returns number of conversations finalized.
    """
    now = now or _utcnow()
    delay_sec = int(getattr(settings, "transcript_delay_seconds", 180) or 180)
    inactivity_cutoff = now - timedelta(seconds=delay_sec)

    # Find candidates: either pending_finalization & scheduled_at <= now,
    # OR active & last_activity_at <= inactivity_cutoff
    candidates = (
        db.query(Conversation)
        .filter(
            (
                and_(
                    Conversation.transcript_status == "pending_finalization",
                    Conversation.transcript_scheduled_at <= now,
                )
            )
            | (
                and_(
                    Conversation.transcript_status == "active",
                    Conversation.last_activity_at.isnot(None),
                    Conversation.last_activity_at <= inactivity_cutoff,
                )
            )
        )
        .limit(50)
        .all()
    )

    finalized_count = 0
    for conv in candidates:
        # Atomic claim so only one worker can finalize this conversation
        claim = db.execute(
            update(Conversation)
            .where(
                Conversation.id == conv.id,
                Conversation.transcript_status.in_(["pending_finalization", "active"]),
            )
            .values(
                transcript_status="finalized",
                transcript_finalized_at=now,
            )
        )
        if claim.rowcount != 1:
            db.rollback()
            continue

        messages = (
            db.query(Message)
            .filter(Message.conversation_id == conv.id)
            .order_by(Message.created_at.asc())
            .all()
        )
        if not messages:
            db.commit()
            continue

        website = db.query(Website).filter(Website.id == conv.website_id).first()
        website_name = website.website_name if website else "XylusThemes"

        # Resolve customer email (conversation -> visitor fallback)
        cust_email = (conv.customer_email or "").strip()
        if not cust_email and conv.visitor_id:
            vis = (
                db.query(Visitor)
                .filter(
                    Visitor.website_id == conv.website_id,
                    Visitor.visitor_id == conv.visitor_id,
                )
                .first()
            )
            if vis and vis.email:
                cust_email = vis.email.strip()

        # Check for any linked SupportRequest reference ID
        support_req = (
            db.query(SupportRequest)
            .filter(SupportRequest.conversation_id == conv.id)
            .order_by(SupportRequest.created_at.desc())
            .first()
        )
        support_ref_id = support_req.reference_id if support_req else None
        resolved_name = (
            (conv.customer_name or "").strip()
            or ((support_req.customer_name or "").strip() if support_req else "")
            or None
        )

        msg_dicts = []
        for m in messages:
            meta = m.resources_meta if isinstance(m.resources_meta, dict) else {}
            msg_dicts.append({
                "role": m.role,
                "content": m.content,
                "created_at": m.created_at,
                "doc_images": meta.get("doc_images") or [],
                "helpful_resources": meta.get("helpful_resources") or [],
            })
        started_at = messages[0].created_at if messages else conv.created_at
        ended_at = messages[-1].created_at if messages else now

        # 1. Enqueue customer transcript email (if customer email exists)
        if cust_email:
            subj_c, html_c, txt_c = build_transcript_email(
                website_name=website_name,
                recipient_role="customer",
                session_id=conv.session_id,
                customer_name=resolved_name,
                customer_email=cust_email,
                started_at=started_at,
                ended_at=ended_at,
                messages=msg_dicts,
                support_reference_id=support_ref_id,
            )
            enqueue_email_idempotent(
                db,
                idempotency_key=f"transcript:{conv.id}:customer",
                website_id=conv.website_id,
                conversation_id=conv.id,
                email_type="transcript_customer",
                recipient_email=cust_email,
                subject=subj_c,
                html_body=html_c,
                text_body=txt_c,
            )

        # 2. Enqueue XylusThemes support transcript email
        support_email = (getattr(settings, "xylus_support_email", "") or "").strip()
        if support_email:
            subj_s, html_s, txt_s = build_transcript_email(
                website_name=website_name,
                recipient_role="support",
                session_id=conv.session_id,
                customer_name=resolved_name,
                customer_email=cust_email or None,
                started_at=started_at,
                ended_at=ended_at,
                messages=msg_dicts,
                support_reference_id=support_ref_id,
            )
            enqueue_email_idempotent(
                db,
                idempotency_key=f"transcript:{conv.id}:support",
                website_id=conv.website_id,
                conversation_id=conv.id,
                email_type="transcript_support",
                recipient_email=support_email,
                subject=subj_s,
                html_body=html_s,
                text_body=txt_s,
            )

        db.commit()
        finalized_count += 1

    return finalized_count


def recover_stale_sending_emails(db: Session, now: Optional[datetime] = None, stale_seconds: int = 300) -> int:
    """
    Reset EmailOutbox rows stranded in 'sending' state (e.g. after a sudden container crash)
    back to 'pending' so they are safely retried without losing queued emails.
    """
    now = now or _utcnow()
    cutoff = now - timedelta(seconds=stale_seconds)
    res = db.execute(
        update(EmailOutbox)
        .where(
            EmailOutbox.status == "sending",
            EmailOutbox.updated_at <= cutoff,
        )
        .values(status="pending", next_attempt_at=now)
    )
    if res.rowcount:
        db.commit()
        logger.warning(f"Recovered {res.rowcount} stale 'sending' EmailOutbox row(s) back to 'pending'.")
    return int(res.rowcount or 0)


def process_email_outbox(db: Session, now: Optional[datetime] = None, sender=None) -> int:
    """
    Deliver due pending EmailOutbox rows with exponential backoff on failure.
    Returns count of emails successfully sent.
    """
    now = now or _utcnow()
    recover_stale_sending_emails(db, now=now)
    send_fn = sender or email_service.send_email

    due_rows = (
        db.query(EmailOutbox)
        .filter(
            EmailOutbox.status == "pending",
            EmailOutbox.next_attempt_at <= now,
        )
        .order_by(EmailOutbox.next_attempt_at.asc())
        .limit(25)
        .all()
    )

    sent_count = 0
    for row in due_rows:
        # Atomic claim to prevent duplicate concurrent delivery
        claim = db.execute(
            update(EmailOutbox)
            .where(EmailOutbox.id == row.id, EmailOutbox.status == "pending")
            .values(status="sending")
        )
        db.commit()
        if claim.rowcount != 1:
            continue

        try:
            send_fn(
                to_email=row.recipient_email,
                subject=row.subject,
                html_body=row.html_body,
                text_body=row.text_body,
            )
            row.status = "sent"
            row.attempts += 1
            row.sent_at = _utcnow()
            row.last_error = None
            db.commit()
            sent_count += 1
        except Exception as exc:
            row.attempts += 1
            err_msg = str(exc)[:500]
            row.last_error = err_msg
            if row.attempts >= row.max_attempts:
                row.status = "failed"
                logger.error(
                    f"EmailOutbox {row.id} ({row.email_type}) permanently failed after {row.attempts} attempts: {err_msg}"
                )
            else:
                backoff_sec = min(3600, 60 * (2 ** (row.attempts - 1)))
                row.status = "pending"
                row.next_attempt_at = _utcnow() + timedelta(seconds=backoff_sec)
                if not isinstance(exc, SMTPNotConfiguredError):
                    logger.warning(
                        f"EmailOutbox {row.id} ({row.email_type}) attempt {row.attempts} failed; retry in {backoff_sec}s."
                    )
            db.commit()

    return sent_count


class TranscriptAndEmailWorker:
    """Lifecycle-managed asyncio background worker recovering pending jobs on startup."""

    def __init__(self, poll_seconds: int = 15):
        self.poll_seconds = poll_seconds
        self._task: Optional[asyncio.Task] = None
        self._stop_event: Optional[asyncio.Event] = None

    def start(self):
        if self._task and not self._task.done():
            return
        self._stop_event = asyncio.Event()
        self._task = asyncio.create_task(self._run_loop())
        logger.info(f"TranscriptAndEmailWorker started (poll_seconds={self.poll_seconds}).")

    async def stop(self):
        if self._stop_event:
            self._stop_event.set()
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("TranscriptAndEmailWorker stopped.")

    def _run_once_sync(self):
        db = SyncSessionLocal()
        try:
            finalize_due_conversations(db)
            process_email_outbox(db)
        except Exception as exc:
            logger.error(f"TranscriptAndEmailWorker tick error: {exc}")
        finally:
            db.close()

    async def _run_loop(self):
        while self._stop_event and not self._stop_event.is_set():
            await asyncio.to_thread(self._run_once_sync)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.poll_seconds)
            except asyncio.TimeoutError:
                continue


transcript_email_worker = TranscriptAndEmailWorker(poll_seconds=15)
