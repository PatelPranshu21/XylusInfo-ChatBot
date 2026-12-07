import time
import asyncio
import logging
from collections import defaultdict
from typing import Dict, List, Optional
from fastapi import Request, HTTPException, status
from backend.config import settings

logger = logging.getLogger(__name__)


def get_client_ip(request: Request) -> str:
    """
    Extract the real client IP address, respecting Cloudflare and reverse-proxy headers
    (CF-Connecting-IP, X-Forwarded-For) before falling back to request.client.host.
    """
    # Cloudflare header
    cf_ip = request.headers.get("cf-connecting-ip")
    if cf_ip:
        return cf_ip.strip()

    # Standard reverse proxy header
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        # First IP in comma-separated list is the original client
        return forwarded_for.split(",")[0].strip()

    # Direct client connection
    if request.client and request.client.host:
        return request.client.host

    return "unknown"


class SlidingWindowRateLimiter:
    """
    Thread-safe, in-memory sliding-window rate limiter.
    Does not require external infrastructure like Redis for single-node / container deployments.
    """

    def __init__(self, requests_per_minute: int, window_seconds: int = 60):
        self.requests_per_minute = requests_per_minute
        self.window_seconds = window_seconds
        self.history: Dict[str, List[float]] = defaultdict(list)
        self.lock = asyncio.Lock()

    async def check(self, key: str, max_requests: Optional[int] = None) -> bool:
        """
        Check if the request key has exceeded the allowed limit within the sliding window.
        Returns True if allowed, raises HTTPException(429) if exceeded.
        """
        if not settings.rate_limit_enabled:
            return True

        limit = max_requests if max_requests is not None else self.requests_per_minute
        now = time.time()
        window_start = now - self.window_seconds

        async with self.lock:
            # Clean timestamps older than window_seconds
            timestamps = [t for t in self.history[key] if t > window_start]
            
            if len(timestamps) >= limit:
                # Calculate time until earliest slot opens
                retry_after = int(self.window_seconds - (now - timestamps[0])) + 1
                logger.warning(
                    f"Rate limit exceeded for key='{key}': {len(timestamps)}/{limit} in {self.window_seconds}s. Retry after {retry_after}s."
                )
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Rate limit exceeded. Please try again later.",
                    headers={"Retry-After": str(max(1, retry_after))},
                )

            timestamps.append(now)
            self.history[key] = timestamps

            # Memory safeguard: prune idle keys periodically
            if len(self.history) > 5000:
                expired_keys = [
                    k for k, ts in self.history.items() if not ts or ts[-1] <= window_start
                ]
                for k in expired_keys:
                    del self.history[k]

        return True


# Global rate limiter instances for widget session init and chat messages
session_rate_limiter = SlidingWindowRateLimiter(
    requests_per_minute=settings.rate_limit_session_per_minute,
    window_seconds=60,
)

chat_rate_limiter = SlidingWindowRateLimiter(
    requests_per_minute=settings.rate_limit_chat_per_minute,
    window_seconds=60,
)


async def rate_limit_session(request: Request, public_website_id: str) -> None:
    """
    Rate limit dependency for widget session initialization.
    Keyed by client IP + public_website_id.
    """
    client_ip = get_client_ip(request)
    key = f"session:{client_ip}:{public_website_id}"
    await session_rate_limiter.check(
        key=key,
        max_requests=settings.rate_limit_session_per_minute,
    )


async def rate_limit_chat(request: Request, session_token: Optional[str] = None) -> None:
    """
    Rate limit dependency for chat messages.
    Keyed by session token hash or client IP.
    """
    client_ip = get_client_ip(request)
    # Use session_token or client_ip as identifier
    ident = session_token[-16:] if session_token and len(session_token) >= 16 else client_ip
    key = f"chat:{client_ip}:{ident}"
    await chat_rate_limiter.check(
        key=key,
        max_requests=settings.rate_limit_chat_per_minute,
    )
