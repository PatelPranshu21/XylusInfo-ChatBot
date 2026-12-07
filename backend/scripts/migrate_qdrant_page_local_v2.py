"""
Stage 2 Tenant-Scoped Qdrant Migration Utility: v1 -> page_local_v2

Features:
- Paginated Qdrant scroll for a single tenant (website_id).
- Preserves all existing vectors and payload fields (zero re-embedding, zero LLM calls).
- Groups website chunks by normalized source_url and uploaded documents by source_id.
- Resolves duplicate URLs across multiple source_ids using a deterministic quality score
  (metadata richness, content quality/length, chunk count, and crawl timestamp).
- Assigns 0-based page-local chunk indexes and generates v2 IDs via build_point_id().
- Writes a detailed JSON manifest (old_point_id, new_point_id, source_url, status, etc.).
- Resumable and idempotent: never deletes or modifies legacy v1 points.
- Supports --dry-run (default, strictly read-only), --execute, and --verify.
"""
import argparse
import json
import logging
import os
import sys
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from qdrant_client import QdrantClient
from qdrant_client.http import models

from backend.config import settings
from backend.database.qdrant import (
    CHUNK_SCHEME_V2,
    build_point_id,
    normalize_chunk_url,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("migrate_page_local_v2")


def _score_source_candidate(points: List[Any]) -> Tuple[int, int, int, str]:
    """
    Score a group of points belonging to one (source_url, source_id) candidate.
    Higher tuple wins:
      1. Metadata richness: count of chunks with plugin_name/content_type/youtube_videos
      2. Content quality: total stripped text length across chunks
      3. Chunk count: number of non-empty chunks
      4. Latest crawled_at / created_at ISO timestamp
    """
    rich_meta = 0
    total_chars = 0
    valid_chunks = 0
    latest_ts = ""

    for pt in points:
        p = pt.payload or {}
        txt = (p.get("text") or p.get("content") or "").strip()
        if len(txt) > 10:
            valid_chunks += 1
            total_chars += len(txt)
        if p.get("plugin_name") or p.get("content_type") or p.get("youtube_videos"):
            rich_meta += 1
        ts = str(p.get("crawled_at") or p.get("created_at") or "")
        if ts > latest_ts:
            latest_ts = ts

    return (rich_meta, total_chars, valid_chunks, latest_ts)


def _sort_key_for_chunk(pt: Any) -> Tuple[int, str]:
    p = pt.payload or {}
    cid = p.get("chunk_id", 0)
    try:
        cid_int = int(cid)
    except (TypeError, ValueError):
        cid_int = 0
    return (cid_int, str(pt.id))


def scroll_tenant_points(
    client: QdrantClient,
    collection_name: str,
    tenant_id: str,
    with_vectors: bool = True,
) -> List[Any]:
    """Read all points for a single tenant using paginated scroll."""
    all_points: List[Any] = []
    offset = None
    tenant_filter = models.Filter(
        must=[
            models.FieldCondition(
                key="website_id",
                match=models.MatchValue(value=str(tenant_id)),
            )
        ]
    )
    while True:
        batch, offset = client.scroll(
            collection_name=collection_name,
            scroll_filter=tenant_filter,
            limit=250,
            offset=offset,
            with_payload=True,
            with_vectors=with_vectors,
        )
        all_points.extend(batch)
        if offset is None:
            break
    return all_points


def plan_migration(
    points: List[Any],
    tenant_id: str,
) -> Dict[str, Any]:
    """
    Analyze tenant points and build a deterministic migration plan without writing to Qdrant.
    Returns planned v2 PointStructs, manifest entries, and summary statistics.
    """
    v1_points = [pt for pt in points if (pt.payload or {}).get("chunk_scheme") != CHUNK_SCHEME_V2]
    existing_v2_points = {
        str(pt.id): pt for pt in points if (pt.payload or {}).get("chunk_scheme") == CHUNK_SCHEME_V2
    }

    web_by_url_and_source: Dict[str, Dict[str, List[Any]]] = defaultdict(lambda: defaultdict(list))
    docs_by_source: Dict[str, List[Any]] = defaultdict(list)
    skipped: List[Dict[str, Any]] = []

    for pt in v1_points:
        p = pt.payload or {}
        if str(p.get("website_id")) != str(tenant_id):
            skipped.append({"old_point_id": str(pt.id), "reason": "tenant_mismatch"})
            continue

        raw_url = p.get("source_url")
        norm_url = normalize_chunk_url(raw_url) if raw_url else ""
        src_id = str(p.get("source_id") or "")

        if norm_url:
            web_by_url_and_source[norm_url][src_id].append(pt)
        elif src_id:
            docs_by_source[src_id].append(pt)
        else:
            skipped.append({"old_point_id": str(pt.id), "reason": "missing_source_url_and_source_id"})

    planned_points: List[models.PointStruct] = []
    manifest_entries: List[Dict[str, Any]] = []
    seen_new_ids: set = set()
    duplicate_urls_resolved = 0

    # 1. Website URLs
    for norm_url in sorted(web_by_url_and_source.keys()):
        candidates = web_by_url_and_source[norm_url]
        if len(candidates) > 1:
            duplicate_urls_resolved += 1

        # Select winning source_id by quality score
        ranked = sorted(
            candidates.items(),
            key=lambda kv: (_score_source_candidate(kv[1]), kv[0]),
            reverse=True,
        )
        winner_src_id, winner_pts = ranked[0]
        winner_score = _score_source_candidate(winner_pts)
        winner_pts_sorted = sorted(winner_pts, key=_sort_key_for_chunk)
        page_chunk_count = len(winner_pts_sorted)

        # Record superseded duplicate candidates in manifest
        for loser_src_id, loser_pts in ranked[1:]:
            for lpt in loser_pts:
                manifest_entries.append({
                    "old_point_id": str(lpt.id),
                    "new_point_id": None,
                    "source_url": norm_url,
                    "source_id": loser_src_id,
                    "status": "superseded_duplicate",
                    "winner_source_id": winner_src_id,
                })

        for page_idx, pt in enumerate(winner_pts_sorted):
            old_payload = dict(pt.payload or {})
            new_payload = dict(old_payload)
            new_payload["website_id"] = str(tenant_id)
            new_payload["source_url"] = norm_url
            new_payload["page_url"] = old_payload.get("page_url") or norm_url
            new_payload["chunk_id"] = page_idx
            new_payload["chunk_scheme"] = CHUNK_SCHEME_V2
            new_payload["page_chunk_count"] = page_chunk_count
            new_payload["migrated_from_point_id"] = str(pt.id)

            new_id = build_point_id(new_payload)
            if new_id in seen_new_ids:
                skipped.append({"old_point_id": str(pt.id), "reason": f"duplicate_new_id:{new_id}"})
                continue
            seen_new_ids.add(new_id)

            status = "planned_upsert"
            if new_id in existing_v2_points:
                ex_p = existing_v2_points[new_id].payload or {}
                if ex_p.get("source_url") == norm_url and ex_p.get("website_id") == str(tenant_id):
                    status = "already_migrated_verified"
                else:
                    skipped.append({"old_point_id": str(pt.id), "reason": "existing_v2_identity_mismatch"})
                    continue

            vec = getattr(pt, "vector", None)
            if vec is not None:
                planned_points.append(
                    models.PointStruct(id=new_id, vector=vec, payload=new_payload)
                )

            manifest_entries.append({
                "old_point_id": str(pt.id),
                "new_point_id": new_id,
                "source_url": norm_url,
                "source_id": winner_src_id,
                "page_chunk_index": page_idx,
                "page_chunk_count": page_chunk_count,
                "winner_score": list(winner_score),
                "status": status,
            })

    # 2. Uploaded documents (source_url is None)
    for src_id in sorted(docs_by_source.keys()):
        doc_pts_sorted = sorted(docs_by_source[src_id], key=_sort_key_for_chunk)
        doc_chunk_count = len(doc_pts_sorted)
        for idx, pt in enumerate(doc_pts_sorted):
            old_payload = dict(pt.payload or {})
            new_payload = dict(old_payload)
            new_payload["website_id"] = str(tenant_id)
            new_payload["source_url"] = ""
            new_payload["chunk_id"] = idx
            new_payload["chunk_scheme"] = CHUNK_SCHEME_V2
            new_payload["page_chunk_count"] = doc_chunk_count
            new_payload["migrated_from_point_id"] = str(pt.id)

            new_id = build_point_id(new_payload)
            if new_id in seen_new_ids:
                skipped.append({"old_point_id": str(pt.id), "reason": f"duplicate_doc_new_id:{new_id}"})
                continue
            seen_new_ids.add(new_id)

            vec = getattr(pt, "vector", None)
            if vec is not None:
                planned_points.append(
                    models.PointStruct(id=new_id, vector=vec, payload=new_payload)
                )

            manifest_entries.append({
                "old_point_id": str(pt.id),
                "new_point_id": new_id,
                "source_url": None,
                "source_id": src_id,
                "page_chunk_index": idx,
                "page_chunk_count": doc_chunk_count,
                "status": "planned_upsert_doc",
            })

    summary = {
        "tenant_id": str(tenant_id),
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "original_v1_point_count": len(v1_points),
        "existing_v2_point_count": len(existing_v2_points),
        "planned_v2_point_count": len(seen_new_ids),
        "unique_urls_migrated": len(web_by_url_and_source),
        "duplicate_urls_resolved": duplicate_urls_resolved,
        "uploaded_documents_migrated": len(docs_by_source),
        "skipped_count": len(skipped),
        "skipped": skipped,
    }
    return {
        "summary": summary,
        "planned_points": planned_points,
        "manifest_entries": manifest_entries,
    }


def execute_migration(
    client: QdrantClient,
    collection_name: str,
    planned_points: List[models.PointStruct],
    batch_size: int = 100,
) -> int:
    """Upsert planned v2 points in batches with wait=True. Never deletes or modifies v1 points."""
    total = 0
    for i in range(0, len(planned_points), batch_size):
        batch = planned_points[i : i + batch_size]
        client.upsert(collection_name=collection_name, points=batch, wait=True)
        total += len(batch)
    return total


def verify_migration(
    client: QdrantClient,
    collection_name: str,
    tenant_id: str,
    expected_v2_count: int,
    expected_dim: int,
) -> Dict[str, Any]:
    """Run Stage 2D post-migration verification checks."""
    pts = scroll_tenant_points(client, collection_name, tenant_id, with_vectors=True)
    v1_pts = [p for p in pts if (p.payload or {}).get("chunk_scheme") != CHUNK_SCHEME_V2]
    v2_pts = [p for p in pts if (p.payload or {}).get("chunk_scheme") == CHUNK_SCHEME_V2]

    v2_ids = [str(p.id) for p in v2_pts]
    unique_v2_ids = len(set(v2_ids))
    wrong_tenant = sum(1 for p in v2_pts if str((p.payload or {}).get("website_id")) != str(tenant_id))
    bad_dims = sum(
        1 for p in v2_pts
        if not isinstance(p.vector, list) or len(p.vector) != expected_dim
    )

    by_url: Dict[str, List[int]] = defaultdict(list)
    for p in v2_pts:
        url = (p.payload or {}).get("source_url") or ""
        if url:
            by_url[url].append(int((p.payload or {}).get("chunk_id", -1)))

    non_sequential_urls = []
    for url, idxs in by_url.items():
        if sorted(idxs) != list(range(len(idxs))):
            non_sequential_urls.append(url)

    return {
        "v1_points_preserved": len(v1_pts),
        "v2_points_found": len(v2_pts),
        "v2_count_matches_expected": len(v2_pts) == expected_v2_count,
        "no_duplicate_v2_ids": unique_v2_ids == len(v2_pts),
        "all_points_correct_tenant": wrong_tenant == 0,
        "all_vectors_expected_dim": bad_dims == 0,
        "all_urls_sequential_indexes": len(non_sequential_urls) == 0,
        "non_sequential_urls": non_sequential_urls[:10],
    }


def main():
    parser = argparse.ArgumentParser(description="Tenant-scoped Qdrant v1 -> page_local_v2 migration utility")
    parser.add_argument("--tenant-id", required=True, help="Internal website UUID to migrate")
    parser.add_argument("--execute", action="store_true", help="Execute actual v2 upsert writes (default is dry-run)")
    parser.add_argument("--verify", action="store_true", help="Run post-migration verification checks")
    parser.add_argument("--manifest-path", default="", help="Optional path to write JSON migration manifest")
    args = parser.parse_args()

    client = QdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key, timeout=30.0)
    col = settings.qdrant_collection

    # Dry-run does not need vectors; execute needs vectors to copy them cleanly
    need_vectors = bool(args.execute)
    points = scroll_tenant_points(client, col, args.tenant_id, with_vectors=need_vectors)
    plan = plan_migration(points, args.tenant_id)
    report: Dict[str, Any] = {
        "mode": "execute" if args.execute else "dry_run",
        "summary": plan["summary"],
    }

    if args.execute:
        written = execute_migration(client, col, plan["planned_points"])
        report["v2_points_written"] = written

    if args.verify or args.execute:
        report["verification"] = verify_migration(
            client,
            col,
            args.tenant_id,
            expected_v2_count=plan["summary"]["planned_v2_point_count"],
            expected_dim=settings.embedding_dim,
        )

    if args.manifest_path:
        os.makedirs(os.path.dirname(args.manifest_path) or ".", exist_ok=True)
        with open(args.manifest_path, "w", encoding="utf-8") as f:
            json.dump(
                {"summary": plan["summary"], "entries": plan["manifest_entries"]},
                f,
                indent=2,
            )
        report["manifest_path"] = args.manifest_path

    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
