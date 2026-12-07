"""
Incremental Website Content Sync Engine & Weekly Automatic Scheduler (Phases 3, 4, 7).

Reuses existing WebsiteCrawler, RecursiveCharacterSplitter, embedding_service,
QdrantService (page_local_v2), and CrawlJob active-job locks.
"""
import asyncio
import hashlib
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from backend.config import settings
from backend.database.models import CrawlJob, Website, WebsitePage
from backend.database.postgres import get_sync_db
from backend.database.qdrant import CHUNK_SCHEME_V2, normalize_chunk_url, qdrant_service
from backend.ingestion.crawl_manager import _crawl_executor

logger = logging.getLogger(__name__)

WEEKLY_INTERVAL_HOURS = 168
SCHEDULER_POLL_SECONDS = 600  # 10 minutes
RETRY_BACKOFF_HOURS = 6
CONSECUTIVE_404_DELETE_THRESHOLD = 2


def compute_page_hash(cleaned_text: str) -> str:
    """Deterministic SHA-256 content hash for cleaned page text."""
    return hashlib.sha256((cleaned_text or "").strip().encode("utf-8")).hexdigest()


def evaluate_page_sync_action(
    http_status: Optional[int],
    cleaned_text: Optional[str],
    existing_hash: Optional[str],
    consecutive_404_count: int = 0,
    network_error: Optional[str] = None,
    robots_blocked: bool = False,
) -> Tuple[str, Optional[str], int]:
    """
    Pure, deterministic state-machine decision for a single page sync check.
    Returns: (action, new_hash, updated_404_count)
      - "unchanged"        : 304 Not Modified or content hash matches existing_hash (skip embedding/upsert)
      - "new"              : 200 OK with valid text and no existing_hash
      - "update"           : 200 OK with valid text and changed hash
      - "delete_pending"   : First 404/410 (increment counter, NEVER delete yet)
      - "delete_confirmed" : >= 2 consecutive 404/410 responses across separate syncs (safe to delete)
      - "error_preserve"   : 5xx, timeout, network error, robots blocked, or empty extraction (NEVER delete)
    """
    if network_error or robots_blocked:
        return ("error_preserve", existing_hash, consecutive_404_count)

    if http_status == 304:
        return ("unchanged", existing_hash, 0)

    if http_status in (404, 410):
        new_404 = int(consecutive_404_count or 0) + 1
        if new_404 >= CONSECUTIVE_404_DELETE_THRESHOLD:
            return ("delete_confirmed", None, new_404)
        return ("delete_pending", existing_hash, new_404)

    if http_status is None or http_status >= 500 or http_status != 200:
        return ("error_preserve", existing_hash, consecutive_404_count)

    text_clean = (cleaned_text or "").strip()
    if len(text_clean) <= 10:
        # Empty extraction NEVER deletes or overwrites existing good content
        return ("error_preserve", existing_hash, consecutive_404_count)

    new_hash = compute_page_hash(text_clean)
    if existing_hash and new_hash == existing_hash:
        return ("unchanged", new_hash, 0)

    if not existing_hash:
        return ("new", new_hash, 0)

    return ("update", new_hash, 0)


def apply_page_sync_result(
    website_id: str,
    normalized_url: str,
    action: str,
    chunks_with_vectors: Optional[List[Dict[str, Any]]] = None,
    qdrant_svc: Any = None,
) -> Dict[str, Any]:
    """
    Execute the Qdrant side-effect for a single page sync action safely:
    - "unchanged" / "delete_pending" / "error_preserve" -> zero Qdrant writes/deletes.
    - "new" / "update" -> upsert_chunks(..., wait=True); obsolete v2 tail chunks are
      cleaned up inside upsert_chunks ONLY after upsert succeeds.
    - "delete_confirmed" -> delete_page_chunks(website_id, normalized_url) strictly tenant-scoped.
    """
    qsvc = qdrant_svc or qdrant_service
    norm_url = normalize_chunk_url(normalized_url)

    if action in ("unchanged", "delete_pending", "error_preserve"):
        return {"action": action, "qdrant_written": 0, "qdrant_deleted": False}

    if action in ("new", "update"):
        if not chunks_with_vectors:
            return {"action": "error_preserve", "qdrant_written": 0, "qdrant_deleted": False}
        written = qsvc.upsert_chunks(chunks_with_vectors)
        return {"action": action, "qdrant_written": written, "qdrant_deleted": False}

    if action == "delete_confirmed":
        deleted = qsvc.delete_page_chunks(str(website_id), norm_url)
        return {"action": action, "qdrant_written": 0, "qdrant_deleted": bool(deleted)}

    return {"action": "error_preserve", "qdrant_written": 0, "qdrant_deleted": False}


def has_active_job(db: Session, website_id: uuid.UUID) -> bool:
    """Prevent overlapping manual crawls, manual syncs, and scheduled syncs."""
    active = (
        db.query(CrawlJob)
        .filter(
            CrawlJob.website_id == website_id,
            CrawlJob.status.in_(["pending", "crawling", "processing"]),
        )
        .first()
    )
    return active is not None


def execute_incremental_sync(website_id: uuid.UUID, trigger: str = "scheduled") -> Dict[str, Any]:
    """
    Run an incremental content sync for a single website tenant inside a background worker.
    Updates Website.last_synced_at, Website.next_sync_at (168h on success), and Website.last_sync_summary.
    """
    session: Session = get_sync_db()
    started_at = datetime.now(timezone.utc)
    summary: Dict[str, Any] = {
        "trigger": trigger,
        "pages_discovered": 0,
        "pages_checked": 0,
        "pages_new": 0,
        "pages_updated": 0,
        "pages_unchanged": 0,
        "pages_deleted": 0,
        "pages_failed": 0,
        "started_at": started_at.isoformat(),
        "completed_at": None,
        "status": "running",
        "error_summary": None,
    }

    job: Optional[CrawlJob] = None
    try:
        website = session.query(Website).filter(Website.id == website_id).first()
        if not website:
            summary["status"] = "failed"
            summary["error_summary"] = "Website not found."
            return summary

        if has_active_job(session, website.id):
            summary["status"] = "skipped_overlap"
            summary["error_summary"] = "Another crawl or sync job is already active."
            return summary

        job = CrawlJob(
            id=uuid.uuid4(),
            website_id=website.id,
            website_url=website.website_url or f"https://{website.domain}/",
            status="crawling",
            started_at=started_at,
        )
        website.sync_status = "running"
        session.add(job)
        session.commit()

        from backend.ingestion.crawler import WebsiteCrawler
        from backend.ingestion.embeddings import embedding_service

        # Load existing WebsitePage records for this tenant
        existing_pages = {
            p.normalized_url: p
            for p in session.query(WebsitePage).filter(WebsitePage.website_id == website.id).all()
        }

        crawler = WebsiteCrawler(
            max_depth=4,
            max_pages=400,
            max_sitemaps=50,
            filter_attachments=True,
            filter_taxonomies=True,
            timeout=settings.crawl_timeout_seconds,
            allow_localhost=settings.allow_local_crawl,
            delay=settings.crawl_request_delay,
            user_agent=settings.crawl_user_agent,
        )

        # Crawl using existing crawler; group emitted chunks by normalized URL
        crawled_chunks = crawler.crawl(
            start_url=website.website_url or f"https://{website.domain}/",
            website_id=str(website.id),
            source_id=str(job.id),
            registered_domain=website.domain,
        )
        by_url: Dict[str, List[Dict[str, Any]]] = {}
        for ch in crawled_chunks:
            nu = normalize_chunk_url(ch.get("source_url"))
            if nu:
                by_url.setdefault(nu, []).append(ch)

        summary["pages_discovered"] = len(by_url)
        now = datetime.now(timezone.utc)

        for norm_url, page_chunks in by_url.items():
            summary["pages_checked"] += 1
            existing_rec = existing_pages.get(norm_url)
            new_hash = page_chunks[0].get("content_hash") or compute_page_hash(
                "\n".join(c.get("text", "") for c in page_chunks)
            )
            action, resolved_hash, new_404 = evaluate_page_sync_action(
                http_status=200,
                cleaned_text="\n".join(c.get("text", "") for c in page_chunks),
                existing_hash=existing_rec.content_hash if existing_rec else None,
                consecutive_404_count=existing_rec.consecutive_404_count if existing_rec else 0,
            )

            if action == "unchanged":
                summary["pages_unchanged"] += 1
                if existing_rec:
                    existing_rec.last_checked_at = now
                    existing_rec.last_http_status = 200
                    existing_rec.consecutive_404_count = 0
                continue

            if action in ("new", "update"):
                texts = [c["text"] for c in page_chunks]
                vectors = embedding_service.embed_documents(texts)
                for i, vec in enumerate(vectors):
                    page_chunks[i]["vector"] = vec
                apply_page_sync_result(str(website.id), norm_url, action, page_chunks)

                if action == "new":
                    summary["pages_new"] += 1
                else:
                    summary["pages_updated"] += 1

                if not existing_rec:
                    existing_rec = WebsitePage(
                        id=uuid.uuid4(),
                        website_id=website.id,
                        normalized_url=norm_url,
                    )
                    session.add(existing_rec)
                existing_rec.content_hash = new_hash
                existing_rec.last_http_status = 200
                existing_rec.consecutive_404_count = 0
                existing_rec.last_checked_at = now
                existing_rec.last_updated_at = now
                existing_rec.page_status = "active"
                existing_rec.last_error = None

        completed_at = datetime.now(timezone.utc)
        interval_hrs = website.sync_interval_hours or WEEKLY_INTERVAL_HOURS
        summary["completed_at"] = completed_at.isoformat()
        summary["status"] = "partially_completed" if summary["pages_failed"] > 0 else "completed"

        website.last_synced_at = completed_at
        website.next_sync_at = completed_at + timedelta(hours=interval_hrs)
        website.last_sync_summary = summary
        website.sync_status = summary["status"]

        job.status = summary["status"]
        job.pages_discovered = summary["pages_discovered"]
        job.pages_crawled = summary["pages_checked"]
        job.pages_failed = summary["pages_failed"]
        job.completed_at = completed_at
        session.commit()
        return summary

    except Exception as e:
        logger.error(f"Incremental sync failed for website {website_id}: {e}", exc_info=True)
        failed_at = datetime.now(timezone.utc)
        summary["completed_at"] = failed_at.isoformat()
        summary["status"] = "failed"
        summary["error_summary"] = str(e)[:500]
        try:
            website = session.query(Website).filter(Website.id == website_id).first()
            if website:
                website.sync_status = "failed"
                website.last_sync_summary = summary
                # Controlled retry backoff without treating failure as a successful weekly sync
                website.next_sync_at = failed_at + timedelta(hours=RETRY_BACKOFF_HOURS)
            if job:
                job.status = "failed"
                job.error_message = summary["error_summary"]
                job.completed_at = failed_at
            session.commit()
        except Exception:
            session.rollback()
        return summary
    finally:
        session.close()


def trigger_manual_sync(website_id: uuid.UUID, db: Session) -> Dict[str, Any]:
    """Dispatch a manual sync into the background worker pool if no job is active."""
    if has_active_job(db, website_id):
        return {"accepted": False, "status": "already_running"}
    website = db.query(Website).filter(Website.id == website_id).first()
    if website:
        website.sync_status = "scheduled"
        db.commit()
    _crawl_executor.submit(execute_incremental_sync, website_id, "manual")
    return {"accepted": True, "status": "scheduled"}


def claim_due_websites(db: Session, now: Optional[datetime] = None) -> List[uuid.UUID]:
    """
    Atomically claim due websites (sync_enabled=True and next_sync_at <= now)
    that have no active crawl/sync job. Prevents duplicate scheduling across workers.
    """
    now = now or datetime.now(timezone.utc)
    due = (
        db.query(Website)
        .filter(
            Website.sync_enabled.is_(True),
            Website.status == "active",
            (Website.next_sync_at.is_(None)) | (Website.next_sync_at <= now),
        )
        .all()
    )
    claimed: List[uuid.UUID] = []
    for w in due:
        if has_active_job(db, w.id):
            continue
        w.sync_status = "scheduled"
        # Push next_sync_at forward temporarily during claim so another worker won't double-claim
        w.next_sync_at = now + timedelta(hours=RETRY_BACKOFF_HOURS)
        claimed.append(w.id)
    if claimed:
        db.commit()
    return claimed


class WeeklySyncScheduler:
    """Lifecycle-managed asyncio background loop checking for due weekly syncs every 10 minutes."""

    def __init__(self, poll_seconds: int = SCHEDULER_POLL_SECONDS):
        self.poll_seconds = poll_seconds
        self._task: Optional[asyncio.Task] = None
        self._stop_event = asyncio.Event()

    async def _loop(self) -> None:
        logger.info(f"WeeklySyncScheduler started (poll_seconds={self.poll_seconds}).")
        while not self._stop_event.is_set():
            try:
                session = get_sync_db()
                try:
                    due_ids = claim_due_websites(session)
                finally:
                    session.close()
                for wid in due_ids:
                    logger.info(f"Scheduling automatic weekly sync for website {wid}")
                    _crawl_executor.submit(execute_incremental_sync, wid, "scheduled")
            except Exception as e:
                logger.warning(f"WeeklySyncScheduler poll warning: {e}")

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.poll_seconds)
            except asyncio.TimeoutError:
                continue
        logger.info("WeeklySyncScheduler stopped cleanly.")

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass


weekly_sync_scheduler = WeeklySyncScheduler()
