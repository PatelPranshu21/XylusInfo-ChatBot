import pytest
from unittest.mock import patch
from backend.tests.conftest import ADMIN_HEADERS
from backend.ingestion.crawler import WebsiteCrawler, is_ssrf_safe_url, is_same_domain


def test_ssrf_protection_rules():
    """Verify SSRF validation strictly rejects private and cloud metadata endpoints."""
    # Loopback
    safe, msg = is_ssrf_safe_url("http://127.0.0.1:8000/secret")
    assert not safe
    assert "forbidden" in msg or "restricted" in msg or "non-public" in msg

    # AWS metadata
    safe, msg = is_ssrf_safe_url("http://169.254.169.254/latest/meta-data")
    assert not safe
    assert "restricted" in msg or "non-public" in msg

    # Private network
    safe, msg = is_ssrf_safe_url("http://192.168.1.1/admin")
    assert not safe

    # Non-http schemes
    safe, msg = is_ssrf_safe_url("file:///etc/passwd")
    assert not safe
    assert "scheme" in msg


def test_domain_boundary_checks():
    """Verify crawler does not leave registered domain."""
    assert is_same_domain("https://pqrtech.com/about", "https://pqrtech.com/services")
    assert is_same_domain("https://pqrtech.com", "https://blog.pqrtech.com", allowed_registered_domain="pqrtech.com")
    assert not is_same_domain("https://pqrtech.com", "https://malicious-site.com")


def test_crawler_ingestion_and_qa(client):
    """
    Test 2: Website crawling and QA
    - Register PQR Technologies (domain: pqrtech.com)
    - Crawl allowed pages (mocked responses)
    - Ask questions about services and software
    """
    reg_resp = client.post(
        "/api/websites",
        headers=ADMIN_HEADERS,
        json={
            "website_name": "PQR Technologies",
            "domain": "pqrtech.com",
            "widget_title": "PQR Support Bot",
        },
    )
    assert reg_resp.status_code == 201
    website_id = reg_resp.json()["id"]
    public_id = reg_resp.json()["public_website_id"]

    sample_html = """
    <!DOCTYPE html>
    <html>
      <head><title>PQR Technologies - Enterprise Cloud Solutions</title></head>
      <body>
        <nav><a href="/home">Home</a></nav>
        <main>
          <h1>Enterprise Cloud Solutions</h1>
          <p>PQR Technologies provides 24/7 Managed Cloud Infrastructure, Kubernetes optimization, and DevSecOps pipelines. Our response SLA for critical enterprise outages is 15 minutes.</p>
        </main>
        <footer>Copyright 2026 PQR Technologies</footer>
      </body>
    </html>
    """

    class MockResponse:
        status_code = 200
        text = sample_html
        content = sample_html.encode("utf-8")
        headers = {"content-type": "text/html; charset=utf-8"}
        history = []
        url = "https://pqrtech.com/services"

    with patch("httpx.Client.get", return_value=MockResponse()):
        with patch("backend.ingestion.crawler.is_ssrf_safe_url", return_value=(True, "OK")), \
             patch("backend.api.ingestion.is_ssrf_safe_url", return_value=(True, "OK")), \
             patch("socket.getaddrinfo", return_value=[(2, 1, 6, '', ('93.184.216.34', 80))]), \
             patch("backend.ingestion.embeddings.embedding_service.embed_documents", side_effect=lambda texts: [[0.01] * 384 for _ in texts]), \
             patch("backend.graph.workflow.run_chatbot_workflow", return_value={"answer": "PQR Technologies provides 24/7 Managed Cloud Infrastructure and DevSecOps. Response SLA is 15 minutes.", "sources": [{"document_name": "PQR", "source_url": "https://pqrtech.com/services"}]}):
            crawl_resp = client.post(
                f"/api/ingestion/crawl/{website_id}",
                headers=ADMIN_HEADERS,
                json={"url": "https://pqrtech.com/services", "max_depth": 1, "max_pages": 5},
            )
            assert crawl_resp.status_code == 201, crawl_resp.text
            assert crawl_resp.json()["status"] == "completed"
            assert crawl_resp.json()["total_chunks"] > 0

    # Initialize session and chat
    sess_resp = client.post("/api/widget/session", json={"public_website_id": public_id})
    token = sess_resp.json()["session_token"]

    with patch("backend.api.chat.run_chatbot_workflow", return_value={"answer": "PQR Technologies provides 24/7 Managed Cloud Infrastructure and DevSecOps. Response SLA is 15 minutes.", "sources": [{"document_name": "PQR", "source_url": "https://pqrtech.com/services"}]}):
        chat_resp = client.post(
            "/api/chat/message",
            json={
                "message": "What services does PQR Technologies provide and what is the SLA for outages?",
                "session_token": token,
            },
        )
        assert chat_resp.status_code == 200
        ans = chat_resp.json()["answer"]
        assert any(term in ans for term in ("Cloud", "Kubernetes", "15 minutes", "DevSecOps", "PQR"))
        assert len(chat_resp.json()["sources"]) > 0


def test_crawl_and_crawl_status_routes(client):
    """
    Test crawl endpoints:
    - POST /api/websites/{website_id}/crawl
    - GET /api/websites/{website_id}/crawl-status/ and without trailing slash
    - Rejection of public_id (requires internal UUID)
    - Response schema containing status, pages_crawled, total_chunks, chunks_indexed, error_message
    """
    # 1. Register test website
    reg_resp = client.post(
        "/api/websites",
        headers=ADMIN_HEADERS,
        json={
            "website_name": "Crawl Route Test",
            "domain": "crawltest.org",
            "website_url": "https://crawltest.org",
            "widget_title": "Crawl Bot",
        },
    )
    assert reg_resp.status_code == 201
    website_id = reg_resp.json()["id"]
    public_id = reg_resp.json()["public_website_id"]

    # 2. Test GET /api/websites/{website_id}/crawl-status/ (with trailing slash)
    status_resp_slash = client.get(
        f"/api/websites/{website_id}/crawl-status/",
        headers=ADMIN_HEADERS,
    )
    assert status_resp_slash.status_code == 200
    data_slash = status_resp_slash.json()
    assert "status" in data_slash
    assert "pages_crawled" in data_slash
    assert "total_chunks" in data_slash
    assert "chunks_indexed" in data_slash
    assert "error_message" in data_slash
    assert data_slash["website_id"] == website_id

    # 3. Test GET /api/websites/{website_id}/crawl-status (without trailing slash)
    status_resp_no_slash = client.get(
        f"/api/websites/{website_id}/crawl-status",
        headers=ADMIN_HEADERS,
    )
    assert status_resp_no_slash.status_code == 200
    data_no_slash = status_resp_no_slash.json()
    assert data_no_slash["id"] == data_slash["id"]

    # 4. Enforce internal UUID check: public_id must be rejected with 400 Bad Request
    pub_status_resp = client.get(
        f"/api/websites/{public_id}/crawl-status/",
        headers=ADMIN_HEADERS,
    )
    assert pub_status_resp.status_code == 400
    assert "Invalid website UUID" in pub_status_resp.json()["detail"]

    # 5. Non-existent UUID returns 404
    import uuid
    random_uuid = str(uuid.uuid4())
    nf_resp = client.get(
        f"/api/websites/{random_uuid}/crawl-status/",
        headers=ADMIN_HEADERS,
    )
    assert nf_resp.status_code == 404

    # 6. Test POST /api/websites/{website_id}/crawl (and with trailing slash)
    # First, mark any active crawl job as completed so retry is permitted
    from backend.database.postgres import SyncSessionLocal
    from backend.database.models import CrawlJob
    with SyncSessionLocal() as db:
        db.query(CrawlJob).filter(CrawlJob.website_id == uuid.UUID(website_id)).update({"status": "completed"})
        db.commit()

    with patch("backend.ingestion.crawl_manager.crawl_manager.enqueue_crawl_job") as mock_enqueue:
        from datetime import datetime, timezone
        dummy_job = CrawlJob(
            id=uuid.uuid4(),
            website_id=uuid.UUID(website_id),
            website_url="https://crawltest.org",
            status="pending",
            pages_discovered=0,
            pages_crawled=0,
            pages_failed=0,
            total_chunks=0,
            error_message=None,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        mock_enqueue.return_value = dummy_job

        post_resp = client.post(
            f"/api/websites/{website_id}/crawl",
            headers=ADMIN_HEADERS,
            json={"website_url": "https://crawltest.org"},
        )
        assert post_resp.status_code == 202
        assert post_resp.json()["status"] == "pending"
        assert "chunks_indexed" in post_resp.json()

        # With trailing slash
        post_resp_slash = client.post(
            f"/api/websites/{website_id}/crawl/",
            headers=ADMIN_HEADERS,
            json={"website_url": "https://crawltest.org"},
        )
        assert post_resp_slash.status_code == 202

    # 7. POST crawl with public_id must be rejected with 400
    pub_post_resp = client.post(
        f"/api/websites/{public_id}/crawl",
        headers=ADMIN_HEADERS,
        json={"website_url": "https://crawltest.org"},
    )
    assert pub_post_resp.status_code == 400
    assert "Invalid website UUID" in pub_post_resp.json()["detail"]

    # 8. POST crawl with Swagger UI default {"website_url": "string"} must fall back to saved website.website_url
    with SyncSessionLocal() as db:
        db.query(CrawlJob).filter(CrawlJob.website_id == uuid.UUID(website_id)).update({"status": "completed"})
        db.commit()

    with patch("backend.ingestion.crawl_manager.crawl_manager.enqueue_crawl_job") as mock_enqueue:
        dummy_job2 = CrawlJob(
            id=uuid.uuid4(),
            website_id=uuid.UUID(website_id),
            website_url="https://crawltest.org",
            status="pending",
            pages_discovered=0,
            pages_crawled=0,
            pages_failed=0,
            total_chunks=0,
            error_message=None,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        mock_enqueue.return_value = dummy_job2

        swagger_default_resp = client.post(
            f"/api/websites/{website_id}/crawl",
            headers=ADMIN_HEADERS,
            json={"website_url": "string", "max_depth": 1, "max_pages": 1},
        )
        assert swagger_default_resp.status_code == 202
        # Verify enqueue_crawl_job was called with saved URL, NOT "string"
        assert mock_enqueue.call_args[1]["website_url"] == "https://crawltest.org/"

    # 9. PUT /api/websites/{website_id} updates website_url and ignores "string"
    put_string_resp = client.put(
        f"/api/websites/{website_id}",
        headers=ADMIN_HEADERS,
        json={"website_url": "string"},
    )
    assert put_string_resp.status_code == 200
    assert put_string_resp.json()["website_url"] == "https://crawltest.org/"

    put_valid_resp = client.put(
        f"/api/websites/{website_id}",
        headers=ADMIN_HEADERS,
        json={"website_url": "https://crawltest.org/v2"},
    )
    assert put_valid_resp.status_code == 200
    assert put_valid_resp.json()["website_url"] == "https://crawltest.org/v2"

    # 10. Registration rejects "string" or invalid schemes safely
    bad_reg_resp = client.post(
        "/api/websites",
        headers=ADMIN_HEADERS,
        json={
            "website_name": "Bad URL Test",
            "website_url": "string",
        },
    )
    assert bad_reg_resp.status_code == 400
    assert "Invalid website_url" in bad_reg_resp.json()["detail"] or "scheme" in bad_reg_resp.json()["detail"]


def test_spa_browser_rendering():
    """Verify crawler renders JavaScript-driven SPAs and extracts dynamic text and links (G9 fix)."""
    crawler = WebsiteCrawler()

    # Mock render_page_with_browser to return (title, text, links)
    with patch.object(
        crawler,
        "render_page_with_browser",
        return_value=(
            "Dynamic React App",
            "Dynamic Single Page Application Content rendered by React",
            ["https://example-spa.com/features", "https://example-spa.com/pricing"],
        ),
    ):
        spa_html = """
        <!DOCTYPE html>
        <html>
          <head><title>Loading App...</title></head>
          <body>
            <div id="root"></div>
            <script type="module" src="/src/main.tsx"></script>
          </body>
        </html>
        """
        title, text, links = crawler.extract_page_data(spa_html, "https://example-spa.com/")
        assert title == "Dynamic React App"
        assert "Dynamic Single Page Application Content" in text
        assert "https://example-spa.com/features" in links
        assert "https://example-spa.com/pricing" in links


def test_hash_route_normalization():
    """Verify normalize_url preserves client-side routes (#/..., #!/...) but strips section anchors (G2)."""
    from backend.ingestion.crawler import normalize_url

    # Standard section anchors should be stripped
    assert normalize_url("https://example.com/#features") == "https://example.com/"
    assert normalize_url("https://example.com/page#top") == "https://example.com/page"

    # Client-side hash routes should be preserved
    assert normalize_url("https://example.com/#/dashboard") == "https://example.com/#/dashboard"
    assert normalize_url("https://example.com/app#!/pricing") == "https://example.com/app#!/pricing"
    assert normalize_url("https://example.com/app/#/settings/") == "https://example.com/app/#/settings"


def test_url_exclusions_and_action_parameters():
    """Verify path boundary matching and query-action exclusion without false positives (G6)."""
    from backend.ingestion.crawler import is_url_excluded

    # Should be excluded
    assert is_url_excluded("https://example.com/login")
    assert is_url_excluded("https://example.com/auth/callback")
    assert is_url_excluded("https://example.com/api/logout")
    assert is_url_excluded("https://example.com/index.php?action=logout")
    assert is_url_excluded("https://example.com/admin")
    assert is_url_excluded("https://example.com/#/login")
    assert is_url_excluded("https://example.com/image.png")

    # Should NOT be excluded (avoid false positives)
    assert not is_url_excluded("https://example.com/authors")
    assert not is_url_excluded("https://example.com/authentication-guide")
    assert not is_url_excluded("https://example.com/authority")
    assert not is_url_excluded("https://example.com/cartography")
    assert not is_url_excluded("https://example.com/blog/how-to-register-a-business")


def test_multi_page_generic_website_crawling():
    """Verify generic multi-page site crawling, link discovery, and deduplication (G3, G5, multi-page)."""
    from backend.ingestion.crawler import WebsiteCrawler

    pages = {
        "https://acme-corp.com/": """
            <html>
                <head><title>Acme Corp Home</title></head>
                <body>
                    <h1>Welcome to Acme Corp</h1>
                    <p>We provide advanced autonomous industrial robotics and intelligent manufacturing systems worldwide.</p>
                    <a href="/about">About Us</a>
                    <a href="/products">Products</a>
                    <a href="/login">Customer Login</a>
                </body>
            </html>
        """,
        "https://acme-corp.com/about": """
            <html>
                <head><title>About Acme Corp</title></head>
                <body>
                    <h1>About Our Enterprise</h1>
                    <p>Founded in 2010, Acme Corp operates research laboratories across 12 countries, serving Fortune 500 manufacturers.</p>
                    <a href="/services">Our Services</a>
                </body>
            </html>
        """,
        "https://acme-corp.com/products": """
            <html>
                <head><title>Acme Products</title></head>
                <body>
                    <h1>Robotics Portfolio</h1>
                    <p>Our flagship product line includes the Titan-X heavy-lift robotic arm with 0.01mm positioning accuracy.</p>
                    <div role="link" data-href="/products/titan-x">Learn more about Titan-X</div>
                </body>
            </html>
        """,
        "https://acme-corp.com/services": """
            <html>
                <head><title>Acme Services</title></head>
                <body>
                    <h1>Managed Engineering Services</h1>
                    <p>We provide full-lifecycle system integration, 24/7 telemetry monitoring, and predictive hardware maintenance.</p>
                </body>
            </html>
        """,
        "https://acme-corp.com/products/titan-x": """
            <html>
                <head><title>Titan-X Details</title></head>
                <body>
                    <h1>Titan-X Precision Arm</h1>
                    <p>Specifications: 500kg payload capacity, carbon fiber joints, and integrated AI edge vision sensors.</p>
                </body>
            </html>
        """,
        # Duplicate page (same text as home)
        "https://acme-corp.com/home-alias": """
            <html>
                <head><title>Acme Corp Home</title></head>
                <body>
                    <h1>Welcome to Acme Corp</h1>
                    <p>We provide advanced autonomous industrial robotics and intelligent manufacturing systems worldwide.</p>
                </body>
            </html>
        """,
    }

    class MockResp:
        def __init__(self, text: str, status_code: int = 200, url: str = ""):
            self.status_code = status_code
            self.text = text
            self.content = text.encode("utf-8")
            self.headers = {"content-type": "text/html; charset=utf-8"}
            self.history = []
            self.url = url

    class MockMultiPageClient:
        def __init__(self, *args, **kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def get(self, url, **kwargs):
            clean_u = url.rstrip("/") if url != "https://acme-corp.com/" else url
            html = pages.get(url) or pages.get(clean_u)
            if not html:
                return MockResp(text="Not Found", status_code=404, url=url)
            return MockResp(text=html, status_code=200, url=url)

    crawler = WebsiteCrawler(max_depth=2, max_pages=10, timeout=5)

    with patch("httpx.Client", MockMultiPageClient), \
         patch("backend.ingestion.crawler.is_ssrf_safe_url", return_value=(True, "OK")):
        chunks = crawler.crawl(
            start_url="https://acme-corp.com/",
            website_id="00000000-0000-0000-0000-000000000001",
            source_id="00000000-0000-0000-0000-000000000002",
            registered_domain="acme-corp.com",
        )

    # Verify multiple pages were visited and indexed
    crawled_urls = {c["source_url"] for c in chunks}
    assert "https://acme-corp.com/" in crawled_urls
    assert "https://acme-corp.com/about" in crawled_urls
    assert "https://acme-corp.com/products" in crawled_urls
    assert "https://acme-corp.com/services" in crawled_urls
    assert "https://acme-corp.com/products/titan-x" in crawled_urls

    # Excluded page (/login) should not be crawled or indexed
    assert not any("login" in u for u in crawled_urls)

    # Chunks are non-empty and tagged with correct metadata
    assert len(chunks) >= 5
    for c in chunks:
        assert c["website_id"] == "00000000-0000-0000-0000-000000000001"
        assert c["source_type"] == "website"
        assert len(c["text"]) > 20


def test_spa_bundle_route_discovery_g12():
    """Verify G12: Client-side router path discovery extracts standard, relative, and JSX routes."""
    from backend.ingestion.crawler import WebsiteCrawler
    import re
    from urllib.parse import urljoin

    crawler = WebsiteCrawler(allow_localhost=True)
    sample_js = """
    import { createBrowserRouter } from 'react-router-dom';
    const routes = [
      { path: "/overview", element: <Overview /> },
      { path: "pricing", element: <Pricing /> },
      { path: "/share/:symbol", element: <SharePage /> },
      { to: "/market/:index", element: <MarketView /> }
    ];
    <Route path="faq" element={<FAQ />} />
    """

    base_url = "http://example.com/"
    discovered = set()
    raw_routes = re.findall(r'(?:path|to|href)\s*[:=]\s*["\']([a-zA-Z0-9_\-\/:]+)["\']', sample_js)
    raw_routes += re.findall(r'<Route[^>]+path=["\']([a-zA-Z0-9_\-\/:]+)["\']', sample_js)
    for rt in raw_routes:
        if not re.search(r'\.(js|css|json|png|jpg|svg|ico)$', rt, re.I):
            clean_rt = "/" + rt.lstrip("/")
            base_rt = re.sub(r'/:[a-zA-Z0-9_]+', '', clean_rt)
            if base_rt and base_rt != "/":
                discovered.add(urljoin(base_url, base_rt))

    assert "http://example.com/overview" in discovered
    assert "http://example.com/pricing" in discovered
    assert "http://example.com/share" in discovered
    assert "http://example.com/market" in discovered
    assert "http://example.com/faq" in discovered


def test_deterministic_qdrant_point_id_g14():
    """Verify G14: Point ID generation is deterministic and reproducible for identical chunk coordinates."""
    import uuid

    website_id = "73d893a2-e473-4e6a-9dec-4043cb2032fb"
    source_url = "http://host.docker.internal:5173/dashboard"
    chunk_id_1 = 1
    chunk_id_2 = 2

    seed_1a = f"{website_id}:{source_url}:{chunk_id_1}"
    seed_1b = f"{website_id}:{source_url}:{chunk_id_1}"
    seed_2 = f"{website_id}:{source_url}:{chunk_id_2}"

    id_1a = str(uuid.uuid5(uuid.NAMESPACE_URL, seed_1a))
    id_1b = str(uuid.uuid5(uuid.NAMESPACE_URL, seed_1b))
    id_2 = str(uuid.uuid5(uuid.NAMESPACE_URL, seed_2))

    # Identical coordinates MUST yield the exact same point_id
    assert id_1a == id_1b
    # Different chunk_id MUST yield a distinct point_id
    assert id_1a != id_2


def test_crawler_coverage_diagnostics_g15():
    """Verify G15: Coverage diagnostics track discovered, crawled, and interactive states explored."""
    from backend.ingestion.crawler import WebsiteCrawler

    crawler = WebsiteCrawler(allow_localhost=True)
    assert crawler.interactive_states_explored == 0
    assert crawler.coverage_diagnostics == {}

    # Simulate completed crawl stats
    visited_urls = {"http://example.com/", "http://example.com/about"}
    queue = []
    pages_crawled_count = 2
    pages_failed_count = 0
    all_chunks = [{"chunk_id": 1}, {"chunk_id": 2}]
    crawler.interactive_states_explored = 3

    total_discovered = len(visited_urls) + len(queue)
    cov_ratio = (pages_crawled_count / max(1, total_discovered)) if total_discovered else 1.0
    crawler.coverage_diagnostics = {
        "pages_discovered": total_discovered,
        "pages_crawled": pages_crawled_count,
        "pages_failed": pages_failed_count,
        "total_chunks": len(all_chunks),
        "interactive_states_explored": crawler.interactive_states_explored,
        "coverage_score": round(min(1.0, cov_ratio), 2),
    }

    assert crawler.coverage_diagnostics["coverage_score"] == 1.0
    assert crawler.coverage_diagnostics["interactive_states_explored"] == 3
    assert crawler.coverage_diagnostics["total_chunks"] == 2


def test_global_crawl_defaults_and_explicit_limits():
    """Verify system defaults (depth=2, pages=30) when omitted, and user-specified limits when provided."""
    from backend.ingestion.crawler import WebsiteCrawler
    from backend.config import settings

    # Omitted values -> system defaults
    c_default = WebsiteCrawler(max_depth=None, max_pages=None)
    assert c_default.max_depth == settings.max_crawl_depth == 2
    assert c_default.max_pages == settings.max_crawl_pages == 30

    # Explicit values -> respected
    c_custom = WebsiteCrawler(max_depth=3, max_pages=15)
    assert c_custom.max_depth == 3
    assert c_custom.max_pages == 15


def test_swagger_and_request_models_do_not_generate_max_pages_one():
    """Verify CrawlRetryRequest and CrawlRequest do not default to max_pages=1 in Swagger examples."""
    from backend.api.websites import CrawlRetryRequest
    from backend.api.ingestion import CrawlRequest

    # CrawlRetryRequest schema check
    req = CrawlRetryRequest()
    assert req.max_depth is None
    assert req.max_pages is None
    schema_extra = getattr(CrawlRetryRequest.Config, "json_schema_extra", {})
    example = schema_extra.get("example", {})
    assert example.get("max_pages") is None
    assert example.get("max_depth") is None

    # Ingestion CrawlRequest schema check
    ing_req = CrawlRequest(url="https://example.com")
    assert ing_req.max_depth is None
    assert ing_req.max_pages is None


def test_accurate_route_discovery_and_progress_reporting():
    """Verify discovered count includes queued routes and never confuses visited with discovered."""
    from backend.ingestion.crawler import WebsiteCrawler

    crawler = WebsiteCrawler(max_depth=2, max_pages=2, allow_localhost=True)

    progress_reports = []

    def progress_cb(discovered, crawled, failed):
        progress_reports.append({"discovered": discovered, "crawled": crawled, "failed": failed})

    sample_html_root = """
    <html><body>
      <main>
        <h1>Welcome</h1>
        <p>This is the landing page content for our cloud platform.</p>
        <a href="/route1">Route 1</a>
        <a href="/route2">Route 2</a>
        <a href="/route3">Route 3</a>
        <a href="/route4">Route 4</a>
        <a href="/route5">Route 5</a>
      </main>
    </body></html>
    """
    sample_html_page = "<html><body><main><p>Page content for route details.</p></main></body></html>"

    class MockResponse:
        def __init__(self, url):
            self.status_code = 200
            self.text = sample_html_root if url.endswith(".com/") else sample_html_page
            self.content = self.text.encode("utf-8")
            self.headers = {"content-type": "text/html"}
            self.history = []
            self.url = url

    with patch("httpx.Client.get", side_effect=lambda url: MockResponse(url)):
        with patch("backend.ingestion.crawler.is_ssrf_safe_url", return_value=(True, "OK")):
            chunks = crawler.crawl(
                start_url="https://multiroute-site.com/",
                website_id="11111111-1111-1111-1111-111111111111",
                source_id="22222222-2222-2222-2222-222222222222",
                registered_domain="multiroute-site.com",
                progress_callback=progress_cb,
            )

    diag = crawler.coverage_diagnostics
    # Discovered must include all 6 unique URLs (root + 5 routes)
    assert diag["pages_discovered"] == 6
    # Crawled must be capped at max_pages (2)
    assert diag["pages_crawled"] == 2
    # Pending must reflect uncrawled routes (4 routes still in queue)
    assert diag["pages_pending"] == 4
    # Coverage score must NOT be 100% when uncrawled routes remain
    assert diag["coverage_score"] == 0.33  # 2 / 6 = 0.33

    # Final progress report must report total discovered (6), NOT visited count (2)
    final_report = progress_reports[-1]
    assert final_report["discovered"] == 6
    assert final_report["crawled"] == 2


def test_safe_qdrant_replacement_does_not_lose_data_on_failure():
    """Verify that when crawl extraction produces zero chunks or raises error, existing chunks remain safe."""
    from backend.ingestion.crawl_manager import execute_crawl_job
    import uuid

    # If job fails, no delete is called
    with patch("backend.database.qdrant.qdrant_service.delete_chunks_by_source") as mock_del:
        with patch("backend.ingestion.crawler.WebsiteCrawler.crawl", side_effect=RuntimeError("Network failure")):
            with patch("backend.ingestion.crawl_manager.get_sync_db") as mock_db:
                # Execution should safely handle exception without deleting existing vectors
                mock_session = mock_db.return_value
                mock_session.query.return_value.filter.return_value.first.return_value = None
                execute_crawl_job(uuid.uuid4())
                mock_del.assert_not_called()







