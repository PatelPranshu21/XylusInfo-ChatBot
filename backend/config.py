import os
from typing import List, Literal, Optional
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, field_validator


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Groq LLM Configuration
    groq_api_key: str = Field(default="", alias="GROQ_API_KEY")
    groq_model: str = Field(default="openai/gpt-oss-120b", alias="GROQ_MODEL")
    groq_secondary_model: Optional[str] = Field(default="openai/gpt-oss-20b", alias="GROQ_SECONDARY_MODEL")
    groq_timeout_seconds: float = Field(default=25.0, alias="GROQ_TIMEOUT_SECONDS")
    groq_max_completion_tokens: int = Field(default=3072, ge=1, alias="GROQ_MAX_COMPLETION_TOKENS")
    groq_rewrite_max_completion_tokens: int = Field(default=512, ge=1, alias="GROQ_REWRITE_MAX_COMPLETION_TOKENS")
    groq_reasoning_effort: Literal["low", "medium", "high"] = Field(default="low", alias="GROQ_REASONING_EFFORT")

    @field_validator("groq_reasoning_effort", mode="before")
    @classmethod
    def validate_groq_reasoning_effort(cls, value: object) -> str:
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in ("low", "medium", "high"):
                return normalized
        raise ValueError("GROQ_REASONING_EFFORT must be one of: 'low', 'medium', 'high'.")

    # PostgreSQL Configuration
    database_url: str = Field(
        default="postgresql+asyncpg://admin:BusinessDB%402026@localhost:5433/chatbot_db",
        alias="DATABASE_URL",
    )
    database_url_sync: str = Field(
        default="postgresql://admin:BusinessDB%402026@localhost:5433/chatbot_db",
        alias="DATABASE_URL_SYNC",
    )

    # Qdrant Vector Database
    qdrant_url: str = Field(default="http://localhost:6335", alias="QDRANT_URL")
    qdrant_api_key: Optional[str] = Field(default=None, alias="QDRANT_API_KEY")
    qdrant_collection: str = Field(default="chatbot_documents", alias="QDRANT_COLLECTION")

    # Embeddings
    embedding_model: str = Field(
        default="sentence-transformers/all-MiniLM-L6-v2",
        alias="EMBEDDING_MODEL",
    )
    embedding_dim: int = 384

    # Security & Authentication
    admin_api_key: str = Field(
        default="change-this-to-a-very-strong-admin-key-in-production",
        alias="ADMIN_API_KEY",
    )
    jwt_secret_key: str = Field(
        default="change-this-to-a-secure-jwt-signing-key-32-chars-min",
        alias="JWT_SECRET_KEY",
    )
    jwt_algorithm: str = Field(default="HS256", alias="JWT_ALGORITHM")
    session_token_expire_minutes: int = Field(default=1440, alias="SESSION_TOKEN_EXPIRE_MINUTES")

    # Environment, Documentation & CORS
    app_env: str = Field(default="development", alias="APP_ENV")  # "development" | "production"
    enable_docs: bool = Field(default=True, alias="ENABLE_DOCS")
    cors_allowed_origins: str = Field(default="*", alias="CORS_ALLOWED_ORIGINS")
    dev_allowed_widget_origins: str = Field(default="", alias="DEV_ALLOWED_WIDGET_ORIGINS")

    # Rate Limiting
    rate_limit_enabled: bool = Field(default=True, alias="RATE_LIMIT_ENABLED")
    rate_limit_session_per_minute: int = Field(default=20, alias="RATE_LIMIT_SESSION_PER_MINUTE")
    rate_limit_chat_per_minute: int = Field(default=30, alias="RATE_LIMIT_CHAT_PER_MINUTE")

    # Base URLs
    backend_base_url: str = Field(default="http://localhost:8001", alias="BACKEND_BASE_URL")
    widget_base_url: str = Field(default="http://localhost:8001", alias="WIDGET_BASE_URL")

    # Ingestion Limits
    max_upload_size_mb: int = Field(default=15, alias="MAX_UPLOAD_SIZE_MB")
    max_crawl_depth: int = Field(default=2, alias="MAX_CRAWL_DEPTH")
    max_crawl_pages: int = Field(default=30, alias="MAX_CRAWL_PAGES")
    max_crawl_sitemaps: int = Field(default=50, alias="MAX_CRAWL_SITEMAPS")
    crawl_timeout_seconds: int = Field(default=10, alias="CRAWL_TIMEOUT_SECONDS")
    allow_local_crawl: bool = Field(default=False, alias="ALLOW_LOCAL_CRAWL")
    crawl_request_delay: float = Field(default=0.1, alias="CRAWL_REQUEST_DELAY")
    max_crawl_response_bytes: int = Field(default=5 * 1024 * 1024, alias="MAX_CRAWL_RESPONSE_BYTES")
    crawl_filter_attachments: bool = Field(default=True, alias="CRAWL_FILTER_ATTACHMENTS")
    crawl_filter_taxonomies: bool = Field(default=True, alias="CRAWL_FILTER_TAXONOMIES")
    crawl_user_agent: str = Field(
        default="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
        alias="CRAWL_USER_AGENT",
    )
    # Opt-in: click non-destructive buttons in rendered pages to discover client-side routes.
    crawl_explore_clicks: bool = Field(default=False, alias="CRAWL_EXPLORE_CLICKS")
    crawl_max_explore_clicks: int = Field(default=15, alias="CRAWL_MAX_EXPLORE_CLICKS")

    # RAG Retrieval
    similarity_threshold: float = Field(default=0.15, alias="SIMILARITY_THRESHOLD")
    retrieval_top_k: int = Field(default=8, alias="RETRIEVAL_TOP_K")
    enable_hybrid_search: bool = Field(default=True, alias="ENABLE_HYBRID_SEARCH")
    enable_general_fallback: bool = Field(default=True, alias="ENABLE_GENERAL_FALLBACK")
    # Comma-separated website UUIDs (or "*") for which retrieval prefers page_local_v2 points
    qdrant_prefer_v2_websites: str = Field(default="", alias="QDRANT_PREFER_V2_WEBSITES")
    # Centralized allowlist of permitted customer email provider domains
    allowed_customer_email_domains: str = Field(
        default="gmail.com,yahoo.com,yahoo.in,hotmail.com,hotmail.co.uk",
        alias="ALLOWED_CUSTOMER_EMAIL_DOMAINS",
    )

    # SMTP & Support Email Configuration
    smtp_host: str = Field(default="", alias="SMTP_HOST")
    smtp_port: int = Field(default=587, alias="SMTP_PORT")
    smtp_username: str = Field(default="", alias="SMTP_USERNAME")
    smtp_password: str = Field(default="", alias="SMTP_PASSWORD")
    smtp_use_tls: bool = Field(default=True, alias="SMTP_USE_TLS")
    smtp_timeout_seconds: int = Field(default=15, alias="SMTP_TIMEOUT_SECONDS")
    smtp_from_email: str = Field(default="", alias="SMTP_FROM_EMAIL")
    smtp_from_name: str = Field(default="XylusThemes Support", alias="SMTP_FROM_NAME")
    xylus_support_email: str = Field(default="support@xylusinfo.com", alias="XYLUS_SUPPORT_EMAIL")
    email_max_retries: int = Field(default=5, alias="EMAIL_MAX_RETRIES")
    transcript_delay_seconds: int = Field(default=180, alias="TRANSCRIPT_DELAY_SECONDS")


settings = Settings()
