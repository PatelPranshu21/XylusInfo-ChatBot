"""Verified resource extraction, YouTube link filtering, and tenant support URL resolution."""

import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse
from sqlalchemy.orm import Session
from backend.database.models import Website, WebsiteSource

EMAIL_REGEX = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")
YOUTUBE_URL_REGEX = re.compile(
    r"https?://(?:www\.)?(?:youtube\.com/watch\?v=[A-Za-z0-9_-]{6,}|youtu\.be/[A-Za-z0-9_-]{6,})",
    re.IGNORECASE,
)

SUPPORT_FALLBACK_PHRASES = (
    "not available in the",
    "couldn't find a reliable answer",
    "could not find a reliable answer",
    "not documented",
    "does not cover",
    "does not specify",
    "not specified in",
    "contact our support",
    "contact support",
    "reach out to support",
    "temporarily unable to generate",
)


def is_valid_email(email: Optional[str]) -> bool:
    """Validate basic email formatting without external dependencies."""
    if not email or not isinstance(email, str):
        return False
    cleaned = email.strip()
    if len(cleaned) > 320:
        return False
    return bool(EMAIL_REGEX.match(cleaned))


def is_safe_http_url(url: Optional[str]) -> bool:
    """Return True if url is a valid http/https URL with a hostname."""
    if not url or not isinstance(url, str):
        return False
    parsed = urlparse(url.strip())
    return parsed.scheme.lower() in ("http", "https") and bool(parsed.hostname)


def _is_youtube_url(url: str) -> bool:
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    if host in ("youtu.be", "www.youtu.be"):
        return len(parsed.path.strip("/")) >= 6
    if host in ("youtube.com", "www.youtube.com", "m.youtube.com"):
        return parsed.path.startswith("/watch") and "v=" in (parsed.query or "")
    return False


def _domain_matches(url: str, registered_domain: Optional[str]) -> bool:
    if not registered_domain or registered_domain.strip() in ("*", "any"):
        return True
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    reg = registered_domain.strip().lower()
    if "://" in reg:
        reg = urlparse(reg).hostname or reg
    reg = reg.split(":")[0]
    return host == reg or host.endswith(f".{reg}")


def resolve_website_support_url(db: Session, website: Website) -> Optional[str]:
    """
    Resolve a verified, tenant-specific support URL for the given website.
    Priority:
      1. Explicit website.support_url
      2. Explicit website.escalation_contact if it is an http(s) URL
      3. Crawled WebsiteSource belonging to this website whose path looks like support/contact/help
    Never invents or hardcodes a global URL.
    """
    if is_safe_http_url(getattr(website, "support_url", None)):
        return website.support_url.strip()

    if is_safe_http_url(getattr(website, "escalation_contact", None)):
        return website.escalation_contact.strip()

    try:
        sources = (
            db.query(WebsiteSource)
            .filter(
                WebsiteSource.website_id == website.id,
                WebsiteSource.source_type == "crawl",
            )
            .all()
        )
        candidates: List[Tuple[int, str]] = []
        for src in sources:
            ref = (src.source_reference or "").strip()
            if not is_safe_http_url(ref) or not _domain_matches(ref, website.domain):
                continue
            path = (urlparse(ref).path or "").lower()
            if "/support" in path:
                candidates.append((1, ref))
            elif "/help" in path:
                candidates.append((2, ref))
            elif "/contact" in path:
                candidates.append((3, ref))
        if candidates:
            candidates.sort(key=lambda item: (item[0], len(item[1])))
            return candidates[0][1]
    except Exception:
        pass

    return None


def _friendly_title_from_url(url: str, fallback: Optional[str] = None) -> str:
    if fallback and fallback.strip() and not fallback.strip().startswith("http"):
        return fallback.strip()[:80]
    parsed = urlparse(url)
    segment = parsed.path.strip("/").split("/")[-1] if parsed.path.strip("/") else ""
    if segment:
        cleaned = re.sub(r"[-_]+", " ", segment).strip()
        if cleaned:
            return cleaned.title()[:80]
    return "Official Documentation"


YOUTUBE_ID_EXTRACTORS = (
    re.compile(r"https?://(?:www\.|m\.)?youtube\.com/watch\?(?:[^\s\"'<>#]*&)?v=([A-Za-z0-9_-]{11})", re.IGNORECASE),
    re.compile(r"https?://(?:www\.)?youtu\.be/([A-Za-z0-9_-]{11})", re.IGNORECASE),
    re.compile(r"https?://(?:www\.)?youtube(?:-nocookie)?\.com/embed/([A-Za-z0-9_-]{11})", re.IGNORECASE),
)

_QUERY_STOPWORDS = {
    "a", "an", "the", "and", "or", "in", "on", "to", "for", "of", "with", "using",
    "how", "do", "i", "can", "my", "me", "give", "also", "please", "is", "are",
    "it", "this", "that", "what", "where", "when", "why", "from", "by", "at",
    "youtube", "video", "tutorial", "link", "links", "docs", "documentation", "guide",
}


def _extract_query_terms(user_question: str) -> List[str]:
    words = re.findall(r"[a-z0-9]+", (user_question or "").lower())
    return [w for w in words if len(w) >= 2 and w not in _QUERY_STOPWORDS]


def _compute_resource_relevance(
    title: str,
    url: str,
    query_terms: List[str],
    user_question: str,
) -> float:
    """
    Score how closely a documentation page matches the user's queried plugin/feature.
    Boosts exact plugin/docs URLs and penalizes unrelated themes/plugins.
    """
    if not query_terms:
        return 1.0
    haystack = f"{title} {url}".lower()
    haystack_clean = re.sub(r"[-_/]+", " ", haystack)
    matched = sum(1 for t in query_terms if t in haystack_clean)
    ratio = matched / max(1, len(query_terms))

    # Boost official documentation paths over generic blog/theme pages
    path = (urlparse(url).path or "").lower()
    if "/docs" in path or "/documentation" in path:
        ratio += 0.25
    if "/theme" in path or "theme" in (title or "").lower():
        if "theme" not in (user_question or "").lower():
            ratio -= 0.4

    return ratio


def extract_verified_resources(
    sources: List[Dict[str, Any]],
    website_domain: Optional[str] = None,
    user_question: str = "",
    answer_text: str = "",
    max_docs: int = 3,
    max_videos: int = 2,
) -> Tuple[List[Dict[str, str]], List[Dict[str, str]]]:
    """
    Extract verified, deduplicated, plugin/topic-relevant documentation links and
    YouTube tutorial links strictly from retrieved source metadata and answer text.
    Never invents URLs or video IDs.
    """
    docs: List[Dict[str, str]] = []
    videos: List[Dict[str, str]] = []
    seen_doc_urls = set()
    seen_video_ids = set()
    query_terms = _extract_query_terms(user_question)

    def _add_video(url: str, title: Optional[str], is_official: bool = False) -> None:
        if len(videos) >= max_videos:
            return
        for pat in YOUTUBE_ID_EXTRACTORS:
            m = pat.search(url or "")
            if m:
                vid_id = m.group(1)
                if vid_id in seen_video_ids:
                    return
                seen_video_ids.add(vid_id)
                videos.append({
                    "title": _friendly_title_from_url(url, title or "Watch Tutorial"),
                    "url": f"https://www.youtube.com/watch?v={vid_id}",
                    "source": "Official Tutorial" if is_official else "Related Video",
                })
                return

    # 1. Extract verified YouTube videos from source URLs and chunk youtube_videos metadata
    scored_sources = []
    for src in (sources or []):
        url = (src.get("source_url") or "").strip()
        title = src.get("document_name") or ""
        rel = _compute_resource_relevance(title, url, query_terms, user_question)
        scored_sources.append((rel, float(src.get("score") or 0.0), src))

    scored_sources.sort(
        key=lambda item: (
            0 if _domain_matches(item[2].get("source_url") or "", website_domain) else 1,
            -item[0],
            -item[1],
        )
    )

    for rel, _score, src in scored_sources:
        url = (src.get("source_url") or "").strip()
        is_official = bool(src.get("is_official_channel"))

        # Check embedded youtube_videos metadata on the chunk/source
        for v in (src.get("youtube_videos") or []):
            if isinstance(v, dict) and v.get("url"):
                _add_video(v["url"], v.get("title") or src.get("document_name"), is_official=is_official)

        if not is_safe_http_url(url):
            continue

        if _is_youtube_url(url):
            _add_video(url, src.get("document_name"), is_official=is_official)
            continue

        if not _domain_matches(url, website_domain):
            continue

        # When a specific plugin/topic query is present, skip clearly unrelated resources (e.g., unrelated themes)
        if query_terms and rel < 0.2:
            continue

        if url not in seen_doc_urls and len(docs) < max_docs:
            seen_doc_urls.add(url)
            docs.append({
                "title": _friendly_title_from_url(url, src.get("document_name")),
                "url": url,
            })

    # 2. Also surface any verified YouTube URL already present in the grounded answer text
    if answer_text and len(videos) < max_videos:
        for pat in YOUTUBE_ID_EXTRACTORS:
            for m in pat.finditer(answer_text):
                _add_video(m.group(0), "Watch Tutorial", is_official=False)

    return docs, videos


def should_show_support_cta(answer: str, sources: List[Dict[str, Any]]) -> bool:
    """Return True when the answer indicates missing/incomplete knowledge base coverage."""
    if not answer:
        return True
    low = answer.lower()
    if any(phrase in low for phrase in SUPPORT_FALLBACK_PHRASES):
        return True
    if not sources:
        return True
    return False
