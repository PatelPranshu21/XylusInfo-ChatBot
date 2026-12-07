import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Optional, Dict, Any
from concurrent.futures import ThreadPoolExecutor
from sqlalchemy.orm import Session

from backend.config import settings
from backend.database.postgres import get_sync_db
from backend.database.models import Website, WebsiteSource, CrawlJob
from backend.database.qdrant import qdrant_service
from backend.ingestion.crawler import WebsiteCrawler
from backend.ingestion.embeddings import embedding_service

logger = logging.getLogger(__name__)

# Dedicated thread pool executor for background crawling tasks so API event loop remains unblocked
_crawl_executor = ThreadPoolExecutor(max_workers=3, thread_name_prefix="crawler_worker")


def execute_crawl_job(
    job_id: uuid.UUID,
    max_depth: Optional[int] = None,
    max_pages: Optional[int] = None,
    max_sitemaps: Optional[int] = None,
    filter_attachments: Optional[bool] = None,
    filter_taxonomies: Optional[bool] = None,
) -> None:
    """
    Worker function executed in background thread:
    - Sets job status to 'crawling'
    - Executes WebsiteCrawler with progress reporting
    - Computes vector embeddings
    - Upserts chunks into Qdrant with website tenant ID
    - Records WebsiteSource and updates final CrawlJob status
    """
    logger.info(f"Starting background crawl execution for job {job_id}")
    session: Session = get_sync_db()

    try:
        job = session.query(CrawlJob).filter(CrawlJob.id == job_id).first()
        if not job:
            logger.error(f"CrawlJob {job_id} not found in database.")
            return

        website = session.query(Website).filter(Website.id == job.website_id).first()
        if not website:
            job.status = "failed"
            job.error_message = f"Associated website {job.website_id} does not exist."
            job.completed_at = datetime.now(timezone.utc)
            session.commit()
            return

        # 1. Update status to crawling
        job.status = "crawling"
        job.started_at = datetime.now(timezone.utc)
        session.commit()

        # Determine if local network crawl is authorized
        is_local_domain = website.domain in ("localhost", "127.0.0.1", "host.docker.internal", "*")
        allow_local = settings.allow_local_crawl or is_local_domain

        depth = max_depth if (max_depth is not None and max_depth > 0) else settings.max_crawl_depth
        pages = max_pages if (max_pages is not None and max_pages > 0) else settings.max_crawl_pages
        sitemaps = max_sitemaps if (max_sitemaps is not None and max_sitemaps > 0) else settings.max_crawl_sitemaps
        f_attachments = filter_attachments if filter_attachments is not None else settings.crawl_filter_attachments
        f_taxonomies = filter_taxonomies if filter_taxonomies is not None else settings.crawl_filter_taxonomies

        crawler = WebsiteCrawler(
            max_depth=depth,
            max_pages=pages,
            max_sitemaps=sitemaps,
            filter_attachments=f_attachments,
            filter_taxonomies=f_taxonomies,
            timeout=settings.crawl_timeout_seconds,
            allow_localhost=allow_local,
            delay=settings.crawl_request_delay,
            explore_clicks=settings.crawl_explore_clicks,
            max_explore_clicks=settings.crawl_max_explore_clicks,
            user_agent=settings.crawl_user_agent,
        )

        def on_progress(discovered: int, crawled: int, failed: int):
            try:
                job.pages_discovered = discovered
                job.pages_crawled = crawled
                job.pages_failed = failed
                session.commit()
            except Exception as pe:
                logger.debug(f"Progress update warning for job {job_id}: {pe}")

        # 2. Run crawl
        chunks_data = crawler.crawl(
            start_url=job.website_url,
            website_id=str(website.id),
            source_id=str(job.id),
            registered_domain=website.domain,
            progress_callback=on_progress,
        )

        # 3. Process and ingest chunks into Qdrant
        if chunks_data:
            job.status = "processing"
            session.commit()

            texts = [c["text"] for c in chunks_data]
            vectors = embedding_service.embed_documents(texts)
            for i, vec in enumerate(vectors):
                chunks_data[i]["vector"] = vec

            # Safe replacement strategy:
            # Step 1: Upsert new chunks into Qdrant first with deterministic point IDs.
            # If upsert fails or encounters an error, pre-existing chunks remain completely intact.
            qdrant_service.upsert_chunks(chunks_data)

            # Record or update WebsiteSource record with full coverage diagnostics (G15)
            diag = getattr(crawler, "coverage_diagnostics", {})
            meta_payload = {
                "pages_discovered": diag.get("pages_discovered", job.pages_discovered),
                "pages_queued": diag.get("pages_queued", job.pages_crawled),
                "pages_crawled": diag.get("pages_crawled", job.pages_crawled),
                "pages_failed": diag.get("pages_failed", job.pages_failed),
                "pages_skipped": diag.get("pages_skipped", 0),
                "pages_pending": diag.get("pages_pending", 0),
                "interactive_states_explored": diag.get("interactive_states_explored", 0),
                "coverage_score": diag.get("coverage_score", 1.0),
                "sitemaps_discovered": diag.get("sitemaps_discovered", 0),
                "sitemaps_processed": diag.get("sitemaps_processed", 0),
                "sitemaps_failed": diag.get("sitemaps_failed", 0),
                "unique_urls_discovered": diag.get("unique_urls_discovered", job.pages_discovered),
                "urls_excluded_by_filter": diag.get("urls_excluded_by_filter", 0),
                "reached_max_pages": diag.get("reached_max_pages", False),
                "stop_reason": diag.get("stop_reason", "completed"),
                "status_distribution": diag.get("status_distribution", {}),
            }

            source_record = WebsiteSource(
                id=job.id,
                website_id=website.id,
                source_type="website",
                source_reference=job.website_url,
                document_name=job.website_url,
                total_chunks=len(chunks_data),
                status="completed",
                meta_info=meta_payload,
            )
            session.merge(source_record)

            # Ensure job record in PostgreSQL reflects exact crawler diagnostics
            job.pages_discovered = diag.get("pages_discovered", job.pages_discovered)
            job.pages_crawled = diag.get("pages_crawled", job.pages_crawled)
            job.pages_failed = diag.get("pages_failed", job.pages_failed)
            job.total_chunks = len(chunks_data)
            if job.pages_failed > 0 and job.pages_crawled > 0:
                job.status = "partially_completed"
            else:
                job.status = "completed"
            job.completed_at = datetime.now(timezone.utc)
            session.commit()
            logger.info(f"Crawl job {job_id} successfully completed with {len(chunks_data)} chunks.")

        else:
            # No content chunks found
            job.status = "failed"
            job.total_chunks = 0
            if job.pages_failed > 0 and job.pages_crawled == 0:
                job.error_message = (
                    f"Failed to crawl any accessible pages from '{job.website_url}'. "
                    f"Check domain connectivity, robots.txt, or authorization."
                )
            else:
                job.error_message = (
                    f"Crawl completed with 0 readable text chunks from '{job.website_url}'. "
                    f"The page may have no indexable content or failed to render."
                )
            job.completed_at = datetime.now(timezone.utc)
            session.commit()
            logger.warning(f"Crawl job {job_id} finished with 0 chunks (status={job.status}).")

    except Exception as e:
        logger.error(f"Unhandled error in crawl job {job_id}: {e}", exc_info=True)
        try:
            job = session.query(CrawlJob).filter(CrawlJob.id == job_id).first()
            if job:
                job.status = "failed"
                job.error_message = str(e)
                job.completed_at = datetime.now(timezone.utc)
                session.commit()
        except Exception as inner_e:
            logger.error(f"Failed to record failure status for job {job_id}: {inner_e}")
    finally:
        session.close()


class CrawlManager:
    """Manages asynchronous background crawling jobs and lifecycle operations."""

    def enqueue_crawl_job(
        self,
        website_id: uuid.UUID,
        website_url: str,
        db: Session,
        max_depth: Optional[int] = None,
        max_pages: Optional[int] = None,
        max_sitemaps: Optional[int] = None,
        filter_attachments: Optional[bool] = None,
        filter_taxonomies: Optional[bool] = None,
        allow_simultaneous: bool = False,
    ) -> CrawlJob:
        """
        Creates a pending CrawlJob record and dispatches background worker execution.
        Prevents duplicate simultaneous crawling jobs for the same website tenant.
        """
        if not website_url or website_url.strip().lower() == "string":
            raise ValueError(f"Cannot enqueue crawl job with invalid website_url: '{website_url}'")

        if not allow_simultaneous:
            active_job = (
                db.query(CrawlJob)
                .filter(
                    CrawlJob.website_id == website_id,
                    CrawlJob.status.in_(["pending", "crawling", "processing"]),
                )
                .first()
            )
            if active_job:
                logger.info(f"Active crawl job {active_job.id} already exists for website {website_id}.")
                return active_job

        job_id = uuid.uuid4()
        new_job = CrawlJob(
            id=job_id,
            website_id=website_id,
            website_url=website_url,
            status="pending",
            pages_discovered=0,
            pages_crawled=0,
            pages_failed=0,
            total_chunks=0,
            started_at=None,
            completed_at=None,
        )
        db.add(new_job)
        db.commit()
        db.refresh(new_job)

        # Dispatch execution to background worker pool
        _crawl_executor.submit(
            execute_crawl_job,
            job_id,
            max_depth,
            max_pages,
            max_sitemaps,
            filter_attachments,
            filter_taxonomies,
        )
        logger.info(f"Enqueued crawl job {job_id} for website {website_id} ({website_url})")

        return new_job

    def get_latest_job(self, website_id: uuid.UUID, db: Session) -> Optional[CrawlJob]:
        """Fetch the most recent crawl job for a website."""
        return (
            db.query(CrawlJob)
            .filter(CrawlJob.website_id == website_id)
            .order_by(CrawlJob.created_at.desc())
            .first()
        )

    def cleanup_interrupted_jobs(self) -> None:
        """Mark any unfinished jobs from prior backend restarts as failed."""
        session: Session = get_sync_db()
        try:
            interrupted = (
                session.query(CrawlJob)
                .filter(CrawlJob.status.in_(["pending", "crawling", "processing"]))
                .all()
            )
            if interrupted:
                logger.info(f"Found {len(interrupted)} interrupted crawl jobs from prior restart.")
                for job in interrupted:
                    job.status = "failed"
                    job.error_message = "Crawl job was interrupted by backend restart. You can retry this job."
                    job.completed_at = datetime.now(timezone.utc)
                session.commit()
        except Exception as e:
            logger.warning(f"Error during interrupted crawl jobs cleanup: {e}")
        finally:
            session.close()


crawl_manager = CrawlManager()
