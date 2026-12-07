"""
Groq Provider Quota & Rate-Limit Classification & Recoverable Circuit Breaker.
- Distinguishes temporary rate limits (HTTP 429 RPM/TPM) from actual quota exhaustion.
- Never treats authentication or 5xx errors as quota exhaustion.
- Temporary, recoverable circuit breaker prevents redundant calls during confirmed quota exhaustion.
"""
import logging
import re
import threading
import time
from dataclasses import dataclass
from typing import Dict, Optional

logger = logging.getLogger(__name__)

QUOTA_EXHAUSTED_MESSAGE = (
    "AI quota reached. Our Groq API free-tier allowance is currently exhausted. "
    "AI responses are temporarily unavailable. Please try again after the provider's quota resets."
)
RESET_TIME_UNAVAILABLE_NOTICE = "Reset time is currently unavailable. Please try again later."
TEMP_RATE_LIMIT_MESSAGE = (
    "The AI assistant is temporarily busy due to high demand. Please wait a moment and try again."
)
GENERIC_PROVIDER_ERROR_MESSAGE = (
    "I'm temporarily unable to process your request. Please try again shortly."
)


@dataclass
class GroqErrorClassification:
    category: str  # "quota_exhausted" | "temporary_rate_limit" | "auth_error" | "provider_error"
    user_message: str
    retry_after_seconds: Optional[float] = None
    reset_info: Optional[str] = None


def _extract_headers_and_status(exc: Exception):
    status_code = getattr(exc, "status_code", None)
    resp = getattr(exc, "response", None)
    headers = {}
    if resp is not None:
        if status_code is None:
            status_code = getattr(resp, "status_code", None)
        raw_headers = getattr(resp, "headers", None) or {}
        headers = {str(k).lower(): str(v) for k, v in dict(raw_headers).items()}
    return status_code, headers


def _parse_retry_after(headers: Dict[str, str], msg_lower: str) -> Optional[float]:
    ra = headers.get("retry-after")
    if ra:
        try:
            return max(1.0, float(ra))
        except ValueError:
            pass
    m = re.search(r"try again in\s+(\d+(?:\.\d+)?)\s*(ms|s|sec|seconds|m|min|minutes)", msg_lower)
    if m:
        val = float(m.group(1))
        unit = m.group(2)
        if unit == "ms":
            return max(1.0, val / 1000.0)
        if unit.startswith("m"):
            return val * 60.0
        return max(1.0, val)
    return None


def classify_groq_error(exc: Exception) -> GroqErrorClassification:
    """
    Classify a Groq SDK / HTTP exception accurately:
    - 401/403 -> auth_error (never shown as quota exhaustion)
    - 429 with daily/free-tier quota exhaustion signals -> quota_exhausted
    - 429 without daily/quota exhaustion signals -> temporary_rate_limit
    - anything else -> provider_error
    """
    status_code, headers = _extract_headers_and_status(exc)
    msg = str(exc) or ""
    msg_lower = msg.lower()

    if status_code in (401, 403) or "invalid api key" in msg_lower or "authentication" in msg_lower:
        return GroqErrorClassification(
            category="auth_error",
            user_message=GENERIC_PROVIDER_ERROR_MESSAGE,
        )

    is_429 = status_code == 429 or "rate_limit" in msg_lower or "429" in msg_lower or "too many requests" in msg_lower
    if is_429:
        retry_after = _parse_retry_after(headers, msg_lower)
        reset_tokens = headers.get("x-ratelimit-reset-tokens")
        reset_reqs = headers.get("x-ratelimit-reset-requests")
        reset_info = reset_tokens or reset_reqs

        quota_signals = (
            "tokens per day",
            "requests per day",
            "tpd",
            "rpd",
            "daily limit",
            "quota exceeded",
            "insufficient_quota",
            "free tier",
        )
        if any(sig in msg_lower for sig in quota_signals):
            if reset_info:
                user_msg = f"{QUOTA_EXHAUSTED_MESSAGE} Expected reset: {reset_info}."
            else:
                user_msg = f"{QUOTA_EXHAUSTED_MESSAGE} {RESET_TIME_UNAVAILABLE_NOTICE}"
            return GroqErrorClassification(
                category="quota_exhausted",
                user_message=user_msg,
                retry_after_seconds=retry_after or 300.0,
                reset_info=reset_info,
            )

        return GroqErrorClassification(
            category="temporary_rate_limit",
            user_message=TEMP_RATE_LIMIT_MESSAGE,
            retry_after_seconds=retry_after or 15.0,
            reset_info=reset_info,
        )

    return GroqErrorClassification(
        category="provider_error",
        user_message=GENERIC_PROVIDER_ERROR_MESSAGE,
    )


class GroqQuotaState:
    """Thread-safe temporary circuit breaker for confirmed Groq quota exhaustion or Retry-After."""

    def __init__(self):
        self._lock = threading.Lock()
        self._blocked_until: float = 0.0
        self._active_classification: Optional[GroqErrorClassification] = None

    def record_error(self, classification: GroqErrorClassification) -> None:
        if classification.category not in ("quota_exhausted", "temporary_rate_limit"):
            return
        cooldown = classification.retry_after_seconds or (300.0 if classification.category == "quota_exhausted" else 15.0)
        with self._lock:
            self._blocked_until = time.monotonic() + cooldown
            self._active_classification = classification

    def check_blocked(self) -> Optional[GroqErrorClassification]:
        with self._lock:
            if self._active_classification and time.monotonic() < self._blocked_until:
                return self._active_classification
            self._active_classification = None
            self._blocked_until = 0.0
            return None

    def clear(self) -> None:
        with self._lock:
            self._blocked_until = 0.0
            self._active_classification = None


groq_quota_state = GroqQuotaState()
