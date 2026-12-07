import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, Any
import jwt
from fastapi import HTTPException, Security, status, Header, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.security.api_key import APIKeyHeader
from backend.config import settings

ADMIN_API_KEY_NAME = "X-Admin-Api-Key"
api_key_header = APIKeyHeader(name=ADMIN_API_KEY_NAME, auto_error=False)
customer_bearer = HTTPBearer(auto_error=False)


def verify_admin_key(api_key: Optional[str] = Security(api_key_header)) -> str:
    """Validate administrator API key using constant-time comparison."""
    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing admin API key in 'X-Admin-Api-Key' header.",
        )
    if not hmac.compare_digest(api_key, settings.admin_api_key):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid admin API key.",
        )
    return api_key


def hash_password(password: str, iterations: int = 200_000) -> str:
    """Hash a password with PBKDF2-HMAC-SHA256 and a random 16-byte salt."""
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations)
    return f"pbkdf2_sha256${iterations}${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored PBKDF2-HMAC-SHA256 hash in constant time."""
    try:
        algo, iter_str, salt, expected_hex = stored_hash.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), int(iter_str))
        return hmac.compare_digest(dk.hex(), expected_hex)
    except Exception:
        return False


def create_customer_token(
    customer_id: str,
    email: str,
    token_type: str = "access",
    expires_delta: Optional[timedelta] = None,
) -> str:
    """Generate a signed JWT access or refresh token for a customer account."""
    now = datetime.now(timezone.utc)
    default_delta = timedelta(hours=12) if token_type == "access" else timedelta(days=7)
    expire = now + (expires_delta or default_delta)
    payload: Dict[str, Any] = {
        "sub": str(customer_id),
        "email": email,
        "typ": f"customer_{token_type}",
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def verify_customer_token(token: str, expected_type: str = "access") -> Dict[str, Any]:
    """Decode and validate a customer JWT token."""
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
        )
        if payload.get("typ") != f"customer_{expected_type}":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid customer token type.",
            )
        if not payload.get("sub"):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Malformed customer token.",
            )
        return payload
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired. Please sign in again.",
        )
    except jwt.PyJWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token.",
        )


def get_current_customer_claims(
    credentials: Optional[HTTPAuthorizationCredentials] = Security(customer_bearer),
) -> Dict[str, Any]:
    """FastAPI dependency extracting and validating the authenticated customer's JWT claims."""
    if not credentials or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )
    return verify_customer_token(credentials.credentials, expected_type="access")


def create_session_token(
    website_id: str,
    public_website_id: str,
    session_id: str,
    origin: Optional[str] = None,
    visitor_id: Optional[str] = None,
    expires_delta: Optional[timedelta] = None,
) -> str:
    """
    Generate a signed, short-lived JWT session token for client chatbot widget.
    Encodes website_id, public_website_id, session_id, and optional visitor_id.
    """
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(minutes=settings.session_token_expire_minutes))

    payload: Dict[str, Any] = {
        "sub": str(website_id),
        "pub_id": public_website_id,
        "sid": session_id,
        "vid": visitor_id or "",
        "origin": origin or "",
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
    }
    encoded = jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return encoded


def verify_session_token(token: str) -> Dict[str, Any]:
    """
    Decode and validate a chatbot session token.
    Returns decoded payload containing website_id and session_id.
    """
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
        )
        return payload
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Chat session has expired. Please refresh the chat.",
        )
    except jwt.PyJWTError as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid session token: {str(e)}",
        )
