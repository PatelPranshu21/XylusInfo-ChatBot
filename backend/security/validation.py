import os
import re
from typing import Tuple
from fastapi import HTTPException, status
from backend.config import settings

ALLOWED_EXTENSIONS = {"pdf", "docx", "txt", "csv"}

# Known prompt injection signatures to neutralize
INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions?", re.IGNORECASE),
    re.compile(r"(disregard|forget)\s+(all\s+)?(previous|prior|above)\s+instructions?", re.IGNORECASE),
    re.compile(r"system\s*:\s*", re.IGNORECASE),
    re.compile(r"<\s*\|(im_start|im_end|system|user|assistant)\|\s*>", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+(DAN|unfiltered|jailbroken)", re.IGNORECASE),
]


def sanitize_filename(filename: str) -> str:
    """Sanitize filename to prevent path traversal or special character exploitation."""
    base = os.path.basename(filename)
    # Strip directory traversal and null bytes
    cleaned = re.sub(r"[^\w\s\.-]", "_", base).strip()
    return cleaned or "document"


def validate_file_upload(filename: str, file_size_bytes: int) -> None:
    """Validate file extension and file size limits."""
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file extension '.{ext}'. Allowed types: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
        )

    max_bytes = settings.max_upload_size_mb * 1024 * 1024
    if file_size_bytes > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File size exceeds maximum allowed limit of {settings.max_upload_size_mb} MB.",
        )


def sanitize_user_question(question: str) -> str:
    """
    Sanitize user question to prevent prompt injection and control sequence exploits.
    Limits length and neutralizes malicious instruction overrides.
    """
    if not question:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Question cannot be empty.",
        )

    q = question.strip()
    # Length limit
    if len(q) > 1200:
        q = q[:1200]

    # Clean null bytes and control characters
    q = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", q)

    # Neutralize prompt injection markers safely without blocking valid questions
    for pattern in INJECTION_PATTERNS:
        q = pattern.sub("[filtered directive]", q)

    return q


DEFAULT_ALLOWED_EMAIL_DOMAINS = (
    "gmail.com",
    "yahoo.com",
    "yahoo.in",
    "hotmail.com",
    "hotmail.co.uk",
)

STRICT_EMAIL_REGEX = re.compile(
    r"^[a-zA-Z0-9](?:[a-zA-Z0-9._%+-]{0,62}[a-zA-Z0-9])?@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+$"
)
UNSUPPORTED_EMAIL_PROVIDER_MSG = "Please use a Gmail, Yahoo, or Hotmail email address."


def get_allowed_email_domains():
    """Return normalized set of allowed customer email provider domains from settings."""
    raw = getattr(settings, "allowed_customer_email_domains", "") or ""
    domains = {d.strip().lower() for d in raw.split(",") if d.strip()}
    return domains or set(DEFAULT_ALLOWED_EMAIL_DOMAINS)


def validate_customer_email(email: str, allowed_domains=None) -> str:
    """
    Validate complete email format, normalize whitespace/case, and enforce the
    centralized provider domain allowlist. Raises HTTP 400 on failure.
    """
    if not email or not isinstance(email, str):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enter a valid email address.",
        )

    cleaned = email.strip()
    if not cleaned or ".." in cleaned or not STRICT_EMAIL_REGEX.match(cleaned):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enter a valid email address.",
        )

    local_part, domain = cleaned.rsplit("@", 1)
    domain_lower = domain.lower()
    normalized = f"{local_part.lower()}@{domain_lower}"

    allowed = (
        {d.strip().lower() for d in allowed_domains if d.strip()}
        if allowed_domains is not None
        else get_allowed_email_domains()
    )
    if domain_lower not in allowed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=UNSUPPORTED_EMAIL_PROVIDER_MSG,
        )

    return normalized
