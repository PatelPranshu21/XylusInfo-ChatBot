import gzip
import hashlib
import heapq
import html
import ipaddress
import logging
import re
import socket
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import List, Dict, Any, Set, Tuple, Optional, Callable
from urllib.parse import urlparse, urljoin, urldefrag
from urllib.robotparser import RobotFileParser
import httpx
from bs4 import BeautifulSoup

from backend.config import settings
from backend.ingestion.text_splitter import clean_text, RecursiveCharacterSplitter

logger = logging.getLogger(__name__)

# Private and cloud metadata IP subnets to block for SSRF prevention
BLOCKED_IP_NETWORKS = [
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),  # Link-local and AWS/GCP/Azure metadata
    ipaddress.ip_network("172.16.0.0/12"),   # Docker default bridge and private range
    ipaddress.ip_network("192.0.0.0/24"),
    ipaddress.ip_network("192.0.2.0/24"),
    ipaddress.ip_network("192.88.99.0/24"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("198.51.100.0/24"),
    ipaddress.ip_network("203.0.113.0/24"),
    ipaddress.ip_network("224.0.0.0/4"),     # Multicast
    ipaddress.ip_network("240.0.0.0/4"),     # Reserved
    ipaddress.ip_network("255.255.255.255/32"),
    # IPv6
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("::1/128"),          # Loopback
    ipaddress.ip_network("fc00::/7"),         # Unique local
    ipaddress.ip_network("fe80::/10"),        # Link-local
    ipaddress.ip_network("ff00::/8"),         # Multicast
]

# Specific internal service hostnames to strictly deny in production
BLOCKED_SERVICE_HOSTS = {
    "qdrant",
    "postgres",
    "backend",
    "chatbot-qdrant",
    "chatbot-postgres",
    "chatbot-backend",
    "database",
    "db",
    "redis",
    "elasticsearch",
}

# Exclusion patterns for paths that should never be crawled (auth, account, cart, checkout)
# Uses path boundary matching to avoid false positives (e.g., /authors, /authentication-guide)
EXCLUDE_PATH_PATTERN = re.compile(
    r"(?:^|/)(login|logout|signin|signout|signup|register|admin|wp-admin|cart|checkout|my-account|auth|password|reset-password)(?:/|$|\?|#)",
    re.IGNORECASE,
)

# Exclusion patterns for query parameters triggering destructive or state-changing actions
EXCLUDE_QUERY_PATTERN = re.compile(
    r"(?:^|[&?])(?:action|do|op|mode)=(?:logout|signout|delete|destroy)(?:&|$)",
    re.IGNORECASE,
)

# File extension exclusions that are binary or not useful for web text crawling
EXCLUDE_EXTENSION_PATTERN = re.compile(
    r"\.(png|jpg|jpeg|gif|svg|webp|ico|pdf|zip|tar|gz|bz2|exe|dmg|mp3|mp4|avi|mov|css|woff|woff2|ttf|eot)(\?.*)?$",
    re.IGNORECASE,
)

# Standard realistic browser headers to prevent Mod_Security / Cloudflare / WAF 406 Not Acceptable errors
DEFAULT_BROWSER_HEADERS = {
    "User-Agent": (
        settings.crawl_user_agent
        if hasattr(settings, "crawl_user_agent") and settings.crawl_user_agent
        else "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
    "Sec-Ch-Ua": '"Chromium";v="122", "Not(A:Brand";v="24", "Google Chrome";v="122"',
    "Sec-Ch-Ua-Mobile": "?0",
    "Sec-Ch-Ua-Platform": '"Windows"',
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Upgrade-Insecure-Requests": "1",
}

SITEMAP_HEADERS = {
    "User-Agent": (
        settings.crawl_user_agent
        if hasattr(settings, "crawl_user_agent") and settings.crawl_user_agent
        else "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "text/xml,application/xml,application/xhtml+xml,text/html;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
}

# Regex patterns for URL prioritization and classification
CORE_PATTERNS = [
    re.compile(r"^https?://[^/]+/?$", re.IGNORECASE),  # Homepage / root
    re.compile(r"/(?:themes?|plugins?|downloads?|products?|services?|shop|items?)(?:/|$|\?|#)", re.IGNORECASE),
    re.compile(r"/(?:docs?|documentation|guides?|faq|help|support|api|manual)(?:/|$|\?|#)", re.IGNORECASE),
    re.compile(r"/(?:about(?:-[a-z0-9_-]+)?|pricing|features|plans|contact)(?:/|$|\?|#)", re.IGNORECASE),
]

TAXONOMY_PATTERNS = [
    re.compile(r"/(?:category|tag|post_tag|theme_category|plugin_category|download_category|plugin_tag|taxonomy|author|topics?|archives?)(?:/|$|\?|#)", re.IGNORECASE),
]

ATTACHMENT_PATTERNS = [
    re.compile(r"/(?:attachment|media)(?:/|$|\?|#)", re.IGNORECASE),
    re.compile(r"attachment-sitemap", re.IGNORECASE),
]

PAGINATION_PATTERNS = [
    re.compile(r"/(?:page/\d+|paged?=\d+)", re.IGNORECASE),
]

# JavaScript evaluation script to extract clean primary text while suppressing
# repeated structural navigation, footers, and sidebars (Phase 1)
EXTRACT_MAIN_CONTENT_JS = """() => {
    const boilerplateSelectors = [
        'nav',
        '[role="navigation"]',
        'aside',
        '[role="complementary"]',
        'footer',
        '[role="contentinfo"]',
        '.sidebar',
        '#sidebar',
        '.nav-menu',
        '.navbar',
        '.site-header nav',
        'header nav'
    ];

    // 1. Check for primary semantic main containers first
    const mainSelectors = ['main', '[role="main"]', 'article', '#main-content', '#content', '.main-content'];
    for (const sel of mainSelectors) {
        const el = document.querySelector(sel);
        if (el) {
            const clone = el.cloneNode(true);
            clone.querySelectorAll(boilerplateSelectors.concat(['script', 'style', 'noscript', 'svg', 'iframe']).join(', ')).forEach(e => e.remove());
            const txt = (clone.innerText || clone.textContent || '').trim();
            if (txt.split(/\\s+/).length >= 25) {
                const nestedBoilerplate = Array.from(el.querySelectorAll(boilerplateSelectors.join(', ')));
                const originalDisplays = nestedBoilerplate.map(e => e.style.display);
                try {
                    nestedBoilerplate.forEach(e => { e.style.display = 'none'; });
                    const liveText = (el.innerText || '').trim();
                    if (liveText.split(/\\s+/).length >= 20) {
                        return liveText;
                    }
                } finally {
                    nestedBoilerplate.forEach((e, i) => { e.style.display = originalDisplays[i]; });
                }
            }
        }
    }

    // 2. For websites without a semantic <main>, extract from <body> while hiding structural navigation/sidebars/footers
    const elementsToHide = Array.from(document.querySelectorAll(boilerplateSelectors.join(', ')));
    const originalDisplays = elementsToHide.map(e => e.style.display);
    let extractedText = '';
    try {
        elementsToHide.forEach(e => { e.style.display = 'none'; });
        extractedText = document.body ? (document.body.innerText || '').trim() : '';
    } finally {
        elementsToHide.forEach((e, i) => { e.style.display = originalDisplays[i]; });
    }

    // 3. Safe fallback: If hiding boilerplate leaves < 15 words, fall back to full body text
    if (!extractedText || extractedText.split(/\\s+/).length < 15) {
        extractedText = document.body ? (document.body.innerText || '').trim() : '';
    }

    return extractedText;
}"""


def is_ssrf_safe_url(url: str, allow_localhost: bool = False) -> Tuple[bool, str]:
    """
    Validate that the URL uses http/https and does not resolve to private,
    loopback, link-local, cloud metadata, or internal Docker service IP addresses.
    When allow_localhost=True, explicit local testing against localhost, 127.0.0.1,
    or host.docker.internal is permitted.
    """
    try:
        parsed = urlparse(url)
    except Exception:
        return False, "Malformed URL format."

    if parsed.scheme.lower() not in ("http", "https"):
        return False, f"Unsupported URL scheme '{parsed.scheme}'. Only http and https are permitted."

    hostname = (parsed.hostname or "").lower()
    if not hostname:
        return False, "URL lacks a valid hostname."

    # Block internal infrastructure service names unconditionally
    if hostname in BLOCKED_SERVICE_HOSTS:
        return False, f"Access to internal infrastructure service '{hostname}' is strictly forbidden."

    # Check for localhost / loopback identifiers
    is_local_ident = hostname in ("localhost", "127.0.0.1", "::1", "0.0.0.0", "host.docker.internal")
    if is_local_ident:
        if allow_localhost:
            return True, "URL is safe (local development mode)."
        return False, f"Access to local development address ({hostname}) is forbidden in production."

    try:
        # Resolve all DNS A/AAAA records for the hostname
        addr_info = socket.getaddrinfo(hostname, None)
        resolved_ips = set()
        for item in addr_info:
            ip_str = item[4][0]
            resolved_ips.add(ip_str)

        if not resolved_ips:
            return False, f"Could not resolve hostname '{hostname}'."

        for ip_str in resolved_ips:
            ip_obj = ipaddress.ip_address(ip_str)

            # If local development is explicitly allowed, check for loopback or host gateway
            if allow_localhost:
                if ip_obj.is_loopback or is_local_ident or ip_str in ("127.0.0.1", "::1", "192.168.65.254"):
                    continue

            for blocked_net in BLOCKED_IP_NETWORKS:
                if ip_obj in blocked_net:
                    if allow_localhost and (ip_obj.is_loopback or is_local_ident or ip_str in ("127.0.0.1", "::1")):
                        continue
                    return False, f"URL resolves to a restricted/private network address ({ip_str}). Access denied (SSRF protection)."

            if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_reserved:
                if not allow_localhost:
                    return False, f"URL resolves to non-public IP address ({ip_str}). Access denied."

    except socket.gaierror as e:
        return False, f"DNS resolution failed for hostname '{hostname}': {e}"
    except Exception as e:
        return False, f"SSRF security check failed: {e}"

    return True, "URL is safe."


def normalize_url(url: str) -> str:
    """
    Normalize URL by lowercase scheme/host, path trailing slashes.
    Preserves client-side routing hash fragments (e.g., #/path, #!/path) while stripping section anchors (e.g., #pricing).
    """
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    netloc = parsed.netloc.lower()
    frag = parsed.fragment

    has_route_fragment = bool(frag and (frag.startswith("/") or frag.startswith("!/")))

    path = parsed.path
    if not path:
        path = "/"
    elif path != "/":
        if not has_route_fragment:
            path = path.rstrip("/")

    query_part = f"?{parsed.query}" if parsed.query else ""
    fragment_part = ""
    if has_route_fragment:
        frag_clean = frag.rstrip("/")
        fragment_part = f"#{frag_clean}"

    return f"{scheme}://{netloc}{path}{query_part}{fragment_part}"


def is_same_domain(base_url: str, target_url: str, allowed_registered_domain: Optional[str] = None) -> bool:
    """Check if target_url belongs to the same domain as base_url or matches registered domain."""
    base_host = (urlparse(base_url).hostname or "").lower()
    target_host = (urlparse(target_url).hostname or "").lower()

    if not target_host:
        return False

    # Exact host match
    if base_host == target_host:
        return True

    # Check allowed local dev aliases: localhost, 127.0.0.1, host.docker.internal
    local_hosts = {"localhost", "127.0.0.1", "host.docker.internal"}
    if base_host in local_hosts and target_host in local_hosts:
        return True

    # If an allowed registered domain is specified (e.g., example.com)
    if allowed_registered_domain:
        allowed = allowed_registered_domain.lower().strip()
        if "://" in allowed:
            allowed = urlparse(allowed).hostname or allowed
        if ":" in allowed:
            allowed = allowed.split(":")[0]

        if allowed in local_hosts and target_host in local_hosts:
            return True

        if target_host == allowed or target_host.endswith(f".{allowed}"):
            return True

    return False


def is_url_excluded(url: str) -> bool:
    """Check if URL matches excluded paths (login, cart, admin), query actions, or binary file extensions."""
    parsed = urlparse(url)
    path = parsed.path
    query = parsed.query
    fragment = parsed.fragment

    # Check excluded paths in path
    if EXCLUDE_PATH_PATTERN.search(path):
        return True

    # Check excluded paths in client-side route fragment (e.g., #/login, #!/admin)
    if fragment and (fragment.startswith("/") or fragment.startswith("!/")):
        frag_path = fragment.lstrip("!")
        if EXCLUDE_PATH_PATTERN.search(frag_path):
            return True

    # Check excluded query actions (e.g., ?action=logout)
    if query and EXCLUDE_QUERY_PATTERN.search(query):
        return True

    # Check excluded extensions
    if EXCLUDE_EXTENSION_PATTERN.search(path):
        return True

    return False


LOW_PRIORITY_PATTERNS = TAXONOMY_PATTERNS + ATTACHMENT_PATTERNS + PAGINATION_PATTERNS


def classify_url_priority(url: str, start_url: str) -> int:
    """
    Assign crawl priority (1=Highest/Core, 2=Standard, 3=Supplementary).
    Priority 1: Homepage, products, themes, plugins, downloads, docs, pricing.
    Priority 2: Standard pages, posts, articles.
    Priority 3: Taxonomy archives, pagination, attachments.
    """
    try:
        norm_u = normalize_url(url)
        norm_start = normalize_url(start_url)
        if norm_u == norm_start:
            return 1

        parsed = urlparse(url)
        path = parsed.path.rstrip("/") + "/"
        if path == "/":
            return 1

        for pat in LOW_PRIORITY_PATTERNS:
            if pat.search(url):
                return 3

        for pat in CORE_PATTERNS:
            if pat.search(url):
                return 1
    except Exception:
        pass
    return 2


def is_attachment_url(url: str) -> bool:
    """Check if URL represents an attachment, image page, or media view."""
    try:
        parsed = urlparse(url)
        path = parsed.path.lower()
        for pat in ATTACHMENT_PATTERNS:
            if pat.search(path):
                return True
    except Exception:
        pass
    return False


def is_taxonomy_url(url: str) -> bool:
    """Check if URL represents a tag, category, author, or archive taxonomy."""
    try:
        parsed = urlparse(url)
        path = parsed.path.lower()
        for pat in TAXONOMY_PATTERNS:
            if pat.search(path):
                return True
    except Exception:
        pass
    return False


def is_attachment_sitemap(sitemap_url: str) -> bool:
    """Check if a sitemap file is dedicated to attachments or media."""
    try:
        path = urlparse(sitemap_url).path.lower()
        return "attachment" in path
    except Exception:
        return False


def is_taxonomy_sitemap(sitemap_url: str) -> bool:
    """Check if a sitemap file is dedicated to categories, tags, or taxonomy archives."""
    try:
        path = urlparse(sitemap_url).path.lower()
        return any(term in path for term in ("category", "tag", "author", "taxonomy", "archive"))
    except Exception:
        return False


_YT_ID_PATTERNS = (
    re.compile(r"(?:https?:)?//(?:www\.|m\.)?youtube\.com/watch\?(?:[^#\"'\s]*&)?v=([A-Za-z0-9_-]{11})", re.IGNORECASE),
    re.compile(r"(?:https?:)?//(?:www\.)?youtu\.be/([A-Za-z0-9_-]{11})", re.IGNORECASE),
    re.compile(r"(?:https?:)?//(?:www\.)?youtube(?:-nocookie)?\.com/embed/([A-Za-z0-9_-]{11})", re.IGNORECASE),
    re.compile(r"(?:https?:)?//(?:www\.)?youtube\.com/shorts/([A-Za-z0-9_-]{11})", re.IGNORECASE),
)


def _extract_youtube_id(raw_url: str) -> Optional[str]:
    if not raw_url:
        return None
    for pat in _YT_ID_PATTERNS:
        m = pat.search(raw_url)
        if m:
            return m.group(1)
    return None


def extract_youtube_videos_from_html(
    html: str,
    page_title: str = "",
    source_url: str = "",
) -> List[Dict[str, str]]:
    """
    Extract verified YouTube tutorial links from raw HTML before iframe removal.
    Supports normal hyperlinks, youtube.com/embed, youtube-nocookie.com/embed,
    youtu.be links, and WordPress video embed blocks (wp-block-embed / data-src).
    Never invents video IDs or titles.
    """
    if not html:
        return []
    try:
        soup = BeautifulSoup(html, "html.parser")
    except Exception:
        return []

    found: List[Dict[str, str]] = []
    seen_ids: Set[str] = set()
    fallback_title = re.sub(r"\s+", " ", page_title or "").strip()[:120] or "Video Tutorial"

    def _add(vid_id: Optional[str], title_candidate: Optional[str]) -> None:
        if not vid_id or vid_id in seen_ids:
            return
        seen_ids.add(vid_id)
        clean_title = re.sub(r"\s+", " ", (title_candidate or "")).strip()[:120]
        if not clean_title or clean_title.lower().startswith("http"):
            clean_title = fallback_title
        found.append({
            "video_id": vid_id,
            "url": f"https://www.youtube.com/watch?v={vid_id}",
            "title": clean_title,
            "source_url": source_url,
            "topic": fallback_title,
        })

    # 1. Embedded iframes (youtube.com/embed, youtube-nocookie.com/embed, lazy data-src)
    for iframe in soup.find_all("iframe"):
        for attr in ("src", "data-src", "data-lazy-src"):
            val = iframe.get(attr)
            if val:
                _add(_extract_youtube_id(str(val)), iframe.get("title") or fallback_title)

    # 2. Hyperlinks (<a href="...">)
    for a in soup.find_all("a", href=True):
        href = str(a.get("href") or "")
        vid_id = _extract_youtube_id(href)
        if vid_id:
            link_text = a.get_text(" ", strip=True) or a.get("title") or fallback_title
            _add(vid_id, link_text)

    # 3. WordPress video embed blocks (wp-block-embed, data-video-id, oEmbed URLs in figure/div)
    for block in soup.select(".wp-block-embed, .wp-block-embed-youtube, [data-video-id]"):
        raw_vid = block.get("data-video-id")
        if raw_vid and re.fullmatch(r"[A-Za-z0-9_-]{11}", str(raw_vid).strip()):
            caption = block.find("figcaption")
            _add(str(raw_vid).strip(), caption.get_text(" ", strip=True) if caption else fallback_title)
        block_text = block.get_text(" ", strip=True)
        for pat in _YT_ID_PATTERNS:
            for m in pat.finditer(block_text):
                _add(m.group(1), fallback_title)

    return found


DECORATIVE_IMG_KEYWORDS = ("logo", "icon", "avatar", "sprite", "emoji", "badge", "spinner", "gravatar", "pixel")


def extract_doc_images_from_html(
    html_content: str,
    page_url: str = "",
    allowed_domain: Optional[str] = None,
    max_images: int = 4,
) -> List[Dict[str, str]]:
    """
    Extract relevant documentation screenshot images from HTML content.
    - Restricts image URLs strictly to trusted website/documentation domains.
    - Excludes decorative icons, logos, avatars, data: URIs, and duplicates.
    """
    if not html_content:
        return []
    found: List[Dict[str, str]] = []
    seen_urls: Set[str] = set()
    try:
        soup = BeautifulSoup(html_content, "html.parser")
        container = soup.find("article") or soup.find("main") or soup.body or soup
        for img in container.find_all("img"):
            if len(found) >= max_images:
                break
            src = (img.get("src") or img.get("data-src") or img.get("data-lazy-src") or "").strip()
            if not src or src.startswith("data:") or src.lower().endswith(".svg"):
                continue
            abs_url = urljoin(page_url, src) if page_url else src
            parsed = urlparse(abs_url)
            if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
                continue
            if allowed_domain and not is_same_domain(page_url, abs_url, allowed_registered_domain=allowed_domain):
                continue
            lower_url = abs_url.lower()
            alt = re.sub(r"\s+", " ", (img.get("alt") or "").strip())[:160]
            if any(k in lower_url or k in alt.lower() for k in DECORATIVE_IMG_KEYWORDS):
                continue
            if abs_url in seen_urls:
                continue
            seen_urls.add(abs_url)
            found.append({
                "url": abs_url,
                "alt": alt or "Documentation screenshot",
                "source_url": page_url,
            })
    except Exception:
        return []
    return found


def classify_page_metadata(
    url: str,
    title: str = "",
    page_text: str = "",
) -> Dict[str, Any]:
    """
    Dynamically classify any crawled page into generalized plugin/content metadata
    without hardcoding specific plugin names. Works for any multi-tenant website.
    """
    parsed = urlparse(url or "")
    path_parts = [seg for seg in (parsed.path or "").lower().split("/") if seg]
    path_lower = (parsed.path or "").lower()
    title_clean = re.sub(r"\s+", " ", title or "").strip()[:200]
    text_lower = (page_text or "").lower()

    content_type = "page"
    plugin_slug = ""
    plugin_url = ""
    feature_name = ""

    if len(path_parts) >= 2 and path_parts[0] in ("docs", "documentation"):
        if path_parts[1] in ("themes", "theme"):
            content_type = "theme"
            if len(path_parts) >= 3:
                feature_name = re.sub(r"[-_]+", " ", path_parts[2]).strip().title()
        else:
            content_type = "plugin_docs"
            plugin_slug = path_parts[1].replace("-plugin", "")
            plugin_url = f"{parsed.scheme}://{parsed.netloc}/{path_parts[0]}/{path_parts[1]}"
            if len(path_parts) >= 3:
                feature_name = re.sub(r"[-_]+", " ", path_parts[2]).strip().title()
    elif len(path_parts) >= 2 and path_parts[0] in ("plugins", "wordpress-plugins", "products"):
        content_type = "plugin_product"
        plugin_slug = path_parts[1].replace("-plugin", "")
        plugin_url = f"{parsed.scheme}://{parsed.netloc}/{path_parts[0]}/{path_parts[1]}"
    elif len(path_parts) >= 1 and path_parts[0] in ("themes", "theme"):
        content_type = "theme"
    elif len(path_parts) >= 1 and path_parts[0] in ("blog", "news", "articles"):
        content_type = "blog"

    # Refine content_type for specialized documentation pages
    if content_type != "theme":
        if "changelog" in path_lower or "release-notes" in path_lower:
            content_type = "changelog"
        elif "troubleshoot" in path_lower:
            content_type = "troubleshooting"
        elif "faq" in path_lower or "frequently-asked" in path_lower:
            content_type = "faq"
        elif "tutorial" in path_lower or "how-to" in path_lower:
            if content_type == "page":
                content_type = "tutorial"

    raw_plugin_name = re.sub(r"[-_]+", " ", plugin_slug).strip().title() if plugin_slug else ""
    try:
        from backend.rag.plugin_aliases import canonicalize_plugin_name
        plugin_name = canonicalize_plugin_name(raw_plugin_name)
    except Exception:
        plugin_name = raw_plugin_name
    if not feature_name and title_clean:
        feature_name = title_clean.split("|")[0].split("–")[0].strip()[:120]

    return {
        "plugin_name": plugin_name,
        "plugin_url": plugin_url,
        "page_url": url,
        "content_type": content_type,
        "feature_name": feature_name,
        "topic": feature_name or plugin_name or title_clean,
        "source_title": title_clean,
    }


def extract_canonical_url(html_content: str, current_url: str) -> Optional[str]:
    """Extract <link rel='canonical' href='...'> if present and valid."""
    try:
        soup = BeautifulSoup(html_content, "html.parser")
        canonical_tag = soup.find(
            "link",
            rel=lambda r: r and "canonical" in (r if isinstance(r, str) else " ".join(r)).lower(),
        )
        if canonical_tag and canonical_tag.get("href"):
            raw_href = str(canonical_tag["href"]).strip()
            if raw_href and not raw_href.startswith(("javascript:", "mailto:", "tel:", "data:")):
                return urljoin(current_url, raw_href)
    except Exception:
        pass
    return None


def parse_sitemap_xml(xml_bytes: bytes) -> Tuple[List[str], List[str]]:
    """
    Parse XML sitemap or sitemapindex into (sub_sitemaps, page_urls).
    Safely resolves standard XML entities and ignores XML namespaces.
    Falls back to regex extraction if XML is non-well-formed.
    """
    sub_sitemaps: List[str] = []
    page_urls: List[str] = []

    try:
        root = ET.fromstring(xml_bytes)
        is_index = "sitemapindex" in root.tag.lower()

        for elem in root.iter():
            tag = elem.tag.split("}")[-1] if "}" in elem.tag else elem.tag
            if tag.lower() == "loc" and elem.text:
                loc_val = elem.text.strip()
                if not loc_val:
                    continue
                loc_lower = loc_val.lower()
                if is_index or loc_lower.endswith(".xml") or loc_lower.endswith(".xml.gz") or "sitemap" in loc_lower:
                    if loc_val not in sub_sitemaps:
                        sub_sitemaps.append(loc_val)
                else:
                    if loc_val not in page_urls:
                        page_urls.append(loc_val)
        return sub_sitemaps, page_urls

    except Exception as e:
        logger.debug(f"ElementTree parsing exception, using fallback regex: {e}")

    # Fallback to regex parsing if XML is malformed
    try:
        text_content = xml_bytes.decode("utf-8", errors="replace")
        locs = re.findall(r"<loc>(.*?)</loc>", text_content, re.IGNORECASE)
        for loc in locs:
            cleaned = html.unescape(loc.strip())
            if not cleaned:
                continue
            cleaned_lower = cleaned.lower()
            if cleaned_lower.endswith(".xml") or cleaned_lower.endswith(".xml.gz") or "sitemap" in cleaned_lower:
                if cleaned not in sub_sitemaps:
                    sub_sitemaps.append(cleaned)
            else:
                if cleaned not in page_urls:
                    page_urls.append(cleaned)
    except Exception as fe:
        logger.warning(f"Regex fallback parsing also failed: {fe}")

    return sub_sitemaps, page_urls


class WebsiteCrawler:
    """Crawls pages from a website, strips boilerplate, and produces structured chunks for Qdrant."""

    def __init__(
        self,
        max_depth: Optional[int] = None,
        max_pages: Optional[int] = None,
        max_sitemaps: Optional[int] = None,
        filter_attachments: Optional[bool] = None,
        filter_taxonomies: Optional[bool] = None,
        timeout: Optional[int] = None,
        allow_localhost: bool = False,
        delay: Optional[float] = None,
        explore_clicks: Optional[bool] = None,
        max_explore_clicks: Optional[int] = None,
        user_agent: Optional[str] = None,
    ):
        self.max_depth = max_depth if (max_depth is not None and max_depth > 0) else settings.max_crawl_depth
        self.max_pages = max_pages if (max_pages is not None and max_pages > 0) else settings.max_crawl_pages
        self.max_sitemaps = max_sitemaps if (max_sitemaps is not None and max_sitemaps > 0) else getattr(settings, "max_crawl_sitemaps", 50)
        self.filter_attachments = filter_attachments if filter_attachments is not None else getattr(settings, "crawl_filter_attachments", True)
        self.filter_taxonomies = filter_taxonomies if filter_taxonomies is not None else getattr(settings, "crawl_filter_taxonomies", True)
        self.timeout = timeout if (timeout is not None and timeout > 0) else settings.crawl_timeout_seconds
        self.allow_localhost = allow_localhost
        self.delay = delay if delay is not None else settings.crawl_request_delay
        self.explore_clicks = explore_clicks if explore_clicks is not None else settings.crawl_explore_clicks
        self.max_explore_clicks = max_explore_clicks if max_explore_clicks is not None else settings.crawl_max_explore_clicks
        self.user_agent = user_agent if user_agent else getattr(settings, "crawl_user_agent", None)
        self.max_response_bytes = settings.max_crawl_response_bytes
        self.interactive_states_explored = 0
        self.coverage_diagnostics: Dict[str, Any] = {}
        self._sitemap_stats: Dict[str, int] = {}
        self._playwright = None
        self._browser = None

    def _get_or_create_browser(self):
        """Retrieve existing browser or launch a reusable headless Chromium instance (G7)."""
        if self._browser is not None:
            return self._browser
        try:
            from playwright.sync_api import sync_playwright
            self._playwright = sync_playwright().start()
            self._browser = self._playwright.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
            )
            return self._browser
        except Exception as e:
            logger.debug(f"Playwright browser initialization not available: {e}")
            return None

    @staticmethod
    def _extract_clean_rendered_text(page) -> str:
        """
        Extract clean primary text from Playwright rendered page.
        Prefers semantic main containers (main, article, [role=main]) and suppresses
        structural navigation, sidebars, and footers while preserving meaningful content
        and providing a safe fallback.
        """
        try:
            return page.evaluate(EXTRACT_MAIN_CONTENT_JS) or ""
        except Exception as e:
            logger.debug(f"Error evaluating clean content JS: {e}")
            try:
                return page.inner_text("body") or ""
            except Exception:
                return ""

    def close(self):
        """Cleanly close persistent browser and playwright instances (G7)."""
        if self._browser is not None:
            try:
                self._browser.close()
            except Exception:
                pass
            self._browser = None
        if self._playwright is not None:
            try:
                self._playwright.stop()
            except Exception:
                pass
            self._playwright = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def fetch_robots_txt(self, base_url: str) -> Tuple[Optional[RobotFileParser], List[str]]:
        """
        Fetch and parse robots.txt for the given site.
        Returns: (RobotFileParser or None, list of sitemap URLs declared in robots.txt)
        """
        sitemaps = []
        try:
            parsed = urlparse(base_url)
            robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
            safe, _ = is_ssrf_safe_url(robots_url, allow_localhost=self.allow_localhost)
            if not safe:
                return None, []

            headers = dict(DEFAULT_BROWSER_HEADERS)
            if self.user_agent:
                headers["User-Agent"] = self.user_agent

            with httpx.Client(timeout=8.0, follow_redirects=True, headers=headers) as client:
                resp = client.get(robots_url)
                if resp.status_code == 200:
                    # Ignore HTML 404 or SPA shells masquerading as 200 robots.txt (G8)
                    ct = resp.headers.get("content-type", "").lower()
                    sample = resp.text[:200].lower()
                    if "text/html" in ct or "<!doctype html" in sample or "<html" in sample:
                        logger.debug(f"robots.txt returned HTML SPA shell for {base_url}, skipping.")
                        return None, []

                    rfp = RobotFileParser()
                    lines = resp.text.splitlines()
                    rfp.parse(lines)

                    for line in lines:
                        if line.lower().startswith("sitemap:"):
                            parts = line.split(":", 1)
                            if len(parts) == 2:
                                sm_url = parts[1].strip()
                                if sm_url.startswith("http"):
                                    sitemaps.append(sm_url)
                    return rfp, sitemaps
        except Exception as e:
            logger.debug(f"Could not load robots.txt for {base_url}: {e}")
        return None, sitemaps

    def discover_sitemap_urls(self, base_url: str, extra_sitemaps: List[str] = None) -> List[str]:
        """
        Fetch and parse sitemap.xml, sitemap_index.xml, and declared robots.txt sitemaps.
        Discovers internal page URLs recursively up to max_sitemaps, handling XML entities,
        gzip compression (.xml.gz), and filtering attachments and taxonomy archives if configured.
        """
        parsed = urlparse(base_url)
        candidate_sitemaps = [
            f"{parsed.scheme}://{parsed.netloc}/sitemap.xml",
            f"{parsed.scheme}://{parsed.netloc}/sitemap_index.xml",
        ]
        if extra_sitemaps:
            for es in extra_sitemaps:
                if es not in candidate_sitemaps:
                    candidate_sitemaps.append(es)

        discovered_urls: List[str] = []
        seen_sitemaps: Set[str] = set()
        sitemaps_processed = 0
        sitemaps_failed = 0
        urls_excluded_by_filter = 0

        headers = dict(SITEMAP_HEADERS)
        if self.user_agent:
            headers["User-Agent"] = self.user_agent

        with httpx.Client(timeout=self.timeout or 10.0, follow_redirects=True, headers=headers) as client:
            while candidate_sitemaps and len(seen_sitemaps) < self.max_sitemaps:
                sitemap_url = candidate_sitemaps.pop(0)
                norm_sm = normalize_url(sitemap_url)
                if norm_sm in seen_sitemaps:
                    continue
                seen_sitemaps.add(norm_sm)

                safe, _ = is_ssrf_safe_url(sitemap_url, allow_localhost=self.allow_localhost)
                if not safe:
                    continue

                if not is_same_domain(base_url, sitemap_url):
                    continue

                # Filter sitemaps by type
                if self.filter_attachments and is_attachment_sitemap(sitemap_url):
                    logger.debug(f"Skipping attachment sitemap: {sitemap_url}")
                    continue
                if self.filter_taxonomies and is_taxonomy_sitemap(sitemap_url):
                    logger.debug(f"Skipping taxonomy sitemap: {sitemap_url}")
                    continue

                try:
                    resp = client.get(sitemap_url)
                    if getattr(resp, "history", []):
                        final_sm = normalize_url(str(getattr(resp, "url", sitemap_url)))
                        seen_sitemaps.add(final_sm)

                    if resp.status_code == 200 and resp.content:
                        content_type = resp.headers.get("content-type", "").lower()
                        content_sample = resp.content[:400].lower()
                        if (
                            b"text/html" in content_type.encode()
                            and b"<urlset" not in content_sample
                            and b"<sitemapindex" not in content_sample
                        ) or b"<!doctype html" in content_sample:
                            logger.debug(f"Sitemap {sitemap_url} returned HTML instead of XML, skipping.")
                            continue

                        raw_bytes = resp.content
                        if raw_bytes[:2] == b"\x1f\x8b" or sitemap_url.lower().endswith(".gz"):
                            try:
                                raw_bytes = gzip.decompress(raw_bytes)
                            except Exception as ge:
                                logger.warning(f"Could not decompress gzip sitemap {sitemap_url}: {ge}")
                                sitemaps_failed += 1
                                continue

                        sub_sitemaps, page_locs = parse_sitemap_xml(raw_bytes)
                        sitemaps_processed += 1

                        for sub in sub_sitemaps:
                            norm_sub = normalize_url(sub)
                            if (
                                norm_sub not in seen_sitemaps
                                and norm_sub not in candidate_sitemaps
                                and is_same_domain(base_url, norm_sub)
                            ):
                                if self.filter_attachments and is_attachment_sitemap(norm_sub):
                                    continue
                                if self.filter_taxonomies and is_taxonomy_sitemap(norm_sub):
                                    continue
                                candidate_sitemaps.append(norm_sub)

                        for ploc in page_locs:
                            clean_ploc = normalize_url(ploc)
                            if not is_same_domain(base_url, clean_ploc) or is_url_excluded(clean_ploc):
                                continue
                            if self.filter_attachments and is_attachment_url(clean_ploc):
                                urls_excluded_by_filter += 1
                                continue
                            if self.filter_taxonomies and is_taxonomy_url(clean_ploc):
                                urls_excluded_by_filter += 1
                                continue
                            if clean_ploc not in discovered_urls:
                                discovered_urls.append(clean_ploc)
                    else:
                        sitemaps_failed += 1
                except Exception as e:
                    logger.debug(f"Could not load sitemap {sitemap_url}: {e}")
                    sitemaps_failed += 1

        self._sitemap_stats = {
            "sitemaps_discovered": len(seen_sitemaps) + len(candidate_sitemaps),
            "sitemaps_processed": sitemaps_processed,
            "sitemaps_failed": sitemaps_failed,
            "urls_excluded_by_filter": urls_excluded_by_filter,
        }
        logger.info(
            f"Sitemap discovery found {len(discovered_urls)} URLs across {sitemaps_processed} sitemaps for {base_url} (excluded {urls_excluded_by_filter} URLs, failed {sitemaps_failed})."
        )
        return discovered_urls

    def extract_page_data(self, html_content: str, url: str) -> Tuple[str, str, List[str]]:
        """
        Extract clean main text, page title, and internal anchor links.
        Strips navigation menus, footers, headers, scripts, styles, forms, and tracking tags.
        Preserves headings, lists, tables, and paragraphs.
        Includes SPA fallback extraction for client-rendered applications.
        """
        soup = BeautifulSoup(html_content, "html.parser")

        # 1. Extract Title
        title = ""
        if soup.title and soup.title.string:
            title = soup.title.string.strip()
        elif soup.find("h1"):
            title = soup.find("h1").get_text().strip()
        elif soup.find("meta", property="og:title"):
            title = soup.find("meta", property="og:title").get("content", "").strip()

        if not title:
            parsed_u = urlparse(url)
            title = parsed_u.path.strip("/") or parsed_u.netloc or url

        # 2. Extract internal anchor links before deleting elements
        links = []
        for a_tag in soup.find_all(["a", "area"], href=True):
            href = a_tag["href"].strip()
            if not href or href.startswith(("javascript:", "mailto:", "tel:", "data:")):
                continue
            if href.startswith("#"):
                # Preserve client-side hash routes (G2) while skipping plain anchor jumps
                if href.startswith(("#/", "#!/")):
                    links.append(urljoin(url, href))
                continue
            full_url = urljoin(url, href)
            links.append(full_url)

        # Also extract link affordances from HTML (G3)
        for el in soup.find_all(attrs={"role": "link"}):
            h = el.get("data-href") or el.get("data-to") or el.get("href")
            if h and not h.startswith(("javascript:", "mailto:", "tel:", "data:")):
                links.append(urljoin(url, h))

        # 3. Detect client-rendered Single-Page App (SPA) bundles before decomposing scripts
        script_sources = []
        for s_tag in soup.find_all("script", src=True):
            s_src = s_tag["src"].strip()
            if s_src and not s_src.startswith(("http://", "https://")):
                script_sources.append(urljoin(url, s_src))

        # 4. Remove boilerplate and clutter tags
        for unwanted in soup.find_all(
            ["script", "style", "nav", "footer", "header", "aside", "noscript", "svg", "form", "button"]
        ):
            unwanted.decompose()

        # 5. Extract structured text preserving headings, paragraphs, and lists
        content_parts = []

        # Check meta description
        meta_desc = soup.find("meta", attrs={"name": "description"}) or soup.find("meta", property="og:description")
        if meta_desc and meta_desc.get("content"):
            content_parts.append(meta_desc.get("content").strip())

        # Prioritize main content containers if present
        main_container = soup.find(["main", "article"]) or soup.find(id=re.compile(r"content|main|app|root", re.I))
        target_root = main_container or soup.body or soup

        # Extract textual headings and paragraphs with structural spacing
        for el in target_root.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "td", "th", "blockquote"]):
            txt = el.get_text().strip()
            if txt and len(txt) > 2:
                content_parts.append(txt)

        raw_text = "\n\n".join(content_parts)
        if not raw_text.strip():
            raw_text = target_root.get_text(separator="\n")

        cleaned = clean_text(raw_text)

        # 6. Client-rendered SPA check:
        # If static HTML body has minimal content (< 120 words) and scripts or mount points are present,
        # trigger headless browser rendering and SPA script discovery.
        is_spa_indicator = bool(
            soup.find(id=re.compile(r"root|app|__next", re.I))
            or script_sources
        )
        static_word_count = len(cleaned.split())
        should_render_browser = (static_word_count < 120 and is_spa_indicator)

        if is_spa_indicator and script_sources:
            spa_text_chunks, spa_routes = self._extract_spa_bundle_text_and_routes(url, script_sources)
            for sr in spa_routes:
                if sr not in links:
                    links.append(sr)
            if spa_text_chunks:
                cleaned = f"{cleaned}\n\n{spa_text_chunks}".strip()

        if should_render_browser:
            logger.info(f"Page {url} appears to be a client-rendered SPA ({static_word_count} words). Launching browser rendering...")
            browser_result = self.render_page_with_browser(url)
            if browser_result:
                b_title, b_cleaned, b_links = browser_result
                title = b_title or title
                cleaned = b_cleaned if b_cleaned else cleaned
                # Merge discovered dynamic links
                for bl in b_links:
                    if bl not in links:
                        links.append(bl)

        return title, cleaned, links

    def render_page_with_browser(self, url: str) -> Optional[Tuple[str, str, List[str]]]:
        """
        Render dynamic JavaScript single-page applications (React, Vue, Vite, Next.js, etc.)
        using headless Chromium via Playwright.
        Returns (title, cleaned_text, discovered_links) from the rendered DOM.
        Reuses browser instance across crawl job (G7) and intercepts subrequests for SSRF safety (G1).
        """
        browser = self._get_or_create_browser()
        if not browser:
            return None

        context = None
        page = None
        try:
            context = browser.new_context(
                user_agent="MultiWebsiteAIChatbotCrawler/1.0 (+http://localhost/bot)",
                viewport={"width": 1280, "height": 800},
            )
            page = context.new_page()

            # SSRF Protection: Intercept all outgoing browser network requests (G1)
            def _intercept_route(route):
                req_url = route.request.url
                if req_url.startswith(("http://", "https://")):
                    safe, msg = is_ssrf_safe_url(req_url, allow_localhost=self.allow_localhost)
                    if not safe:
                        logger.warning(f"Browser blocked SSRF request to {req_url}: {msg}")
                        try:
                            route.abort()
                        except Exception:
                            pass
                        return
                try:
                    route.continue_()
                except Exception:
                    pass

            page.route("**/*", _intercept_route)

            # Navigate to the page and wait for DOM hydration / network idle (G11)
            timeout_ms = min(int(self.timeout * 1000), 20000)
            try:
                page.goto(url, wait_until="networkidle", timeout=timeout_ms)
            except Exception:
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                except Exception as nav_e:
                    logger.warning(f"Browser navigation error for {url}: {nav_e}")
                    return None

            page.wait_for_timeout(1000)

            # Wait for common loading skeleton / spinner overlays to settle if present (G11)
            try:
                page.wait_for_selector(
                    '[aria-busy="true"], .skeleton, .spinner, .loading',
                    state="detached",
                    timeout=2000,
                )
            except Exception:
                pass

            # Gentle scroll trigger for lazy-loaded sections / IntersectionObservers
            try:
                page.evaluate("window.scrollTo(0, document.body.scrollHeight / 2);")
                page.wait_for_timeout(300)
                page.evaluate("window.scrollTo(0, 0);")
                page.wait_for_timeout(200)
            except Exception:
                pass

            # Post-navigation check: Verify redirected URL is safe and not excluded (G1, G5)
            final_url = page.url or url
            safe_final, msg_final = is_ssrf_safe_url(final_url, allow_localhost=self.allow_localhost)
            if not safe_final:
                logger.warning(f"Browser redirected to unsafe URL {final_url}: {msg_final}")
                return None
            if is_url_excluded(final_url):
                logger.debug(f"Browser redirected to excluded URL {final_url}")
                return None

            # Extract rendered page title
            title = page.title() or ""

            # Extract links from all interactive affordances (G3, G12)
            links: List[str] = []
            try:
                js_links = page.evaluate("""() => {
                    const found = new Set();
                    // 1. Standard anchors and area maps
                    document.querySelectorAll('a[href], area[href]').forEach(el => {
                        const h = el.getAttribute('href');
                        if (h && !h.startsWith('javascript:') && !h.startsWith('mailto:') && !h.startsWith('tel:') && !h.startsWith('data:')) {
                            try { found.add(new URL(h, window.location.href).href); } catch(e){}
                        }
                    });
                    // 2. Element link affordances: role=link, data-href, data-to, data-route
                    document.querySelectorAll('[role="link"], [data-href], [data-to], [data-route]').forEach(el => {
                        const h = el.getAttribute('data-href') || el.getAttribute('data-to') || el.getAttribute('data-route') || el.getAttribute('href');
                        if (h && !h.startsWith('javascript:') && !h.startsWith('mailto:') && !h.startsWith('tel:') && !h.startsWith('data:')) {
                            try { found.add(new URL(h, window.location.href).href); } catch(e){}
                        }
                    });
                    // 3. Navigation link tags
                    document.querySelectorAll('link[rel="next"], link[rel="prev"], link[rel="alternate"]').forEach(el => {
                        const h = el.getAttribute('href');
                        if (h) {
                            try { found.add(new URL(h, window.location.href).href); } catch(e){}
                        }
                    });
                    return Array.from(found);
                }""")
                for l in js_links:
                    if l and isinstance(l, str) and l.startswith(("http://", "https://")):
                        links.append(l)
            except Exception as le:
                logger.debug(f"Link extraction warning from rendered page {url}: {le}")

            # Non-destructive button-click exploration (G4, opt-in)
            if self.explore_clicks:
                try:
                    candidate_indices = page.evaluate(f"""() => {{
                        const candidates = [];
                        const destructive = /delete|remove|destroy|logout|signout|cancel|submit|pay|buy|checkout|order|purchase/i;
                        const buttons = document.querySelectorAll('button, [role="button"]');
                        for (let i = 0; i < buttons.length; i++) {{
                            const btn = buttons[i];
                            if (btn.closest('form')) continue;
                            if (btn.getAttribute('type') === 'submit') continue;
                            const text = (btn.innerText || btn.textContent || '').trim();
                            if (destructive.test(text)) continue;
                            candidates.push(i);
                            if (candidates.length >= {self.max_explore_clicks}) break;
                        }}
                        return candidates;
                    }}""")
                    for idx in candidate_indices:
                        try:
                            before_url = page.url
                            btn = page.locator('button, [role="button"]').nth(idx)
                            btn.click(timeout=1500, no_wait_after=True)
                            page.wait_for_timeout(600)
                            after_url = page.url
                            if after_url and after_url != before_url:
                                safe_btn, _ = is_ssrf_safe_url(after_url, allow_localhost=self.allow_localhost)
                                if safe_btn and not is_url_excluded(after_url):
                                    if after_url not in links:
                                        links.append(after_url)
                                # Restore original page URL
                                page.goto(before_url, wait_until="domcontentloaded", timeout=timeout_ms)
                                page.wait_for_timeout(300)
                        except Exception:
                            pass
                except Exception as be:
                    logger.debug(f"Button exploration notice on {url}: {be}")

            # Multi-State Tab & Accordion Unfolding (G10)
            additional_texts: List[str] = []
            try:
                unfold_candidates = page.evaluate("""() => {
                    const candidates = [];
                    const safeTabSelectors = [
                        '[role="tab"]:not([aria-selected="true"])',
                        'details:not([open]) > summary',
                        '[aria-expanded="false"]:not(form):not([type="submit"])',
                        'button[data-tab]',
                        'button[data-toggle="tab"]',
                        'button[data-accordion]',
                        '[role="tablist"] button:not([aria-selected="true"])'
                    ];
                    const destructive = /delete|remove|destroy|logout|signout|cancel|submit|pay|buy|checkout|order|purchase|confirm/i;
                    const elements = document.querySelectorAll(safeTabSelectors.join(', '));
                    for (let i = 0; i < elements.length; i++) {
                        const el = elements[i];
                        if (el.closest('form')) continue;
                        if (el.getAttribute('type') === 'submit') continue;
                        const txt = (el.innerText || el.textContent || '').trim();
                        if (destructive.test(txt)) continue;
                        candidates.push({
                            index: i,
                            text: txt.substring(0, 40)
                        });
                        if (candidates.length >= 12) break;
                    }
                    return candidates;
                }""")

                if unfold_candidates:
                    safe_sel = '[role="tab"]:not([aria-selected="true"]), details:not([open]) > summary, [aria-expanded="false"]:not(form):not([type="submit"]), button[data-tab], button[data-toggle="tab"], button[data-accordion], [role="tablist"] button:not([aria-selected="true"])'
                    for cand in unfold_candidates:
                        try:
                            target = page.locator(safe_sel).nth(cand["index"])
                            if target.is_visible(timeout=400):
                                target.click(timeout=800, no_wait_after=True)
                                page.wait_for_timeout(350)
                                new_body = self._extract_clean_rendered_text(page)
                                if new_body and len(new_body.split()) > 15:
                                    new_clean = clean_text(new_body)
                                    if new_clean and new_clean not in additional_texts:
                                        additional_texts.append(new_clean)
                                        self.interactive_states_explored += 1
                        except Exception:
                            pass
            except Exception as ue:
                logger.debug(f"Tab/accordion unfolding note on {url}: {ue}")

            # Extract clean rendered body text suppressing boilerplate navigation and sidebars (Phase 1)
            body_text = self._extract_clean_rendered_text(page)

            # If inner_text is sparse, fall back to parsing the rendered HTML content
            rendered_html = ""
            try:
                rendered_html = page.content()
            except Exception:
                pass

            # Clean the extracted text and merge unfolded multi-state content
            cleaned = clean_text(body_text) if body_text else ""
            if additional_texts:
                cleaned = f"{cleaned}\n\n" + "\n\n".join(additional_texts)

            if len(cleaned.split()) < 20 and rendered_html:
                soup = BeautifulSoup(rendered_html, "html.parser")
                for unwanted in soup.find_all(
                    ["script", "style", "nav", "footer", "header", "aside", "noscript", "svg"]
                ):
                    unwanted.decompose()
                cleaned = clean_text(soup.get_text(separator="\n"))

            # G13: Extract structured semantic sections if present
            try:
                section_texts = page.evaluate("""() => {
                    const sections = [];
                    document.querySelectorAll('section[id], div[id][data-section], [role="region"][aria-label]').forEach(sec => {
                        const id = sec.getAttribute('id') || sec.getAttribute('aria-label') || '';
                        const text = (sec.innerText || '').trim();
                        if (id && text && text.length > 40) {
                            sections.push(`[Section: ${id}]\\n${text}`);
                        }
                    });
                    return sections;
                }""")
                for st in section_texts:
                    st_clean = clean_text(st)
                    if st_clean and st_clean not in cleaned:
                        cleaned += f"\n\n{st_clean}"
            except Exception:
                pass

            if not title and rendered_html:
                soup = BeautifulSoup(rendered_html, "html.parser")
                if soup.title and soup.title.string:
                    title = soup.title.string.strip()

            if cleaned and len(cleaned.split()) >= 10:
                logger.info(
                    f"Successfully rendered SPA {url} with Playwright: {len(cleaned.split())} words, {len(links)} links found."
                )
                return title, cleaned, links

        except Exception as e:
            logger.warning(f"Playwright rendering failed for {url}: {e}")
        finally:
            if page:
                try:
                    page.close()
                except Exception:
                    pass
            if context:
                try:
                    context.close()
                except Exception:
                    pass

        return None

    def _extract_spa_bundle_text_and_routes(self, base_url: str, script_urls: List[str]) -> Tuple[str, List[str]]:
        """
        Extract human-readable textual strings and discover client-side SPA routes
        from bundled scripts and component imports.
        Enforces SSRF validation on all fetched scripts.
        """
        extracted_sentences: List[str] = []
        discovered_routes: Set[str] = set()
        headers = {"User-Agent": "MultiWebsiteAIChatbotCrawler/1.0 (+http://localhost/bot)"}

        # Filter out framework/dev runtime scripts like @vite, react-refresh, analytics, widget itself
        target_scripts = [
            s
            for s in script_urls
            if not any(ign in s.lower() for ign in ("@vite", "react-refresh", "widget.js", "analytics", "gtm", "node_modules", "@react-refresh"))
        ]
        if not target_scripts:
            target_scripts = [
                s
                for s in script_urls
                if not any(ign in s.lower() for ign in ("@vite", "react-refresh", "widget.js", "analytics", "gtm"))
            ]

        framework_terms = (
            "react", "router", "route", "render", "hook", "component", "boundary",
            "listener", "websocket", "vite", "function", "cannot be", "argument must",
            "failed to", "invalid redirect", "matched leaf", "iterator", "buffer",
            "stream", "adapter", "nested", "read-only", "circular reference", "maxbodylength"
        )

        seen_scripts = set(target_scripts)
        queue = list(target_scripts)

        with httpx.Client(timeout=5.0, follow_redirects=True, headers=headers) as client:
            while queue and len(seen_scripts) < 80:
                s_url = queue.pop(0)
                safe, _ = is_ssrf_safe_url(s_url, allow_localhost=self.allow_localhost)
                if not safe:
                    continue
                try:
                    resp = client.get(s_url)
                    if resp.status_code == 200 and resp.text:
                        # 1. Discover sub-imports excluding external node_modules and vite internals
                        sub_imports = re.findall(r'from\s+["\'](\./[^"\']+|\.\./[^"\']+|/src/[^"\']+)["\']', resp.text)
                        for sub in sub_imports:
                            if any(ign in sub for ign in ("node_modules", "@vite", "@react-refresh", ".css")):
                                continue
                            sub_full = urljoin(s_url, sub)
                            if not re.search(r'\.(jsx|js|tsx|ts)$', sub_full):
                                sub_full += ".jsx"
                            if sub_full not in seen_scripts:
                                seen_scripts.add(sub_full)
                                queue.append(sub_full)

                        # 2. Discover client-side router paths
                        routes = re.findall(r'(?:path|to|href)\s*[:=]\s*["\']([a-zA-Z0-9_\-\/:]+)["\']', resp.text)
                        routes += re.findall(r'<Route[^>]+path=["\']([a-zA-Z0-9_\-\/:]+)["\']', resp.text)
                        for rt in routes:
                            if not re.search(r'\.(js|css|json|png|jpg|svg|ico)$', rt, re.I):
                                clean_rt = "/" + rt.lstrip("/")
                                base_rt = re.sub(r'/:[a-zA-Z0-9_]+', '', clean_rt)
                                if base_rt and base_rt != "/":
                                    full_route = urljoin(base_url, base_rt)
                                    if not is_url_excluded(full_route):
                                        discovered_routes.add(full_route)

                        # 3. Extract UI labels, titles, names, headings, and children
                        ui_strings = re.findall(r'(?:name|label|title|children|heading|description|sentiment)\s*:\s*["\']([A-Za-z0-9\s,\.\?!:;\-\(\)\'/]{3,80})["\']', resp.text)
                        for s in ui_strings:
                            s_clean = s.strip()
                            if len(s_clean) >= 3 and not s_clean.startswith(("http", "data:")) and s_clean not in extracted_sentences:
                                extracted_sentences.append(s_clean)

                        # 4. Extract quoted human-readable phrases
                        matches = re.findall(r'["\'`]([A-Z][a-zA-Z0-9\s,\.\?!:;\-\(\)\'/]{4,120})["\'`]', resp.text)
                        for m in matches:
                            m_clean = m.strip()
                            if re.search(r'[MLHVCSQTAZmlhvcsqtaz]\d|\d[a-z]\d|rgb\(|rgba\(|var\(|px\b', m_clean):
                                continue
                            if any(ft in m_clean.lower() for ft in framework_terms):
                                continue
                            if re.match(r'^[A-Za-z]:[/\\]', m_clean) or m_clean.startswith(("/", "./", "../")):
                                continue
                            if m_clean in ("StrictMode", "Fragment", "Suspense", "ErrorBoundary", "DefaultRoute"):
                                continue
                            if not m_clean.startswith(("http", "data:", "text/", "image/")):
                                if m_clean not in extracted_sentences:
                                    extracted_sentences.append(m_clean)
                except Exception as e:
                    logger.debug(f"Could not load script bundle {s_url}: {e}")

        logger.info(f"SPA bundle analysis for {base_url}: extracted {len(extracted_sentences)} terms, discovered {len(discovered_routes)} routes.")
        return "\n".join(extracted_sentences[:800]), list(discovered_routes)

    def _extract_spa_bundle_text(self, base_url: str, script_urls: List[str]) -> str:
        """Extract human-readable textual strings from bundled SPA scripts."""
        text, _ = self._extract_spa_bundle_text_and_routes(base_url, script_urls)
        return text

    def crawl(
        self,
        start_url: str,
        website_id: str,
        source_id: str,
        registered_domain: Optional[str] = None,
        chunk_size: int = 700,
        chunk_overlap: int = 120,
        progress_callback: Optional[Callable[[int, int, int], None]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Crawl website starting at start_url, discover internal pages up to max_depth and max_pages,
        and generate chunk records ready for Qdrant embedding.
        Enforces tenant isolation, SSRF checks, redirect safety, content deduplication (G5), and robots.txt.
        Reuses browser instance across crawl and ensures cleanup (G7).
        """
        try:
            safe, msg = is_ssrf_safe_url(start_url, allow_localhost=self.allow_localhost)
            if not safe:
                raise ValueError(f"SSRF Protection Error: {msg}")

            robots_parser, robots_sitemaps = self.fetch_robots_txt(start_url)
            sitemap_urls = self.discover_sitemap_urls(start_url, extra_sitemaps=robots_sitemaps)

            splitter = RecursiveCharacterSplitter(chunk_size=chunk_size, chunk_overlap=chunk_overlap)
            start_normalized = normalize_url(start_url)

            visited_urls: Set[str] = set()
            discovered_urls: Set[str] = {start_normalized}
            queued_urls: Set[str] = {start_normalized}
            seen_content_hashes: Set[str] = set()
            canonical_urls_resolved: Dict[str, str] = {}
            status_distribution: Dict[str, int] = {}

            # Priority queue: (priority, depth, sequence_number, url)
            pq: List[Tuple[int, int, int, str]] = []
            pq_seq = 0

            def enqueue_url(u: str, d: int):
                nonlocal pq_seq
                prio = classify_url_priority(u, start_url)
                heapq.heappush(pq, (prio, d, pq_seq, u))
                pq_seq += 1
                queued_urls.add(u)

            enqueue_url(start_normalized, 0)

            # Seed queue with discovered sitemap URLs at depth 1
            for sm_url in sitemap_urls:
                norm_sm = normalize_url(sm_url)
                if is_same_domain(start_url, norm_sm, registered_domain) and not is_url_excluded(norm_sm):
                    if self.filter_attachments and is_attachment_url(norm_sm):
                        continue
                    if self.filter_taxonomies and is_taxonomy_url(norm_sm):
                        continue
                    discovered_urls.add(norm_sm)
                    if norm_sm not in queued_urls:
                        enqueue_url(norm_sm, 1)

            all_chunks: List[Dict[str, Any]] = []
            chunk_counter = 0
            pages_crawled_count = 0
            pages_failed_count = 0
            pages_skipped_count = 0

            headers = dict(DEFAULT_BROWSER_HEADERS)
            if self.user_agent:
                headers["User-Agent"] = self.user_agent

            if progress_callback:
                progress_callback(len(discovered_urls), pages_crawled_count, pages_failed_count)

            with httpx.Client(timeout=self.timeout, follow_redirects=True, headers=headers) as client:
                while pq and len(visited_urls) < self.max_pages:
                    prio, depth, _, current_url = heapq.heappop(pq)

                    if current_url in visited_urls:
                        continue
                    visited_urls.add(current_url)

                    # SSRF check per target URL
                    url_safe, url_msg = is_ssrf_safe_url(current_url, allow_localhost=self.allow_localhost)
                    if not url_safe:
                        logger.warning(f"Skipping unsafe URL {current_url}: {url_msg}")
                        pages_failed_count += 1
                        if progress_callback:
                            progress_callback(len(discovered_urls), pages_crawled_count, pages_failed_count)
                        continue

                    # Exclude unwanted paths (login, logout, admin, cart)
                    if is_url_excluded(current_url):
                        logger.debug(f"Skipping excluded path: {current_url}")
                        pages_skipped_count += 1
                        continue

                    # Robots.txt check
                    if robots_parser and not robots_parser.can_fetch("MultiWebsiteAIChatbotCrawler", current_url):
                        logger.info(f"Robots.txt forbids crawling: {current_url}")
                        pages_skipped_count += 1
                        continue

                    try:
                        if self.delay > 0:
                            time.sleep(self.delay)

                        logger.info(f"Crawling [prio={prio}, depth={depth}]: {current_url}")
                        response = client.get(current_url)
                        status_str = str(response.status_code)
                        status_distribution[status_str] = status_distribution.get(status_str, 0) + 1

                        # Exponential backoff on HTTP 429 Rate Limiting
                        if response.status_code == 429:
                            logger.warning(f"Rate limited (429) crawling {current_url}. Applying backoff...")
                            for backoff_sec in [1.5, 3.0, 5.0]:
                                time.sleep(backoff_sec)
                                response = client.get(current_url)
                                status_str = str(response.status_code)
                                status_distribution[status_str] = status_distribution.get(status_str, 0) + 1
                                if response.status_code != 429:
                                    break

                        # Revalidate final URL after redirect for SSRF safety (G1)
                        history = getattr(response, "history", [])
                        resolved_url = current_url
                        if history:
                            final_url = str(getattr(response, "url", current_url))
                            final_safe, final_msg = is_ssrf_safe_url(final_url, allow_localhost=self.allow_localhost)
                            if not final_safe:
                                logger.warning(f"Redirected to unsafe destination {final_url}: {final_msg}")
                                pages_failed_count += 1
                                if progress_callback:
                                    progress_callback(len(discovered_urls), pages_crawled_count, pages_failed_count)
                                continue
                            if is_url_excluded(final_url):
                                logger.debug(f"Redirected to excluded URL {final_url}")
                                pages_skipped_count += 1
                                continue
                            norm_final = normalize_url(final_url)
                            visited_urls.add(norm_final)
                            resolved_url = norm_final

                        if response.status_code != 200:
                            logger.warning(f"Non-200 status ({response.status_code}) for {current_url}")
                            pages_failed_count += 1
                            if progress_callback:
                                progress_callback(len(discovered_urls), pages_crawled_count, pages_failed_count)
                            continue

                        # Check response size limit to prevent memory bloat
                        raw_content = getattr(response, "content", None)
                        if raw_content is None:
                            raw_content = getattr(response, "text", "").encode("utf-8")
                        content_length = len(raw_content)
                        if content_length > self.max_response_bytes:
                            logger.warning(f"Response size {content_length} bytes exceeds limit for {current_url}")
                            pages_failed_count += 1
                            if progress_callback:
                                progress_callback(len(discovered_urls), pages_crawled_count, pages_failed_count)
                            continue

                        content_type = response.headers.get("content-type", "").lower()
                        if "text/html" not in content_type and "application/xhtml" not in content_type:
                            pages_skipped_count += 1
                            continue

                        title, page_text, discovered_links = self.extract_page_data(response.text, current_url)
                        page_youtube_videos = extract_youtube_videos_from_html(
                            response.text,
                            page_title=title,
                            source_url=resolved_url,
                        )
                        page_doc_images = extract_doc_images_from_html(
                            html_content=response.text,
                            page_url=resolved_url,
                            allowed_domain=registered_domain,
                        )
                        if page_youtube_videos and page_text:
                            yt_lines = [
                                f"- {v['title']}: {v['url']}" for v in page_youtube_videos
                            ]
                            page_text = page_text.rstrip() + "\n\nVideo Tutorials:\n" + "\n".join(yt_lines)

                        # Canonical URL resolution
                        canonical_cand = extract_canonical_url(response.text, resolved_url)
                        effective_url = resolved_url
                        if canonical_cand and is_same_domain(start_url, canonical_cand, registered_domain):
                            norm_canon = normalize_url(canonical_cand)
                            if not is_url_excluded(norm_canon):
                                canonical_urls_resolved[current_url] = norm_canon
                                effective_url = norm_canon

                        pages_crawled_count += 1

                        # Deduplication check (G5): prevent duplicate chunks across alias or redirected pages
                        if page_text and len(page_text.strip()) > 10:
                            content_hash = hashlib.sha256(page_text.strip().encode("utf-8")).hexdigest()
                            if content_hash in seen_content_hashes:
                                logger.info(f"Skipping duplicate content page: {current_url}")
                                pages_skipped_count += 1
                            else:
                                seen_content_hashes.add(content_hash)

                                # Page-context annotation for semantic embedding and retrieval (Phase 3)
                                parsed_u = urlparse(effective_url)
                                route_path = parsed_u.path or "/"
                                if parsed_u.fragment and parsed_u.fragment.startswith(("/", "!/")):
                                    route_path += f"#{parsed_u.fragment}"

                                clean_t = re.sub(r"\s+", " ", title or "").strip()[:100]
                                if clean_t and route_path != "/":
                                    context_prefix = f"[{clean_t} | {route_path}]"
                                elif clean_t:
                                    context_prefix = f"[{clean_t}]"
                                elif route_path != "/":
                                    context_prefix = f"[{route_path}]"
                                else:
                                    context_prefix = ""

                                page_meta = classify_page_metadata(effective_url, title=title, page_text=page_text)
                                crawled_at_iso = datetime.now(timezone.utc).isoformat()
                                splits = splitter.split_text(page_text)
                                non_empty_splits = [t for t in splits if t and t.strip()]
                                page_chunk_count = len(non_empty_splits)
                                current_section_heading = ""
                                for page_chunk_index, txt in enumerate(non_empty_splits):
                                    chunk_counter += 1

                                    # Track nearest H2/H3/section heading so settings checkboxes keep their heading context
                                    for ln in txt.splitlines():
                                        s_ln = ln.strip()
                                        if s_ln.startswith("## ") or s_ln.startswith("### "):
                                            current_section_heading = s_ln.lstrip("#").strip()[:120]
                                        elif 8 <= len(s_ln) <= 90 and not s_ln.endswith(".") and s_ln.istitle():
                                            current_section_heading = s_ln

                                    heading_prefix = (
                                        f"[Section: {current_section_heading}]\n"
                                        if current_section_heading and current_section_heading.lower() not in txt.lower()
                                        else ""
                                    )

                                    # Include short page-context label in embedded text if not already present
                                    if context_prefix and not txt.startswith(context_prefix):
                                        annotated_txt = f"{context_prefix}\n{heading_prefix}{txt}"
                                    else:
                                        annotated_txt = f"{heading_prefix}{txt}"

                                    all_chunks.append({
                                        "website_id": str(website_id),
                                        "source_id": str(source_id),
                                        "chunk_id": page_chunk_index,
                                        "chunk_scheme": "page_local_v2",
                                        "page_chunk_count": page_chunk_count,
                                        "text": annotated_txt,
                                        "content": annotated_txt,
                                        "document_name": title[:200],
                                        "page_title": title[:200],
                                        "source_type": "website",
                                        "source_url": effective_url,
                                        "route_path": route_path,
                                        "page_number": None,
                                        "plugin_name": page_meta["plugin_name"],
                                        "plugin_url": page_meta["plugin_url"],
                                        "page_url": page_meta["page_url"],
                                        "content_type": page_meta["content_type"],
                                        "feature_name": page_meta["feature_name"],
                                        "topic": page_meta["topic"],
                                        "source_title": page_meta["source_title"],
                                        "youtube_videos": page_youtube_videos,
                                        "doc_images": page_doc_images,
                                        "content_hash": content_hash,
                                        "crawled_at": crawled_at_iso,
                                    })

                        # Register discovered links and queue within depth limit
                        for link in discovered_links:
                            norm_link = normalize_url(link)
                            if not is_url_excluded(norm_link) and is_same_domain(start_url, norm_link, registered_domain):
                                if self.filter_attachments and is_attachment_url(norm_link):
                                    continue
                                if self.filter_taxonomies and is_taxonomy_url(norm_link):
                                    continue
                                discovered_urls.add(norm_link)
                                if depth < self.max_depth:
                                    if norm_link not in visited_urls and norm_link not in queued_urls:
                                        enqueue_url(norm_link, depth + 1)

                        if progress_callback:
                            progress_callback(len(discovered_urls), pages_crawled_count, pages_failed_count)

                    except Exception as e:
                        logger.error(f"Error crawling {current_url}: {e}")
                        pages_failed_count += 1
                        if progress_callback:
                            progress_callback(len(discovered_urls), pages_crawled_count, pages_failed_count)
                        continue

            reached_max = len(visited_urls) >= self.max_pages
            stop_reason = "max_pages_reached" if reached_max else ("queue_exhausted" if not pq else "completed")

            total_discovered = max(len(discovered_urls), len(visited_urls) + len(pq))
            pages_pending = len(pq)
            cov_ratio = (pages_crawled_count / max(1, total_discovered)) if total_discovered else 1.0
            if pages_failed_count > 0:
                cov_ratio *= 0.8

            smap_stats = getattr(self, "_sitemap_stats", {})
            self.coverage_diagnostics = {
                "pages_discovered": total_discovered,
                "pages_queued": len(queued_urls),
                "pages_crawled": pages_crawled_count,
                "pages_failed": pages_failed_count,
                "pages_skipped": pages_skipped_count,
                "pages_pending": pages_pending,
                "total_chunks": len(all_chunks),
                "interactive_states_explored": self.interactive_states_explored,
                "coverage_score": round(min(1.0, cov_ratio), 2),
                "sitemaps_discovered": smap_stats.get("sitemaps_discovered", 0),
                "sitemaps_processed": smap_stats.get("sitemaps_processed", 0),
                "sitemaps_failed": smap_stats.get("sitemaps_failed", 0),
                "unique_urls_discovered": len(discovered_urls),
                "urls_excluded_by_filter": smap_stats.get("urls_excluded_by_filter", 0),
                "reached_max_pages": reached_max,
                "stop_reason": stop_reason,
                "status_distribution": status_distribution,
                "canonical_urls_resolved_count": len(canonical_urls_resolved),
            }

            if progress_callback:
                progress_callback(total_discovered, pages_crawled_count, pages_failed_count)

            logger.info(
                f"Crawl completed. Visited {len(visited_urls)} pages, generated {len(all_chunks)} chunks (failed {pages_failed_count}, pending {pages_pending}). Diagnostics: {self.coverage_diagnostics}"
            )
            return all_chunks

            if progress_callback:
                progress_callback(total_discovered, pages_crawled_count, pages_failed_count)

            logger.info(
                f"Crawl completed. Visited {len(visited_urls)} pages, generated {len(all_chunks)} chunks (failed {pages_failed_count}, pending {pages_pending}). Diagnostics: {self.coverage_diagnostics}"
            )
            return all_chunks
        finally:
            self.close()
