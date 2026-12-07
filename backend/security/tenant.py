import logging
from typing import Optional, Set, Tuple
from urllib.parse import urlparse
from fastapi import HTTPException, status
from sqlalchemy.orm import Session
from backend.config import settings
from backend.database.models import Website

logger = logging.getLogger(__name__)


def _is_production_env() -> bool:
    """Return True when running in production environment."""
    return (settings.app_env or "").strip().lower() == "production"


def _parse_dev_allowed_origins(raw_origins: str) -> Set[Tuple[str, str]]:
    """
    Parse comma-separated exact preview origins (scheme + hostname) for non-production use.
    Rejects wildcards and malformed entries; no suffix matching is ever performed.
    """
    allowed: Set[Tuple[str, str]] = set()
    if not raw_origins:
        return allowed

    for item in raw_origins.split(","):
        candidate = item.strip()
        if not candidate or "*" in candidate:
            continue
        parsed = urlparse(candidate)
        scheme = (parsed.scheme or "").lower()
        hostname = (parsed.hostname or "").lower()
        if scheme in ("http", "https") and hostname:
            allowed.add((scheme, hostname))

    return allowed


def validate_origin(registered_domain: str, request_origin: Optional[str]) -> bool:
    """
    Validate that request origin matches the registered website domain.
    Supports wildcards (*), exact domains, and subdomains.
    In non-production environments only, also permits localhost/127.0.0.1 and
    exact scheme+hostname matches from DEV_ALLOWED_WIDGET_ORIGINS.
    """
    if not registered_domain:
        return True

    # If domain is set to wildcard or all allowed
    if registered_domain.strip() in ("*", "any"):
        return True

    is_production = _is_production_env()

    if not request_origin:
        # In production, missing Origin must never bypass domain authorization
        if is_production:
            return False
        # Some local dev scripts or file tests don't send Origin; allow if domain is localhost
        if registered_domain.lower() in ("localhost", "127.0.0.1", "*"):
            return True
        return False

    # Extract scheme and hostname from request_origin (e.g., https://college.edu:8080 -> ("https", "college.edu"))
    parsed_origin = urlparse(request_origin)
    origin_scheme = (parsed_origin.scheme or "").lower()
    origin_host = (parsed_origin.hostname or "").lower()

    if not origin_host:
        return False

    # Clean registered domain
    reg_clean = registered_domain.lower().strip()
    if "://" in reg_clean:
        reg_clean = urlparse(reg_clean).hostname or reg_clean
    if ":" in reg_clean:
        reg_clean = reg_clean.split(":")[0]

    # Exact match
    if origin_host == reg_clean:
        return True

    # Subdomain match: e.g. student.college.edu matches college.edu
    if origin_host.endswith(f".{reg_clean}"):
        return True

    # Non-production allowances only (strictly disabled when APP_ENV=production)
    if not is_production:
        # Allow local development and testing from localhost / 127.0.0.1 origins
        if origin_host in ("localhost", "127.0.0.1"):
            return True

        # Allow exact scheme+hostname matches configured in DEV_ALLOWED_WIDGET_ORIGINS
        if origin_scheme in ("http", "https"):
            dev_allowed = _parse_dev_allowed_origins(settings.dev_allowed_widget_origins)
            if (origin_scheme, origin_host) in dev_allowed:
                return True

    return False


def resolve_website_by_public_id(
    db: Session,
    public_website_id: str,
    request_origin: Optional[str] = None,
    enforce_origin: bool = True,
) -> Website:
    """
    Resolve public website ID (pub_...) to an internal Website database record.
    Enforces active status and registered domain/origin validation.
    """
    website = (
        db.query(Website)
        .filter(Website.public_website_id == public_website_id)
        .first()
    )

    if not website:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Website not found for identifier '{public_website_id}'.",
        )

    if website.status != "active":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This chatbot widget is currently inactive.",
        )

    if enforce_origin and website.domain and website.domain != "*":
        is_production = _is_production_env()
        if is_production:
            if not request_origin or not validate_origin(website.domain, request_origin):
                logger.warning(
                    f"Origin check failed (production): request origin '{request_origin or 'missing'}' does not match registered domain '{website.domain}'"
                )
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Origin '{request_origin or 'missing'}' is not authorized for website domain '{website.domain}'.",
                )
        elif request_origin and not validate_origin(website.domain, request_origin):
            logger.warning(
                f"Origin check failed: request origin '{request_origin}' does not match registered domain '{website.domain}'"
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Origin '{request_origin}' is not authorized for website domain '{website.domain}'.",
            )

    return website
