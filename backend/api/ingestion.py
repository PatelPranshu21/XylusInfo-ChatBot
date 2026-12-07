import logging
import uuid
from typing import List, Optional, Dict, Any
from datetime import datetime
from pydantic import BaseModel, HttpUrl, Field
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, status, BackgroundTasks
from sqlalchemy.orm import Session

from backend.database.postgres import get_db
from backend.database.models import Website, WebsiteSource
from backend.database.qdrant import qdrant_service
from backend.security.authentication import verify_admin_key
from backend.security.validation import validate_file_upload, sanitize_filename
from backend.ingestion.document_loader import DocumentLoader, compute_content_hash
from backend.ingestion.crawler import WebsiteCrawler, is_ssrf_safe_url, is_same_domain
from backend.ingestion.embeddings import embedding_service
from backend.config import settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/ingestion", tags=["Knowledge Ingestion"])


class CrawlRequest(BaseModel):
    url: str = Field(..., example="https://abccollege.edu")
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
                "url": "https://abccollege.edu",
                "max_depth": None,
                "max_pages": None,
            }
        }


class SourceResponse(BaseModel):
    id: uuid.UUID
    website_id: uuid.UUID
    source_type: str
    source_reference: str
    document_name: Optional[str] = None
    total_chunks: int
    status: str
    error_message: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


@router.post(
    "/upload/{website_id}",
    response_model=SourceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload and ingest a document (Admin only)",
)
async def upload_document(
    website_id: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    _admin_auth: str = Depends(verify_admin_key),
):
    """
    Upload and ingest PDF, DOCX, TXT, or CSV document.
    Extracts content, splits into chunks, computes HuggingFace embeddings,
    and stores points in Qdrant associated with the website ID.
    Deduplicates identical files.
    """
    try:
        w_uuid = uuid.UUID(website_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid website UUID.")

    website = db.query(Website).filter(Website.id == w_uuid).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found.")

    raw_filename = file.filename or "uploaded_file"
    safe_name = sanitize_filename(raw_filename)

    file_bytes = await file.read()
    validate_file_upload(safe_name, len(file_bytes))

    content_hash = compute_content_hash(file_bytes)

    # Check for duplicate document
    existing_source = (
        db.query(WebsiteSource)
        .filter(
            WebsiteSource.website_id == w_uuid,
            WebsiteSource.content_hash == content_hash,
            WebsiteSource.status == "completed",
        )
        .first()
    )
    if existing_source:
        logger.info(f"Duplicate document detected ({safe_name}), returning existing source.")
        return existing_source

    source_id = uuid.uuid4()
    source_record = WebsiteSource(
        id=source_id,
        website_id=w_uuid,
        source_type="document",
        source_reference=safe_name,
        document_name=safe_name,
        content_hash=content_hash,
        total_chunks=0,
        status="processing",
    )
    db.add(source_record)
    db.commit()

    try:
        # Extract and chunk document
        chunks_data, _ = DocumentLoader.process_and_chunk_document(
            filename=safe_name,
            file_bytes=file_bytes,
            website_id=str(w_uuid),
            source_id=str(source_id),
        )

        # Generate embeddings
        texts = [c["text"] for c in chunks_data]
        vectors = embedding_service.embed_documents(texts)
        for i, vec in enumerate(vectors):
            chunks_data[i]["vector"] = vec

        # Store in Qdrant
        qdrant_service.upsert_chunks(chunks_data)

        # Update source status
        source_record.status = "completed"
        source_record.total_chunks = len(chunks_data)
        source_record.meta_info = {"file_size": len(file_bytes), "chunks": len(chunks_data)}
        db.commit()
        db.refresh(source_record)

        logger.info(f"Successfully ingested document '{safe_name}' with {len(chunks_data)} chunks.")
        return source_record

    except Exception as e:
        logger.error(f"Document ingestion failed: {e}")
        source_record.status = "failed"
        source_record.error_message = str(e)
        db.commit()
        raise HTTPException(status_code=500, detail=f"Document processing failed: {str(e)}")


@router.post(
    "/crawl/{website_id}",
    response_model=SourceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Crawl website URL (Admin only)",
)
def crawl_website(
    website_id: str,
    payload: CrawlRequest,
    db: Session = Depends(get_db),
    _admin_auth: str = Depends(verify_admin_key),
):
    """
    Crawl website pages, strip boilerplate, generate embeddings,
    and associate chunks with the website ID in Qdrant.
    Includes strict SSRF protection and domain boundary enforcement.
    """
    try:
        w_uuid = uuid.UUID(website_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid website UUID.")

    website = db.query(Website).filter(Website.id == w_uuid).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found.")

    target_url = payload.url.strip()

    # SSRF protection
    # Allow localhost if website domain is explicitly localhost (for local test suites)
    allow_local = website.domain in ("localhost", "127.0.0.1", "*")
    safe, msg = is_ssrf_safe_url(target_url, allow_localhost=allow_local)
    if not safe:
        raise HTTPException(status_code=400, detail=f"SSRF Security Violation: {msg}")

    # Domain restriction check
    if website.domain and website.domain != "*":
        if not is_same_domain(target_url, target_url, allowed_registered_domain=website.domain):
            raise HTTPException(
                status_code=400,
                detail=f"Crawling URL '{target_url}' is not permitted because it does not match registered domain '{website.domain}'.",
            )

    source_id = uuid.uuid4()
    source_record = WebsiteSource(
        id=source_id,
        website_id=w_uuid,
        source_type="crawl",
        source_reference=target_url,
        document_name=target_url,
        total_chunks=0,
        status="processing",
    )
    db.add(source_record)
    db.commit()

    try:
        depth = payload.max_depth if (payload and payload.max_depth and payload.max_depth > 0) else settings.max_crawl_depth
        pages = payload.max_pages if (payload and payload.max_pages and payload.max_pages > 0) else settings.max_crawl_pages
        sitemaps = payload.max_sitemaps if (payload and payload.max_sitemaps and payload.max_sitemaps > 0) else settings.max_crawl_sitemaps
        f_attach = payload.filter_attachments if (payload and payload.filter_attachments is not None) else settings.crawl_filter_attachments
        f_tax = payload.filter_taxonomies if (payload and payload.filter_taxonomies is not None) else settings.crawl_filter_taxonomies

        crawler = WebsiteCrawler(
            max_depth=depth,
            max_pages=pages,
            max_sitemaps=sitemaps,
            filter_attachments=f_attach,
            filter_taxonomies=f_tax,
            allow_localhost=allow_local,
        )

        chunks_data = crawler.crawl(
            start_url=target_url,
            website_id=str(w_uuid),
            source_id=str(source_id),
            registered_domain=website.domain,
        )

        if not chunks_data:
            source_record.status = "completed"
            source_record.total_chunks = 0
            db.commit()
            return source_record

        # Generate embeddings
        texts = [c["text"] for c in chunks_data]
        vectors = embedding_service.embed_documents(texts)
        for i, vec in enumerate(vectors):
            chunks_data[i]["vector"] = vec

        # Store in Qdrant
        qdrant_service.upsert_chunks(chunks_data)

        source_record.status = "completed"
        source_record.total_chunks = len(chunks_data)
        source_record.meta_info = getattr(crawler, "coverage_diagnostics", {})
        db.commit()
        db.refresh(source_record)

        return source_record

    except Exception as e:
        logger.error(f"Website crawling failed: {e}")
        source_record.status = "failed"
        source_record.error_message = str(e)
        db.commit()
        raise HTTPException(status_code=500, detail=f"Website crawl failed: {str(e)}")


@router.get(
    "/sources/{website_id}",
    response_model=List[SourceResponse],
    summary="List all sources for a website (Admin only)",
)
def list_sources(
    website_id: str,
    db: Session = Depends(get_db),
    _admin_auth: str = Depends(verify_admin_key),
):
    """Retrieve all ingested documents and crawled sources for a website."""
    try:
        w_uuid = uuid.UUID(website_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid website UUID.")

    sources = (
        db.query(WebsiteSource)
        .filter(WebsiteSource.website_id == w_uuid)
        .order_by(WebsiteSource.created_at.desc())
        .all()
    )
    return sources


@router.delete(
    "/sources/{website_id}/{source_id}",
    status_code=status.HTTP_200_OK,
    summary="Delete a source and all associated Qdrant vectors (Admin only)",
)
def delete_source(
    website_id: str,
    source_id: str,
    db: Session = Depends(get_db),
    _admin_auth: str = Depends(verify_admin_key),
):
    """
    Remove source record from PostgreSQL and purge all its chunk vectors from Qdrant.
    Guarantees that deleted documents can no longer be retrieved.
    """
    try:
        w_uuid = uuid.UUID(website_id)
        s_uuid = uuid.UUID(source_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid UUID format.")

    source = (
        db.query(WebsiteSource)
        .filter(WebsiteSource.id == s_uuid, WebsiteSource.website_id == w_uuid)
        .first()
    )
    if not source:
        raise HTTPException(status_code=404, detail="Source not found.")

    # Purge vectors from Qdrant
    qdrant_service.delete_source_chunks(str(w_uuid), str(s_uuid))

    # Remove database record
    db.delete(source)
    db.commit()

    logger.info(f"Deleted source {source_id} and purged all associated Qdrant chunks.")
    return {"status": "deleted", "message": f"Source {source_id} and its vector chunks deleted successfully."}
