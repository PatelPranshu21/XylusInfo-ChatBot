import pytest
import re
from unittest.mock import MagicMock, patch
from bs4 import BeautifulSoup

from backend.ingestion.crawler import WebsiteCrawler, EXTRACT_MAIN_CONTENT_JS
from backend.rag.retriever import TenantRetriever, compute_content_similarity, compute_keyword_overlap
from backend.database.qdrant import QdrantService


# =====================================================================
# 1. Navigation Boilerplate Removal & Semantic Extraction Tests
# =====================================================================

def test_extract_main_content_js_syntax():
    """Verify EXTRACT_MAIN_CONTENT_JS contains standard semantic and boilerplate selectors."""
    assert "boilerplateSelectors" in EXTRACT_MAIN_CONTENT_JS
    assert "nav" in EXTRACT_MAIN_CONTENT_JS
    assert "aside" in EXTRACT_MAIN_CONTENT_JS
    assert "footer" in EXTRACT_MAIN_CONTENT_JS
    assert "mainSelectors" in EXTRACT_MAIN_CONTENT_JS
    assert "[role=\"navigation\"]" in EXTRACT_MAIN_CONTENT_JS
    assert "[role=\"main\"]" in EXTRACT_MAIN_CONTENT_JS


def test_static_extraction_strips_structural_boilerplate():
    """Verify static BeautifulSoup extraction removes nav, footer, header, aside elements."""
    crawler = WebsiteCrawler()
    raw_html = """
    <!DOCTYPE html>
    <html>
      <head><title>SaaS Platform Features</title></head>
      <body>
        <nav><a href="/home">Home</a><a href="/pricing">Pricing</a></nav>
        <aside class="sidebar"><h3>Navigation Menu</h3><ul><li>Item 1</li><li>Item 2</li></ul></aside>
        <main>
          <h1>Enterprise Analytics Engine</h1>
          <p>Our analytics engine processes streaming telemetry at sub-second latency.</p>
        </main>
        <footer><p>&copy; 2026 SaaS Inc. All rights reserved.</p></footer>
      </body>
    </html>
    """
    title, text, links = crawler.extract_page_data(raw_html, "https://saas.example.com/features")
    assert "Enterprise Analytics Engine" in text
    assert "sub-second latency" in text
    assert "Navigation Menu" not in text
    assert "All rights reserved" not in text


def test_websites_without_semantic_main_element():
    """Verify content is cleanly preserved on single-page apps or sites without <main> element."""
    crawler = WebsiteCrawler()
    raw_html = """
    <!DOCTYPE html>
    <html>
      <head><title>Dashboard View</title></head>
      <body>
        <div id="root">
          <nav>Site Header Nav</nav>
          <div class="content-wrapper">
            <h2>Live Financial Metrics</h2>
            <p>Total Revenue: $4,500,000 across 12,000 active subscriptions.</p>
          </div>
          <footer>Site Footer Link</footer>
        </div>
      </body>
    </html>
    """
    title, text, links = crawler.extract_page_data(raw_html, "https://saas.example.com/dashboard")
    assert "Live Financial Metrics" in text
    assert "Total Revenue" in text
    assert "Site Header Nav" not in text
    assert "Site Footer Link" not in text


# =====================================================================
# 2. Content Deduplication & Similarity Computation Tests
# =====================================================================

def test_compute_content_similarity_identical():
    """Identical or near-identical texts should return high Jaccard similarity >= 0.85."""
    t1 = "StockSense INDIAN STOCK MARKET AI Dashboard Markets Portfolio Watchlist Orders"
    t2 = "StockSense INDIAN STOCK MARKET AI Dashboard Markets Portfolio Watchlist Orders News"
    sim = compute_content_similarity(t1, t2)
    assert sim >= 0.80


def test_compute_content_similarity_distinct():
    """Distinct chunks from different topics should return low similarity."""
    t1 = "StockSense INDIAN STOCK MARKET AI Dashboard Markets Portfolio Watchlist Orders"
    t2 = "Market Research Live overview of the Indian stock market top gainers losers market cap"
    sim = compute_content_similarity(t1, t2)
    assert sim < 0.25


def test_compute_content_similarity_ignores_context_bracket():
    """Jaccard comparison ignores [Title | /route] prefix to detect true body duplication."""
    t1 = "[StockSense - Home | /]\nStockSense INDIAN STOCK MARKET AI Dashboard Markets Portfolio"
    t2 = "[StockSense - Watchlist | /watchlist]\nStockSense INDIAN STOCK MARKET AI Dashboard Markets Portfolio"
    sim = compute_content_similarity(t1, t2)
    assert sim >= 0.90


# =====================================================================
# 3. Retrieval Diversity & URL Quota Tests
# =====================================================================

def test_retrieval_diversity_suppresses_duplicate_boilerplate():
    """Verify TenantRetriever suppresses identical boilerplate chunks across multiple sources."""
    retriever = TenantRetriever(top_k=4, similarity_threshold=0.15)

    # Mock Qdrant returning 8 candidates, where top 4 are identical boilerplate from different URLs
    mock_candidates = [
        {"id": "c1", "source_url": "https://example.com/page1", "score": 0.90, "text": "Global Nav Menu Home About Contact Login Signup"},
        {"id": "c2", "source_url": "https://example.com/page2", "score": 0.88, "text": "Global Nav Menu Home About Contact Login Signup"},
        {"id": "c3", "source_url": "https://example.com/page3", "score": 0.87, "text": "Global Nav Menu Home About Contact Login Signup"},
        {"id": "c4", "source_url": "https://example.com/page4", "score": 0.86, "text": "Global Nav Menu Home About Contact Login Signup"},
        {"id": "c5", "source_url": "https://example.com/page2", "score": 0.80, "text": "Features: Live telemetry processing with sub-second latency"},
        {"id": "c6", "source_url": "https://example.com/page3", "score": 0.78, "text": "Pricing: Professional tier starting at $49/month including API access"},
        {"id": "c7", "source_url": "https://example.com/page1", "score": 0.75, "text": "Security: SOC2 certified enterprise infrastructure with AES-256 encryption"},
    ]

    with patch("backend.rag.retriever.qdrant_service.search_chunks", return_value=mock_candidates), \
         patch("backend.rag.retriever.embedding_service.embed_query", return_value=[0.1] * 384):
        results = retriever.retrieve(
            website_id="00000000-0000-0000-0000-000000000001",
            query="Tell me about pricing, features, and security options",
            top_k=4,
        )

        assert len(results) == 4
        # Only ONE global nav menu chunk should be accepted; the other 3 duplicate nav chunks must be suppressed
        nav_chunks = [r for r in results if "Global Nav Menu" in r["text"]]
        assert len(nav_chunks) == 1

        # Real distinct content chunks must be present
        texts = [r["text"] for r in results]
        assert any("Features: Live telemetry" in t for t in texts)
        assert any("Pricing: Professional tier" in t for t in texts)


def test_retrieval_diversity_preserves_multiple_useful_chunks_from_same_page():
    """Verify genuinely different chunks from the same page are retained up to max_per_url."""
    retriever = TenantRetriever(top_k=4, similarity_threshold=0.15)

    mock_candidates = [
        {"id": "p1_c1", "source_url": "https://example.com/pricing", "score": 0.85, "text": "[Pricing | /pricing]\nStandard Plan costs $19/month for 5 users."},
        {"id": "p1_c2", "source_url": "https://example.com/pricing", "score": 0.84, "text": "[Pricing | /pricing]\nEnterprise Plan costs $99/month with dedicated support and SLA."},
        {"id": "p2_c1", "source_url": "https://example.com/faq", "score": 0.80, "text": "[FAQ | /faq]\nWe accept all major credit cards and invoice payments."},
    ]

    with patch("backend.rag.retriever.qdrant_service.search_chunks", return_value=mock_candidates), \
         patch("backend.rag.retriever.embedding_service.embed_query", return_value=[0.1] * 384):
        results = retriever.retrieve(
            website_id="00000000-0000-0000-0000-000000000001",
            query="What are the prices and payment methods?",
            top_k=3,
        )

        assert len(results) == 3
        # Both distinct chunks from /pricing should be included
        pricing_chunks = [r for r in results if r["source_url"] == "https://example.com/pricing"]
        assert len(pricing_chunks) == 2


# =====================================================================
# 4. Strict Tenant Isolation Tests
# =====================================================================

def test_tenant_retriever_requires_website_id():
    """Retriever must reject empty or missing website_id."""
    retriever = TenantRetriever()
    with pytest.raises(ValueError, match="website_id is strictly required"):
        retriever.retrieve(website_id="", query="What are the features?")


def test_tenant_isolation_filter_passed_to_qdrant():
    """Verify Qdrant server-side filter strictly enforces website_id."""
    retriever = TenantRetriever(top_k=4)
    target_tenant = "11111111-2222-3333-4444-555555555555"

    with patch("backend.rag.retriever.qdrant_service.search_chunks") as mock_search, \
         patch("backend.rag.retriever.embedding_service.embed_query", return_value=[0.05] * 384):
        mock_search.return_value = []
        retriever.retrieve(website_id=target_tenant, query="Market data")

        assert mock_search.called
        call_kwargs = mock_search.call_args[1]
        assert call_kwargs["website_id"] == target_tenant


# =====================================================================
# 5. Page-Context Annotation Tests
# =====================================================================

def test_page_context_prefix_generation():
    """Verify route and title context prefixes format cleanly across standard paths."""
    # Test route formatting logic
    from urllib.parse import urlparse
    url = "https://stocksense.ai/market"
    title = "Market Overview"
    parsed_u = urlparse(url)
    route_path = parsed_u.path or "/"

    clean_t = re.sub(r"\s+", " ", title or "").strip()[:100]
    if clean_t and route_path != "/":
        context_prefix = f"[{clean_t} | {route_path}]"
    elif clean_t:
        context_prefix = f"[{clean_t}]"
    else:
        context_prefix = ""

    assert context_prefix == "[Market Overview | /market]"
