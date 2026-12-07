import logging
import uuid
from typing import List, Dict, Any, Optional, Tuple
from urllib.parse import urlparse, urlunparse
from qdrant_client import QdrantClient
from qdrant_client.http import models
from qdrant_client.http.exceptions import UnexpectedResponse
from backend.config import settings

logger = logging.getLogger(__name__)

CHUNK_SCHEME_V2 = "page_local_v2"


def normalize_chunk_url(url: Optional[str]) -> str:
    """Consistently normalize a URL for deterministic v2 Qdrant point IDs."""
    if not url or not isinstance(url, str):
        return ""
    raw = url.strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    scheme = (parsed.scheme or "https").lower()
    host = (parsed.hostname or "").lower()
    if not host:
        return raw.rstrip("/")
    port = parsed.port
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{host}:{port}"
    else:
        netloc = host
    path = parsed.path or ""
    if path != "/":
        path = path.rstrip("/")
    else:
        path = ""
    return urlunparse((scheme, netloc, path, "", parsed.query, ""))


def build_point_id(chunk: Dict[str, Any]) -> str:
    """
    Build a deterministic UUIDv5 point ID under the page_local_v2 scheme:
      - Website pages:       v2:{website_id}:{normalized_source_url}:{page_chunk_index}
      - Uploaded documents:  v2:{website_id}:doc:{source_id}:{chunk_id}
    """
    website_id = str(chunk["website_id"])
    chunk_id = chunk.get("chunk_id", 0)
    norm_url = normalize_chunk_url(chunk.get("source_url"))
    if norm_url:
        point_seed = f"v2:{website_id}:{norm_url}:{chunk_id}"
    else:
        source_id = str(chunk["source_id"])
        point_seed = f"v2:{website_id}:doc:{source_id}:{chunk_id}"
    return str(uuid.uuid5(uuid.NAMESPACE_URL, point_seed))


class QdrantService:
    def __init__(self):
        self.client = QdrantClient(
            url=settings.qdrant_url,
            api_key=settings.qdrant_api_key,
            timeout=15.0,
        )
        self.collection_name = settings.qdrant_collection
        self.vector_dim = settings.embedding_dim

    def init_collection(self) -> None:
        """Initialize the single shared Qdrant collection and ensure tenant payload indexes."""
        try:
            collections_response = self.client.get_collections()
            existing_names = [col.name for col in collections_response.collections]

            if self.collection_name not in existing_names:
                logger.info(f"Creating Qdrant collection '{self.collection_name}' with dim {self.vector_dim}...")
                self.client.create_collection(
                    collection_name=self.collection_name,
                    vectors_config=models.VectorParams(
                        size=self.vector_dim,
                        distance=models.Distance.COSINE,
                    ),
                )
                logger.info(f"Collection '{self.collection_name}' created.")
            else:
                logger.info(f"Qdrant collection '{self.collection_name}' already exists.")

            # Create payload indexes only if not already present
            existing_schema = {}
            try:
                col_info = self.client.get_collection(collection_name=self.collection_name)
                existing_schema = getattr(col_info, "payload_schema", None) or {}
            except Exception as e:
                logger.debug(f"Could not inspect existing payload schema: {e}")

            required_indexes = [
                ("website_id", models.PayloadSchemaType.KEYWORD),
                ("source_id", models.PayloadSchemaType.KEYWORD),
                ("source_url", models.PayloadSchemaType.KEYWORD),
                ("chunk_scheme", models.PayloadSchemaType.KEYWORD),
                ("chunk_id", models.PayloadSchemaType.INTEGER),
            ]
            for field_name, field_schema in required_indexes:
                if field_name in existing_schema:
                    continue
                try:
                    self.client.create_payload_index(
                        collection_name=self.collection_name,
                        field_name=field_name,
                        field_schema=field_schema,
                    )
                    logger.info(f"Payload index on '{field_name}' ensured.")
                except Exception as e:
                    logger.debug(f"Payload index on '{field_name}' note: {e}")

        except Exception as e:
            logger.error(f"Failed to initialize Qdrant collection: {e}")
            raise

    def upsert_chunks(self, chunks: List[Dict[str, Any]]) -> int:
        """
        Upsert a list of embedded text chunks into Qdrant.
        Each chunk item must contain:
          - vector: List[float]
          - website_id: str (UUID)
          - source_id: str (UUID)
          - text: str
          - document_name: str
          - source_type: str
          - source_url: Optional[str]
          - chunk_id: int/str
          - page_number: Optional[int]
        """
        if not chunks:
            return 0

        points = []
        # Track non-empty website pages upserted in this call for post-upsert tail cleanup
        page_chunk_counts: Dict[Tuple[str, str], int] = {}

        for chunk in chunks:
            website_id = str(chunk["website_id"])
            raw_source_url = chunk.get("source_url")
            norm_url = normalize_chunk_url(raw_source_url) if raw_source_url else ""
            chunk_id = chunk.get("chunk_id", 0)
            chunk_scheme = chunk.get("chunk_scheme") or CHUNK_SCHEME_V2
            page_chunk_count = chunk.get("page_chunk_count")
            point_id = build_point_id(chunk)

            if norm_url and chunk_scheme == CHUNK_SCHEME_V2:
                key = (website_id, norm_url)
                derived_count = (
                    int(page_chunk_count)
                    if page_chunk_count is not None
                    else (int(chunk_id) + 1 if isinstance(chunk_id, int) else 0)
                )
                if derived_count > page_chunk_counts.get(key, 0):
                    page_chunk_counts[key] = derived_count

            payload = {
                "website_id": website_id,
                "source_id": str(chunk["source_id"]),
                "text": chunk.get("text") or chunk.get("content", ""),
                "content": chunk.get("content") or chunk.get("text", ""),
                "document_name": chunk.get("document_name") or chunk.get("page_title", ""),
                "page_title": chunk.get("page_title") or chunk.get("document_name", ""),
                "source_type": chunk.get("source_type", "website"),
                "source_url": norm_url,
                "route_path": chunk.get("route_path", ""),
                "chunk_id": chunk_id,
                "chunk_scheme": chunk_scheme,
                "page_chunk_count": page_chunk_count,
                "page_number": chunk.get("page_number"),
                "created_at": chunk.get("created_at"),
                "plugin_name": chunk.get("plugin_name", ""),
                "plugin_url": chunk.get("plugin_url", ""),
                "page_url": chunk.get("page_url") or norm_url,
                "content_type": chunk.get("content_type", "page"),
                "feature_name": chunk.get("feature_name", ""),
                "topic": chunk.get("topic", ""),
                "source_title": chunk.get("source_title") or chunk.get("document_name", ""),
                "youtube_videos": chunk.get("youtube_videos") or [],
                "doc_images": chunk.get("doc_images") or [],
                "content_hash": chunk.get("content_hash", ""),
                "crawled_at": chunk.get("crawled_at"),
            }
            points.append(
                models.PointStruct(
                    id=point_id,
                    vector=chunk["vector"],
                    payload=payload,
                )
            )

        # Batch upsert points (wait=True ensures durability before any tail cleanup)
        batch_size = 100
        for i in range(0, len(points), batch_size):
            batch = points[i : i + batch_size]
            self.client.upsert(
                collection_name=self.collection_name,
                points=batch,
                wait=True,
            )

        # Only after all upserts succeed with wait=True, remove obsolete v2 tail chunks
        for (w_id, norm_url), valid_count in page_chunk_counts.items():
            if valid_count > 0:
                self.cleanup_obsolete_v2_tail_chunks(
                    website_id=w_id,
                    source_url=norm_url,
                    page_chunk_count=valid_count,
                )

        logger.info(f"Successfully upserted {len(points)} points into Qdrant.")
        return len(points)

    def cleanup_obsolete_v2_tail_chunks(
        self,
        website_id: str,
        source_url: str,
        page_chunk_count: int,
    ) -> None:
        """
        Safely remove obsolete v2 tail chunks (chunk_id >= page_chunk_count) for a
        specific tenant and normalized source_url after a successful non-empty upsert.
        Never touches legacy v1 points (requires chunk_scheme == 'page_local_v2').
        """
        norm_url = normalize_chunk_url(source_url)
        if not norm_url or not website_id or page_chunk_count <= 0:
            return

        tail_filter = models.Filter(
            must=[
                models.FieldCondition(
                    key="website_id",
                    match=models.MatchValue(value=str(website_id)),
                ),
                models.FieldCondition(
                    key="source_url",
                    match=models.MatchValue(value=norm_url),
                ),
                models.FieldCondition(
                    key="chunk_scheme",
                    match=models.MatchValue(value=CHUNK_SCHEME_V2),
                ),
                models.FieldCondition(
                    key="chunk_id",
                    range=models.Range(gte=page_chunk_count),
                ),
            ]
        )
        self.client.delete(
            collection_name=self.collection_name,
            points_selector=models.FilterSelector(filter=tail_filter),
            wait=True,
        )
        logger.debug(
            f"Cleaned obsolete v2 tail chunks (chunk_id >= {page_chunk_count}) "
            f"for website={website_id}, url={norm_url}"
        )

    def delete_page_chunks(self, website_id: str, source_url: str) -> bool:
        """
        Safely delete all page_local_v2 chunks belonging to a single confirmed-deleted
        page for a specific tenant. Never affects other pages or other tenants.
        """
        norm_url = normalize_chunk_url(source_url)
        if not website_id or not str(website_id).strip() or not norm_url:
            return False

        page_filter = models.Filter(
            must=[
                models.FieldCondition(
                    key="website_id",
                    match=models.MatchValue(value=str(website_id)),
                ),
                models.FieldCondition(
                    key="source_url",
                    match=models.MatchValue(value=norm_url),
                ),
                models.FieldCondition(
                    key="chunk_scheme",
                    match=models.MatchValue(value=CHUNK_SCHEME_V2),
                ),
            ]
        )
        self.client.delete(
            collection_name=self.collection_name,
            points_selector=models.FilterSelector(filter=page_filter),
            wait=True,
        )
        logger.info(f"Deleted page_local_v2 chunks for confirmed-deleted page website={website_id}, url={norm_url}")
        return True

    @staticmethod
    def _should_prefer_v2(website_id: str) -> bool:
        """Check whether v2-only retrieval is enabled for the given tenant."""
        raw = getattr(settings, "qdrant_prefer_v2_websites", "") or ""
        tokens = [t.strip() for t in raw.split(",") if t.strip()]
        if not tokens:
            return False
        if "*" in tokens:
            return True
        return str(website_id) in tokens

    def delete_chunks_by_source(self, website_id: str, source_id: str) -> None:
        """Delete all indexed chunks for a given website tenant and source ID (G14)."""
        try:
            tenant_filter = models.Filter(
                must=[
                    models.FieldCondition(
                        key="website_id",
                        match=models.MatchValue(value=str(website_id)),
                    ),
                    models.FieldCondition(
                        key="source_id",
                        match=models.MatchValue(value=str(source_id)),
                    ),
                ]
            )
            self.client.delete(
                collection_name=self.collection_name,
                points_selector=models.FilterSelector(filter=tenant_filter),
                wait=True,
            )
            logger.info(f"Deleted stale chunks for source {source_id} under website {website_id}.")
        except Exception as e:
            logger.debug(f"Source chunk deletion note: {e}")

    def search_chunks(
        self,
        website_id: str,
        query_vector: List[float],
        top_k: int = 4,
        score_threshold: Optional[float] = 0.15,
        prefer_v2: Optional[bool] = None,
    ) -> List[Dict[str, Any]]:
        """
        Retrieve chunks matching query_vector strictly filtered by website_id.
        Applies a mandatory server-side tenant filter.
        When prefer_v2 is True (or enabled for this tenant via QDRANT_PREFER_V2_WEBSITES),
        restricts results to chunk_scheme='page_local_v2' to avoid v1/v2 duplicates.
        """
        use_v2_only = prefer_v2 if prefer_v2 is not None else self._should_prefer_v2(website_id)
        must_conditions = [
            models.FieldCondition(
                key="website_id",
                match=models.MatchValue(value=str(website_id)),
            )
        ]
        if use_v2_only:
            must_conditions.append(
                models.FieldCondition(
                    key="chunk_scheme",
                    match=models.MatchValue(value=CHUNK_SCHEME_V2),
                )
            )
        tenant_filter = models.Filter(must=must_conditions)

        try:
            if hasattr(self.client, "query_points"):
                response = self.client.query_points(
                    collection_name=self.collection_name,
                    query=query_vector,
                    query_filter=tenant_filter,
                    limit=top_k,
                    score_threshold=score_threshold,
                    with_payload=True,
                )
                scored_points = response.points
            elif hasattr(self.client, "search_points"):
                response = self.client.search_points(
                    collection_name=self.collection_name,
                    query=query_vector,
                    query_filter=tenant_filter,
                    limit=top_k,
                    score_threshold=score_threshold,
                    with_payload=True,
                )
                scored_points = response.points
            else:
                scored_points = self.client.search(
                    collection_name=self.collection_name,
                    query_vector=query_vector,
                    query_filter=tenant_filter,
                    limit=top_k,
                    score_threshold=score_threshold,
                    with_payload=True,
                )
        except Exception as e:
            logger.warning(f"search_chunks query failed: {e}")
            scored_points = []

        results = []
        for pt in scored_points:
            payload = pt.payload or {}
            txt = payload.get("text") or payload.get("content", "")
            doc_n = payload.get("document_name") or payload.get("page_title", "")
            results.append(
                {
                    "id": pt.id,
                    "score": pt.score,
                    "text": txt,
                    "content": txt,
                    "document_name": doc_n,
                    "page_title": doc_n,
                    "source_type": payload.get("source_type", ""),
                    "source_url": payload.get("source_url", ""),
                    "plugin_name": payload.get("plugin_name", ""),
                    "plugin_url": payload.get("plugin_url", ""),
                    "page_url": payload.get("page_url") or payload.get("source_url", ""),
                    "content_type": payload.get("content_type", ""),
                    "feature_name": payload.get("feature_name", ""),
                    "topic": payload.get("topic", ""),
                    "source_title": payload.get("source_title") or doc_n,
                    "youtube_videos": payload.get("youtube_videos") or [],
                    "doc_images": payload.get("doc_images") or [],
                    "content_hash": payload.get("content_hash", ""),
                    "crawled_at": payload.get("crawled_at"),
                    "page_number": payload.get("page_number"),
                    "source_id": payload.get("source_id"),
                    "website_id": payload.get("website_id"),
                    "chunk_scheme": payload.get("chunk_scheme", ""),
                    "page_chunk_count": payload.get("page_chunk_count"),
                }
            )

        return results

    def delete_source_chunks(self, website_id: str, source_id: str) -> None:
        """Delete all chunks belonging to a specific source of a website."""
        tenant_and_source_filter = models.Filter(
            must=[
                models.FieldCondition(
                    key="website_id",
                    match=models.MatchValue(value=str(website_id)),
                ),
                models.FieldCondition(
                    key="source_id",
                    match=models.MatchValue(value=str(source_id)),
                ),
            ]
        )
        self.client.delete(
            collection_name=self.collection_name,
            points_selector=models.FilterSelector(filter=tenant_and_source_filter),
            wait=True,
        )
        logger.info(f"Deleted Qdrant vectors for source {source_id} under website {website_id}.")

    def delete_website_chunks(self, website_id: str) -> None:
        """Delete all vectors for an entire website."""
        tenant_filter = models.Filter(
            must=[
                models.FieldCondition(
                    key="website_id",
                    match=models.MatchValue(value=str(website_id)),
                )
            ]
        )
        self.client.delete(
            collection_name=self.collection_name,
            points_selector=models.FilterSelector(filter=tenant_filter),
            wait=True,
        )
        logger.info(f"Deleted all Qdrant vectors for website {website_id}.")

    def count_website_chunks(self, website_id: str) -> int:
        """Count total vectors stored for a website."""
        tenant_filter = models.Filter(
            must=[
                models.FieldCondition(
                    key="website_id",
                    match=models.MatchValue(value=str(website_id)),
                )
            ]
        )
        count_res = self.client.count(
            collection_name=self.collection_name,
            count_filter=tenant_filter,
            exact=True,
        )
        return count_res.count


qdrant_service = QdrantService()
