import asyncio
import logging
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import JSONResponse

from backend.config import settings
from backend.database.postgres import init_db, init_db_sync
from backend.database.qdrant import qdrant_service
from backend.api import (
    websites_router,
    ingestion_router,
    widget_router,
    chat_router,
    customers_router,
    support_router,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("backend.main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application startup and shutdown lifecycle handler."""
    logger.info("Initializing Generalized Multi-Website AI Chatbot backend...")
    try:
        # Initialize PostgreSQL tables
        init_db_sync()
        # Initialize Qdrant collection and payload indexes
        qdrant_service.init_collection()
        # Recover interrupted background crawl jobs
        from backend.ingestion.crawl_manager import crawl_manager
        crawl_manager.cleanup_interrupted_jobs()
        # Start lifecycle-managed weekly website content sync scheduler
        from backend.ingestion.sync_manager import weekly_sync_scheduler
        weekly_sync_scheduler.start()
        # Start persistent transcript finalization & email outbox worker
        from backend.services.transcript_worker import transcript_email_worker
        transcript_email_worker.start()
        logger.info("Database and Qdrant startup checks passed successfully.")
    except Exception as e:
        logger.error(f"Startup initialization warning: {e}")

    # Non-blocking background pre-warm of local embedding model (never blocks event loop)
    async def _prewarm_embeddings():
        from backend.ingestion.embeddings import embedding_service
        try:
            await asyncio.to_thread(embedding_service.warm_up)
        except Exception as exc:
            logger.error(f"Embedding model startup pre-warm failed: {exc}")

    prewarm_task = asyncio.create_task(_prewarm_embeddings())

    yield

    if not prewarm_task.done():
        prewarm_task.cancel()

    try:
        from backend.ingestion.sync_manager import weekly_sync_scheduler
        await weekly_sync_scheduler.stop()
    except Exception:
        pass
    try:
        from backend.services.transcript_worker import transcript_email_worker
        await transcript_email_worker.stop()
    except Exception:
        pass
    logger.info("Shutting down Generalized Multi-Website AI Chatbot backend.")


# Documentation access control (disabled in production unless explicitly overridden)
is_docs_enabled = settings.enable_docs and (settings.app_env.lower() != "production")
docs_url = "/docs" if is_docs_enabled else None
redoc_url = "/redoc" if is_docs_enabled else None
openapi_url = "/openapi.json" if is_docs_enabled else None

app = FastAPI(
    title="Generalized Multi-Website AI Chatbot Backend",
    description="Centralized, multi-tenant RAG chatbot backend serving multiple independent websites via an embeddable widget snippet.",
    version="1.0.0",
    docs_url=docs_url,
    redoc_url=redoc_url,
    openapi_url=openapi_url,
    lifespan=lifespan,
)

# Parse CORS allowed origins from settings (never combine wildcard '*' with allow_credentials=True)
cors_raw = settings.cors_allowed_origins.strip()
if cors_raw == "*":
    allowed_origins = ["*"]
    cors_allow_credentials = False
else:
    allowed_origins = [origin.strip() for origin in cors_raw.split(",") if origin.strip()]
    cors_allow_credentials = True

# Enable Cross-Origin Resource Sharing (CORS) for embeddable widgets and dashboard
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=cors_allow_credentials,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_id_and_timing_middleware(request, call_next):
    """Attach X-Request-Id and log response timing without exposing secrets."""
    import time as _time
    import uuid as _uuid

    req_id = request.headers.get("X-Request-Id") or str(_uuid.uuid4())
    start = _time.perf_counter()
    response = await call_next(request)
    elapsed_ms = round((_time.perf_counter() - start) * 1000.0, 2)
    response.headers["X-Request-Id"] = req_id
    response.headers["X-Response-Time-Ms"] = str(elapsed_ms)
    if request.url.path.startswith("/widget/"):
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
        response.headers["Pragma"] = "no-cache"
    return response

# Include API routers
app.include_router(websites_router)
app.include_router(ingestion_router)
app.include_router(widget_router)
app.include_router(chat_router)
app.include_router(customers_router)
app.include_router(support_router)


# Health check endpoint
@app.get("/health", tags=["Health & Status"], summary="Health check endpoint")
def health_check():
    """Verify backend status and real connectivity to PostgreSQL (SELECT 1) and Qdrant."""
    from sqlalchemy import text
    from backend.database.postgres import sync_engine
    from backend.ingestion.embeddings import embedding_service

    health_status = {
        "status": "healthy",
        "service": "generalized-ai-chatbot-backend",
        "databases": {
            "postgres": "connected",
            "qdrant": "connected",
        },
        "embedding_model": embedding_service.get_readiness(),
    }
    degraded = False
    try:
        with sync_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception:
        degraded = True
        health_status["databases"]["postgres"] = "unavailable"

    try:
        qdrant_service.client.get_collections()
    except Exception:
        degraded = True
        health_status["databases"]["qdrant"] = "unavailable"

    if degraded:
        health_status["status"] = "unhealthy"
        return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content=health_status)

    return health_status


# Mount static files for the embeddable JavaScript widget
widget_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "widget"))
if os.path.isdir(widget_dir):
    app.mount("/widget", StaticFiles(directory=widget_dir), name="widget")
    logger.info(f"Mounted widget static directory from {widget_dir} at /widget")


@app.get("/", tags=["Root"])
def root():
    return {
        "message": "Generalized Multi-Website AI Chatbot Backend is running.",
        "docs": "/docs",
        "health": "/health",
        "widget_script": "/widget/widget.js",
    }
