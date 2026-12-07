import gzip
import pytest
from unittest.mock import patch, MagicMock
from backend.ingestion.crawler import (
    WebsiteCrawler,
    parse_sitemap_xml,
    classify_url_priority,
    is_attachment_url,
    is_taxonomy_url,
    is_attachment_sitemap,
    is_taxonomy_sitemap,
    extract_canonical_url,
)
from backend.config import settings


def test_xml_entity_and_gzip_sitemap_parsing():
    """Verify parse_sitemap_xml safely decodes XML entities and handles standard sitemap XML."""
    xml_data = """<?xml version="1.0" encoding="UTF-8"?>
    <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
        <url>
            <loc>https://example.com/products?category=books&amp;sort=asc</loc>
        </url>
        <url>
            <loc>https://example.com/about-us</loc>
        </url>
    </urlset>
    """.encode("utf-8")

    sub_sitemaps, page_urls = parse_sitemap_xml(xml_data)
    assert len(sub_sitemaps) == 0
    assert len(page_urls) == 2
    # Verify &amp; was unescaped to &
    assert "https://example.com/products?category=books&sort=asc" in page_urls
    assert "https://example.com/about-us" in page_urls


def test_sitemap_index_parsing():
    """Verify parse_sitemap_xml correctly identifies sub-sitemaps in a sitemap index."""
    xml_index = """<?xml version="1.0" encoding="UTF-8"?>
    <sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
        <sitemap>
            <loc>https://example.com/post-sitemap.xml</loc>
        </sitemap>
        <sitemap>
            <loc>https://example.com/page-sitemap.xml</loc>
        </sitemap>
        <sitemap>
            <loc>https://example.com/themes-sitemap.xml.gz</loc>
        </sitemap>
    </sitemapindex>
    """.encode("utf-8")

    sub_sitemaps, page_urls = parse_sitemap_xml(xml_index)
    assert len(page_urls) == 0
    assert len(sub_sitemaps) == 3
    assert "https://example.com/post-sitemap.xml" in sub_sitemaps
    assert "https://example.com/page-sitemap.xml" in sub_sitemaps
    assert "https://example.com/themes-sitemap.xml.gz" in sub_sitemaps


def test_url_classification_and_priority():
    """Verify domain-agnostic URL classification prioritizes core value pages over archives and pagination."""
    start_url = "https://example.com"

    # Priority 1: Core content
    assert classify_url_priority("https://example.com", start_url) == 1
    assert classify_url_priority("https://example.com/", start_url) == 1
    assert classify_url_priority("https://example.com/themes/ultra-shop", start_url) == 1
    assert classify_url_priority("https://example.com/plugins/super-forms", start_url) == 1
    assert classify_url_priority("https://example.com/downloads/free-addon", start_url) == 1
    assert classify_url_priority("https://example.com/docs/api-guide", start_url) == 1
    assert classify_url_priority("https://example.com/pricing", start_url) == 1
    assert classify_url_priority("https://example.com/about-us", start_url) == 1

    # Priority 2: Standard pages/posts
    assert classify_url_priority("https://example.com/how-to-build-a-fast-store", start_url) == 2
    assert classify_url_priority("https://example.com/case-study-enterprise", start_url) == 2

    # Priority 3: Taxonomy archives, attachments, pagination
    assert classify_url_priority("https://example.com/category/tech", start_url) == 3
    assert classify_url_priority("https://example.com/post_tag/wordpress", start_url) == 3
    assert classify_url_priority("https://example.com/theme_category/e-commerce", start_url) == 3
    assert classify_url_priority("https://example.com/page/2/", start_url) == 3
    assert classify_url_priority("https://example.com/attachment/screenshot-1", start_url) == 3


def test_attachment_and_taxonomy_detection():
    """Verify regex detectors correctly classify attachment and taxonomy URLs and sitemaps."""
    # Sitemaps
    assert is_attachment_sitemap("https://example.com/attachment-sitemap.xml")
    assert is_attachment_sitemap("https://example.com/attachment-sitemap2.xml")
    assert not is_attachment_sitemap("https://example.com/post-sitemap.xml")

    assert is_taxonomy_sitemap("https://example.com/category-sitemap.xml")
    assert is_taxonomy_sitemap("https://example.com/post_tag-sitemap.xml")
    assert is_taxonomy_sitemap("https://example.com/theme_category-sitemap.xml")
    assert is_taxonomy_sitemap("https://example.com/plugin_tag-sitemap.xml")
    assert not is_taxonomy_sitemap("https://example.com/themes-sitemap.xml")

    # URLs
    assert is_attachment_url("https://example.com/attachment/banner-hero/")
    assert is_taxonomy_url("https://example.com/category/news/")
    assert is_taxonomy_url("https://example.com/post_tag/updates/")
    assert not is_taxonomy_url("https://example.com/theme/modern-store/")


def test_canonical_url_extraction():
    """Verify extract_canonical_url extracts <link rel='canonical'> accurately."""
    html_with_canonical = """
    <!DOCTYPE html>
    <html>
      <head>
        <title>Product Page</title>
        <link rel="canonical" href="https://example.com/products/widget-pro" />
      </head>
      <body><h1>Widget Pro</h1></body>
    </html>
    """
    canonical = extract_canonical_url(html_with_canonical, "https://example.com/products/widget-pro?ref=twitter")
    assert canonical == "https://example.com/products/widget-pro"

    # Relative canonical URL
    html_rel = """<html><head><link rel="canonical" href="/docs/intro" /></head></html>"""
    canonical_rel = extract_canonical_url(html_rel, "https://example.com/documentation/v1")
    assert canonical_rel == "https://example.com/docs/intro"

    # Missing canonical URL
    html_none = """<html><head><title>No Canonical</title></head></html>"""
    assert extract_canonical_url(html_none, "https://example.com/page") is None


def test_sitemap_discovery_exceeding_10_sitemaps():
    """Verify discover_sitemap_urls processes >10 sitemaps (e.g. 13 sitemaps) without truncation."""
    crawler = WebsiteCrawler(max_sitemaps=20, filter_attachments=False, filter_taxonomies=False, allow_localhost=True)

    # 13 sub-sitemaps
    sub_sitemap_urls = [f"https://example.com/sub-{i}-sitemap.xml" for i in range(1, 14)]
    index_xml = "<sitemapindex>" + "".join(f"<sitemap><loc>{u}</loc></sitemap>" for u in sub_sitemap_urls) + "</sitemapindex>"

    class MockClient:
        def __init__(self, *args, **kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def get(self, url):
            resp = MagicMock()
            resp.status_code = 200
            resp.headers = {"content-type": "application/xml"}
            resp.history = []
            if url.endswith("/sitemap_index.xml") or url.endswith("/sitemap.xml"):
                resp.content = index_xml.encode("utf-8")
                resp.text = index_xml
            else:
                # Each sub-sitemap has 2 page URLs
                num = url.split("sub-")[1].split("-")[0]
                content = f"<urlset><url><loc>https://example.com/page-{num}-a</loc></url><url><loc>https://example.com/page-{num}-b</loc></url></urlset>"
                resp.content = content.encode("utf-8")
                resp.text = content
            return resp

    with patch("backend.ingestion.crawler.is_ssrf_safe_url", return_value=(True, "OK")):
        with patch("httpx.Client", MockClient):
            discovered = crawler.discover_sitemap_urls("https://example.com")

    # 13 sitemaps * 2 URLs = 26 URLs discovered (previously capped at 10 sitemaps)
    assert len(discovered) == 26
    assert crawler._sitemap_stats["sitemaps_processed"] >= 14  # sitemap.xml, sitemap_index.xml + 13 sub-sitemaps
    assert crawler._sitemap_stats["sitemaps_failed"] == 0


def test_attachment_and_taxonomy_filtering_in_discovery():
    """Verify attachment and taxonomy sitemaps and URLs are excluded when filtering is active."""
    crawler = WebsiteCrawler(
        max_sitemaps=20,
        filter_attachments=True,
        filter_taxonomies=True,
        allow_localhost=True,
    )

    index_xml = """<sitemapindex>
        <sitemap><loc>https://example.com/post-sitemap.xml</loc></sitemap>
        <sitemap><loc>https://example.com/attachment-sitemap.xml</loc></sitemap>
        <sitemap><loc>https://example.com/category-sitemap.xml</loc></sitemap>
    </sitemapindex>"""

    post_xml = """<urlset>
        <url><loc>https://example.com/post-1</loc></url>
        <url><loc>https://example.com/category/random-tag</loc></url>
        <url><loc>https://example.com/attachment/img-4</loc></url>
    </urlset>"""

    class MockClient:
        def __init__(self, *args, **kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def get(self, url):
            resp = MagicMock()
            resp.status_code = 200
            resp.headers = {"content-type": "application/xml"}
            resp.history = []
            if url.endswith("/sitemap_index.xml") or url.endswith("/sitemap.xml"):
                resp.content = index_xml.encode("utf-8")
                resp.text = index_xml
            elif "post-sitemap.xml" in url:
                resp.content = post_xml.encode("utf-8")
                resp.text = post_xml
            else:
                resp.content = b"<urlset></urlset>"
                resp.text = "<urlset></urlset>"
            return resp

    with patch("backend.ingestion.crawler.is_ssrf_safe_url", return_value=(True, "OK")):
        with patch("httpx.Client", MockClient):
            discovered = crawler.discover_sitemap_urls("https://example.com")

    # Only post-1 is admitted; attachment-sitemap & category-sitemap skipped; category & attachment URLs filtered
    assert discovered == ["https://example.com/post-1"]
    assert crawler._sitemap_stats["urls_excluded_by_filter"] == 2


def test_gzip_sitemap_decompression_in_discovery():
    """Verify .xml.gz sitemaps are automatically decompressed and ingested."""
    crawler = WebsiteCrawler(allow_localhost=True)

    page_xml = b"""<urlset><url><loc>https://example.com/gzip-page-1</loc></url></urlset>"""
    gzipped_bytes = gzip.compress(page_xml)

    class MockClient:
        def __init__(self, *args, **kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def get(self, url):
            resp = MagicMock()
            resp.status_code = 200
            resp.headers = {"content-type": "application/octet-stream"}
            resp.history = []
            if "sitemap.xml" in url:
                resp.content = gzipped_bytes
                resp.text = ""
            return resp

    with patch("backend.ingestion.crawler.is_ssrf_safe_url", return_value=(True, "OK")):
        with patch("httpx.Client", MockClient):
            discovered = crawler.discover_sitemap_urls("https://example.com")

    assert "https://example.com/gzip-page-1" in discovered


def test_priority_queue_and_coverage_diagnostics():
    """Verify crawl priority queue crawls core content before pagination, records diagnostics, and stops at max_pages."""
    crawler = WebsiteCrawler(
        max_depth=2,
        max_pages=3,
        allow_localhost=True,
    )

    crawled_order = []

    class MockClient:
        def __init__(self, *args, **kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def get(self, url):
            crawled_order.append(url)
            resp = MagicMock()
            resp.status_code = 200
            resp.headers = {"content-type": "text/html"}
            resp.history = []
            resp.url = url
            html = f"""<html>
                <head><title>Page {url}</title><link rel="canonical" href="{url}" /></head>
                <body><main><h1>Page Header</h1><p>Useful content for testing crawler execution and chunks.</p></main></body>
            </html>"""
            resp.text = html
            resp.content = html.encode("utf-8")
            return resp

    # Sitemap provides a low priority pagination URL and a high priority plugin URL
    mock_sitemaps = [
        "https://example.com/page/2/",
        "https://example.com/plugins/super-search",
        "https://example.com/about-us",
        "https://example.com/category/news",
    ]

    with patch("backend.ingestion.crawler.is_ssrf_safe_url", return_value=(True, "OK")), \
         patch.object(crawler, "fetch_robots_txt", return_value=(None, [])), \
         patch.object(crawler, "discover_sitemap_urls", return_value=mock_sitemaps), \
         patch("httpx.Client", MockClient):

        chunks = crawler.crawl(
            start_url="https://example.com",
            website_id="00000000-0000-0000-0000-000000000001",
            source_id="00000000-0000-0000-0000-000000000002",
        )

    # Max pages was 3: Root (P1), plugin (P1), and about-us (P1) should be visited before page/2/ (P3)
    assert len(crawled_order) == 3
    assert crawled_order[0] in ("https://example.com", "https://example.com/")
    assert "https://example.com/plugins/super-search" in crawled_order
    assert "https://example.com/about-us" in crawled_order
    assert "https://example.com/page/2/" not in crawled_order  # Low priority was deferred!

    # Coverage diagnostics
    diag = crawler.coverage_diagnostics
    assert diag["pages_crawled"] == 3
    assert diag["reached_max_pages"] is True
    assert diag["stop_reason"] == "max_pages_reached"
    assert diag["pages_pending"] > 0
    assert "200" in diag["status_distribution"]
    assert diag["canonical_urls_resolved_count"] == 3
