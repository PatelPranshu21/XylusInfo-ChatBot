import logging
import re
from typing import List, Dict, Any, Optional, Set
from backend.config import settings
from backend.database.qdrant import qdrant_service
from backend.ingestion.embeddings import embedding_service

logger = logging.getLogger(__name__)

STOPWORDS: Set[str] = {
    "a", "an", "the", "and", "or", "but", "if", "because", "as", "what",
    "which", "this", "that", "these", "those", "then", "just", "so", "than",
    "such", "both", "through", "about", "for", "is", "of", "while", "during",
    "to", "from", "in", "out", "on", "off", "again", "further", "then", "once",
    "here", "there", "when", "where", "why", "how", "all", "any", "both", "each",
    "few", "more", "most", "other", "some", "such", "no", "nor", "not", "only",
    "own", "same", "so", "than", "too", "very", "can", "will", "just", "don",
    "should", "now", "are", "they", "used", "available", "does", "do", "did",
}

# Domain-agnostic synonym mapping to bridge common user phrasing with formal documentation
COMMON_SYNONYMS: Dict[str, List[str]] = {
    "fake": ["virtual", "simulated", "mock", "paper"],
    "cash": ["capital", "balance", "funds", "currency"],
    "money": ["capital", "funds", "balance", "virtual"],
    "cost": ["price", "pricing", "tier", "subscription", "plan", "fee"],
    "price": ["cost", "pricing", "plan", "rate", "fee"],
    "fee": ["price", "cost", "charge", "rate"],
    "trial": ["demo", "preview", "test", "free"],
    "docs": ["documentation", "guide", "manual", "api"],
    "doc": ["documentation", "guide", "manual"],
    "specs": ["specifications", "requirements", "details"],
    "latency": ["delay", "speed", "feed", "real-time"],
    "speed": ["latency", "performance", "real-time"],
    "stock": ["equity", "share", "shares", "ticker"],
    "stocks": ["equities", "shares", "tickers", "market"],
    "indicators": ["indicator", "signals", "metrics", "oscillators", "averages"],
    "indicator": ["indicators", "signal", "metric", "oscillator"],
}


def extract_subqueries(query: str) -> List[str]:
    """Extract distinct sub-questions from multi-part queries while keeping the full query primary."""
    clean_q = query.strip()
    subqueries = [clean_q]

    # Split by multiple question marks
    if "?" in clean_q:
        parts = [p.strip() + "?" for p in clean_q.split("?") if len(p.strip()) > 5]
        if len(parts) > 1:
            for p in parts:
                if len(p.split()) >= 3 and p not in subqueries:
                    subqueries.append(p)

    # Split by conjunctions (' and ', ' as well as ', ';')
    if len(subqueries) == 1 and any(conj in clean_q.lower() for conj in (" and ", " as well as ", ";")):
        clauses = re.split(r"(?:\s+(?:and|as well as)\s+|;\s*)", clean_q, flags=re.IGNORECASE)
        if len(clauses) > 1:
            for c in clauses:
                c_clean = c.strip(" ?.,")
                if len(c_clean.split()) >= 3 and c_clean not in subqueries:
                    subqueries.append(c_clean)

    return subqueries[:3]


def compute_keyword_overlap(query: str, text: str) -> float:
    """Compute normalized keyword overlap ratio with synonym expansion."""
    words = re.findall(r"[a-zA-Z0-9_\-]+", query.lower())
    keywords = [w for w in words if len(w) > 2 and w not in STOPWORDS]
    if not keywords:
        return 0.0

    text_lower = text.lower()
    matches = 0
    for kw in keywords:
        if kw in text_lower:
            matches += 1
        elif kw in COMMON_SYNONYMS:
            # Check if any documented synonym exists in the chunk
            if any(syn in text_lower for syn in COMMON_SYNONYMS[kw]):
                matches += 0.85

    return min(1.0, matches / len(keywords))


def compute_content_similarity(text1: str, text2: str) -> float:
    """
    Compute token-level Jaccard similarity between two chunk texts to detect duplicates
    and near-duplicates across pages or re-indexing runs.
    Ignores short bracketed context headers like [Title | /route].
    """
    if not text1 or not text2:
        return 0.0
    t1 = re.sub(r"^\[.*?\]\s*", "", text1).lower()
    t2 = re.sub(r"^\[.*?\]\s*", "", text2).lower()
    tokens1 = set(re.findall(r"[a-z0-9_\-]+", t1))
    tokens2 = set(re.findall(r"[a-z0-9_\-]+", t2))
    if not tokens1 or not tokens2:
        return 0.0
    return len(tokens1 & tokens2) / len(tokens1 | tokens2)


class TenantRetriever:
    """Enforces strict tenant isolation during semantic search across document chunks."""

    def __init__(self, top_k: Optional[int] = None, similarity_threshold: Optional[float] = None):
        self.top_k = top_k or settings.retrieval_top_k
        self.similarity_threshold = similarity_threshold or settings.similarity_threshold

    def retrieve(
        self,
        website_id: str,
        query: str,
        top_k: Optional[int] = None,
        similarity_threshold: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        """
        Embed query variants and execute tenant-filtered retrieval in Qdrant.
        Never executes queries across different websites.
        Applies Reciprocal Rank Fusion (RRF) and hybrid keyword matching.
        """
        if not website_id:
            raise ValueError("website_id is strictly required for retrieval operations.")

        if not query or not query.strip():
            return []

        k = top_k if top_k is not None else self.top_k
        threshold = similarity_threshold if similarity_threshold is not None else self.similarity_threshold
        # Retrieve a deeper candidate pool so diverse, non-repetitive chunks reach the ranking stage (Phase 2)
        candidate_k = max(k * 4, 24) if settings.enable_hybrid_search else max(k * 3, 16)

        subqueries = extract_subqueries(query)
        collected_chunks: Dict[str, Dict[str, Any]] = {}
        rrf_scores: Dict[str, float] = {}
        max_vec_scores: Dict[str, float] = {}

        from backend.rag.plugin_aliases import expand_query_with_canonical_aliases

        for q_idx, subq in enumerate(subqueries):
            expanded_subq = expand_query_with_canonical_aliases(subq)
            query_vector = embedding_service.embed_query(expanded_subq)

            # Mandatory server-side tenant filter in Qdrant
            results = qdrant_service.search_chunks(
                website_id=str(website_id),
                query_vector=query_vector,
                top_k=candidate_k,
                score_threshold=threshold,
            )

            for rank, item in enumerate(results, start=1):
                chunk_id = str(item.get("id") or item.get("chunk_id") or item.get("text", "")[:60])
                if chunk_id not in collected_chunks:
                    collected_chunks[chunk_id] = item
                    rrf_scores[chunk_id] = 0.0
                    max_vec_scores[chunk_id] = 0.0

                # Weight primary query higher than sub-queries
                weight = 1.0 if q_idx == 0 else 0.7
                rrf_scores[chunk_id] += weight * (1.0 / (60.0 + rank))
                raw_score = float(item.get("score", 0.0))
                if raw_score > max_vec_scores[chunk_id]:
                    max_vec_scores[chunk_id] = raw_score

        if not collected_chunks:
            logger.info(f"Tenant retrieval for website {website_id}: retrieved 0 chunks.")
            return []

        # Combine dense vector, keyword overlap, RRF rank fusion, and plugin/content-type affinity
        query_lower = query.lower()
        final_list = []
        for chunk_id, item in collected_chunks.items():
            raw_vec = max_vec_scores[chunk_id]
            kw_overlap = compute_keyword_overlap(query, item.get("text", ""))
            rrf_boost = min(1.0, rrf_scores[chunk_id] * 40.0)

            # Balanced multi-signal hybrid score
            hybrid = (0.55 * raw_vec) + (0.30 * kw_overlap) + (0.15 * rrf_boost)

            # Plugin-aware & documentation-type adjustment (generalized, alias-aware)
            from backend.rag.plugin_aliases import (
                canonicalize_plugin_name,
                classify_query_intent,
                expand_query_with_canonical_aliases,
                resolve_plugin_reference,
            )

            expanded_query = expand_query_with_canonical_aliases(query_lower)
            resolved_plugins = [p.lower() for p in resolve_plugin_reference(query).get("resolved_plugins", [])]
            query_intent = classify_query_intent(query)
            plugin_name = canonicalize_plugin_name(item.get("plugin_name") or "").lower()
            content_type = (item.get("content_type") or "").strip().lower()
            source_url_lower = (item.get("source_url") or "").strip().lower()
            is_howto_query = any(
                kw in expanded_query
                for kw in (
                    "how to", "how do i", "where", "setup", "set up", "configure", "install",
                    "import", "troubleshoot", "error", "fix", "shortcode", "tutorial", "guide",
                    "youtube", "video", "setting", "assign", "enable", "disable", "field mapping",
                    "checkbox", "option", "api key", "token", "delete",
                )
            )
            is_settings_query = any(
                kw in expanded_query
                for kw in ("setting", "configure", "configuration", "enable", "disable", "checkbox", "option", "field mapping", "api key", "token", "assign")
            )
            is_official_doc_url = "/docs/" in source_url_lower
            is_settings_doc_url = is_official_doc_url and any(
                seg in source_url_lower
                for seg in ("/setting", "settings-", "general-settings", "configuration", "field-mapping", "profile-settings")
            )
            wants_video = any(kw in expanded_query for kw in ("youtube", "video", "tutorial", "walkthrough"))

            if plugin_name and (plugin_name in expanded_query or plugin_name in resolved_plugins):
                hybrid += 0.20
            elif plugin_name and resolved_plugins and plugin_name not in resolved_plugins:
                # Mildly deprioritize competing plugins when the query explicitly names a specific plugin
                hybrid -= 0.06

            if content_type in ("plugin_docs", "tutorial", "troubleshooting", "faq") or is_official_doc_url:
                hybrid += 0.10 if is_howto_query else 0.05
                if is_settings_query and is_settings_doc_url:
                    hybrid += 0.06
                if query_intent == "plugin_identification" and is_official_doc_url:
                    # Prefer the plugin's top-level overview page (e.g. /docs/<plugin-slug>) for "what is <plugin>?"
                    path_after_docs = source_url_lower.split("/docs/", 1)[-1].strip("/")
                    if path_after_docs and "/" not in path_after_docs:
                        hybrid += 0.08
            elif (content_type == "plugin_product" or "/plugins/" in source_url_lower) and is_howto_query:
                hybrid -= 0.06
            elif content_type == "theme" and "theme" not in expanded_query:
                hybrid -= 0.15

            if wants_video and item.get("youtube_videos"):
                hybrid += 0.08

            item["score"] = round(hybrid, 4)
            final_list.append(item)

        final_list.sort(key=lambda x: x["score"], reverse=True)

        # Phase 2: Retrieval Diversity & De-duplication Selection
        # Allow up to 5 chunks for multi-option settings pages while preserving
        # normal per-URL diversity for ordinary documentation pages.
        max_per_url = max(2, k // 2) if k >= 4 else 1

        selected: List[Dict[str, Any]] = []
        url_counts: Dict[str, int] = {}

        # Pass 1: Strict diversity (respecting per-URL limits and near-duplicate suppression)
        for item in final_list:
            item_text = item.get("text", "")
            source_key = item.get("source_url") or item.get("document_name", "")
            source_lower = (source_key or "").lower()
            is_settings_page = any(
                seg in source_lower
                for seg in ("/setting", "settings-", "general-settings", "configuration", "field-mapping", "profile-settings")
            )
            effective_max_per_url = max(5, max_per_url) if is_settings_page else max_per_url

            # Deduplicate identical or near-identical content
            if any(compute_content_similarity(item_text, sel.get("text", "")) >= 0.70 for sel in selected):
                continue

            # Limit repetitive chunks from the same source URL
            if source_key and url_counts.get(source_key, 0) >= effective_max_per_url:
                continue

            selected.append(item)
            if source_key:
                url_counts[source_key] = url_counts.get(source_key, 0) + 1
            if len(selected) >= k:
                break

        # Pass 2: Relax URL saturation constraint if candidate pool has fewer distinct URLs (e.g. single-page site)
        # but strictly enforce near-duplicate suppression so duplicate boilerplate is never returned.
        if len(selected) < k:
            for item in final_list:
                if item in selected:
                    continue
                item_text = item.get("text", "")
                if any(compute_content_similarity(item_text, sel.get("text", "")) >= 0.70 for sel in selected):
                    continue
                selected.append(item)
                if len(selected) >= k:
                    break

        results = selected

        logger.info(
            f"Tenant retrieval for website {website_id}: retrieved {len(results)} chunks "
            f"from {len(subqueries)} subqueries (top_k={k}, threshold={threshold})"
        )
        return results


tenant_retriever = TenantRetriever()
