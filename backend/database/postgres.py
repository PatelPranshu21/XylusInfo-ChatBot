import logging
from typing import AsyncGenerator
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session
from backend.config import settings
from backend.database.models import Base

logger = logging.getLogger(__name__)

# Check if asyncpg can be imported without Windows policy blocks
_use_asyncpg = False
try:
    if "asyncpg" in settings.database_url:
        import asyncpg  # noqa
        from sqlalchemy.ext.asyncio import (
            AsyncSession,
            async_sessionmaker,
            create_async_engine,
        )
        _use_asyncpg = True
except Exception as e:
    logger.warning(f"asyncpg not usable on this platform ({e}), falling back to psycopg2/sync sessions.")
    _use_asyncpg = False

# Synchronous engine for migrations, sync scripts, and fallback
# Ensure sync URL uses psycopg2 driver
sync_url = settings.database_url_sync
if "+asyncpg" in sync_url:
    sync_url = sync_url.replace("+asyncpg", "+psycopg2")
elif sync_url.startswith("postgresql://"):
    sync_url = sync_url.replace("postgresql://", "postgresql+psycopg2://", 1)

sync_engine = create_engine(
    sync_url,
    echo=False,
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20,
)

SyncSessionLocal = sessionmaker(
    bind=sync_engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
)

async_engine = None
AsyncSessionLocal = None

def get_db():
    """FastAPI dependency yielding a synchronous session for standard endpoint handlers."""
    db = SyncSessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


async def init_db() -> None:
    """Create all tables asynchronously or synchronously."""
    Base.metadata.create_all(bind=sync_engine)
    logger.info("PostgreSQL database tables initialized successfully.")


def init_db_sync() -> None:
    """Create all tables synchronously and ensure required columns/indexes exist without data loss."""
    Base.metadata.create_all(bind=sync_engine)
    try:
        from sqlalchemy import text
        with sync_engine.connect() as conn:
            conn.execute(text("ALTER TABLE websites ADD COLUMN IF NOT EXISTS website_url VARCHAR(1024);"))
            conn.execute(text("ALTER TABLE websites ADD COLUMN IF NOT EXISTS support_url VARCHAR(1024);"))
            conn.execute(text("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS visitor_id VARCHAR(128);"))
            conn.execute(text("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS title VARCHAR(255);"))
            conn.execute(text("ALTER TABLE messages ADD COLUMN IF NOT EXISTS resources_meta JSON;"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_conv_website_visitor ON conversations (website_id, visitor_id);"))
            conn.commit()
    except Exception as e:
        logger.warning(f"Column check notice: {e}")
    logger.info("Synchronous database tables initialized.")


def get_sync_db() -> Session:
    """Return a synchronous session instance."""
    return SyncSessionLocal()
