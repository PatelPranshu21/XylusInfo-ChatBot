"""
Offline mocked unit tests for Automatic Weekly Website Content Sync (Phase 8).
ZERO real HTTP calls, ZERO Groq/LLM calls, ZERO DB/Qdrant writes.
"""
import ast
import hashlib
import importlib.util
import sys
import types
import unittest
from unittest.mock import MagicMock

# Lightweight stubs for host Python without full backend venv
if "qdrant_client" not in sys.modules:
    qc_mod = types.ModuleType("qdrant_client")
    http_mod = types.ModuleType("qdrant_client.http")
    models_mod = types.ModuleType("qdrant_client.http.models")
    exc_mod = types.ModuleType("qdrant_client.http.exceptions")

    class _BaseObj:
        def __init__(self, **kwargs):
            for k, v in kwargs.items():
                setattr(self, k, v)

    for cls_name in ("PointStruct", "Filter", "FieldCondition", "MatchValue", "Range", "FilterSelector", "VectorParams"):
        setattr(models_mod, cls_name, type(cls_name, (_BaseObj,), {}))
    models_mod.Distance = type("Distance", (), {"COSINE": "Cosine"})
    models_mod.PayloadSchemaType = type("PayloadSchemaType", (), {"KEYWORD": "keyword", "INTEGER": "integer"})
    qc_mod.QdrantClient = MagicMock
    http_mod.models = models_mod
    exc_mod.UnexpectedResponse = Exception
    sys.modules["qdrant_client"] = qc_mod
    sys.modules["qdrant_client.http"] = http_mod
    sys.modules["qdrant_client.http.models"] = models_mod
    sys.modules["qdrant_client.http.exceptions"] = exc_mod

if "backend.config" not in sys.modules:
    sys.modules.setdefault("backend", types.ModuleType("backend"))
    cfg_mod = types.ModuleType("backend.config")
    cfg_mod.settings = types.SimpleNamespace(
        qdrant_url="http://localhost:6333",
        qdrant_api_key=None,
        qdrant_collection="chatbot_documents",
        embedding_dim=384,
        qdrant_prefer_v2_websites="43f3a581-ba90-4e9a-90ba-0298c97bf95f",
        crawl_timeout_seconds=10,
        allow_local_crawl=False,
        crawl_request_delay=0.1,
        crawl_user_agent="test",
    )
    sys.modules["backend.config"] = cfg_mod

# Load qdrant.py directly
_qspec = importlib.util.spec_from_file_location("qdrant_sync_test", "backend/database/qdrant.py")
_qmod = importlib.util.module_from_spec(_qspec)
_qspec.loader.exec_module(_qmod)

# Stub sqlalchemy & backend modules needed to import sync_manager pure functions
for mod_name in ("sqlalchemy", "sqlalchemy.orm", "backend.database", "backend.database.models", "backend.database.postgres", "backend.database.qdrant", "backend.ingestion", "backend.ingestion.crawl_manager"):
    if mod_name not in sys.modules:
        sys.modules[mod_name] = types.ModuleType(mod_name)
sys.modules["sqlalchemy.orm"].Session = object
sys.modules["backend.database.models"].CrawlJob = MagicMock()
sys.modules["backend.database.models"].Website = MagicMock()
sys.modules["backend.database.models"].WebsitePage = MagicMock()
sys.modules["backend.database.postgres"].get_sync_db = MagicMock()
sys.modules["backend.database.qdrant"].CHUNK_SCHEME_V2 = _qmod.CHUNK_SCHEME_V2
sys.modules["backend.database.qdrant"].normalize_chunk_url = _qmod.normalize_chunk_url
sys.modules["backend.database.qdrant"].qdrant_service = MagicMock()
sys.modules["backend.ingestion.crawl_manager"]._crawl_executor = MagicMock()

_sspec = importlib.util.spec_from_file_location("sync_manager_under_test", "backend/ingestion/sync_manager.py")
_smod = importlib.util.module_from_spec(_sspec)
_sspec.loader.exec_module(_smod)

evaluate_page_sync_action = _smod.evaluate_page_sync_action
apply_page_sync_result = _smod.apply_page_sync_result
compute_page_hash = _smod.compute_page_hash
WEEKLY_INTERVAL_HOURS = _smod.WEEKLY_INTERVAL_HOURS


class TestAutoWeeklySync(unittest.TestCase):
    def test_01_ast_all_auto_sync_files(self):
        for path in [
            "backend/database/models.py",
            "backend/database/qdrant.py",
            "backend/ingestion/sync_manager.py",
            "backend/main.py",
            "backend/api/customers.py",
            "backend/database/migrations/versions/20261203_01_add_website_auto_sync.py",
        ]:
            with open(path, encoding="utf-8") as f:
                ast.parse(f.read())

    def test_02_weekly_interval_is_168_hours(self):
        self.assertEqual(WEEKLY_INTERVAL_HOURS, 168)

    def test_03_unchanged_page_skips_embedding_and_upsert(self):
        txt = "WP Event Aggregator setup instructions for WordPress."
        h = compute_page_hash(txt)
        action, new_h, c404 = evaluate_page_sync_action(200, txt, existing_hash=h, consecutive_404_count=0)
        self.assertEqual(action, "unchanged")
        self.assertEqual(new_h, h)
        self.assertEqual(c404, 0)

        qsvc = MagicMock()
        res = apply_page_sync_result("tenant-1", "https://xylusthemes.com/docs/wpea/", action, [], qdrant_svc=qsvc)
        self.assertEqual(res["qdrant_written"], 0)
        qsvc.upsert_chunks.assert_not_called()
        qsvc.delete_page_chunks.assert_not_called()

    def test_04_new_and_modified_pages_trigger_upsert(self):
        a_new, h_new, _ = evaluate_page_sync_action(200, "Brand new plugin guide content here.", existing_hash=None)
        self.assertEqual(a_new, "new")
        self.assertIsNotNone(h_new)

        a_upd, h_upd, _ = evaluate_page_sync_action(200, "Updated plugin guide content here.", existing_hash=h_new)
        self.assertEqual(a_upd, "update")
        self.assertNotEqual(h_upd, h_new)

        qsvc = MagicMock()
        qsvc.upsert_chunks.return_value = 2
        res = apply_page_sync_result("tenant-1", "https://xylusthemes.com/docs/wpea/", "update", [{"id": 1}, {"id": 2}], qdrant_svc=qsvc)
        self.assertEqual(res["qdrant_written"], 2)
        qsvc.upsert_chunks.assert_called_once()
        qsvc.delete_page_chunks.assert_not_called()

    def test_05_first_404_does_not_delete_second_404_confirms_delete(self):
        # 1st 404 -> delete_pending, NO Qdrant deletion
        a1, _, c1 = evaluate_page_sync_action(404, "", existing_hash="abc", consecutive_404_count=0)
        self.assertEqual(a1, "delete_pending")
        self.assertEqual(c1, 1)
        qsvc = MagicMock()
        apply_page_sync_result("tenant-1", "https://xylusthemes.com/old-page/", a1, qdrant_svc=qsvc)
        qsvc.delete_page_chunks.assert_not_called()

        # 2nd consecutive 404 -> delete_confirmed, deletes ONLY that page
        a2, _, c2 = evaluate_page_sync_action(404, "", existing_hash="abc", consecutive_404_count=1)
        self.assertEqual(a2, "delete_confirmed")
        self.assertEqual(c2, 2)
        qsvc.delete_page_chunks.return_value = True
        res = apply_page_sync_result("tenant-1", "https://xylusthemes.com/old-page/", a2, qdrant_svc=qsvc)
        self.assertTrue(res["qdrant_deleted"])
        qsvc.delete_page_chunks.assert_called_once_with("tenant-1", "https://xylusthemes.com/old-page")

    def test_06_500_network_error_robots_and_empty_never_delete(self):
        for kwargs in [
            {"http_status": 500, "cleaned_text": "", "existing_hash": "abc", "consecutive_404_count": 1},
            {"http_status": 503, "cleaned_text": "", "existing_hash": "abc", "consecutive_404_count": 1},
            {"http_status": None, "cleaned_text": None, "existing_hash": "abc", "network_error": "Timeout"},
            {"http_status": 200, "cleaned_text": "short", "existing_hash": "abc"},
            {"http_status": 200, "cleaned_text": "Valid content here", "existing_hash": "abc", "robots_blocked": True},
        ]:
            action, _, _ = evaluate_page_sync_action(**kwargs)
            self.assertEqual(action, "error_preserve")

    def test_07_delete_page_chunks_is_strictly_tenant_and_v2_scoped(self):
        svc = _qmod.QdrantService.__new__(_qmod.QdrantService)
        svc.client = MagicMock()
        svc.collection_name = "chatbot_documents"
        ok = svc.delete_page_chunks("43f3a581-ba90-4e9a-90ba-0298c97bf95f", "https://docs.xylusthemes.com/docs/deleted-page/")
        self.assertTrue(ok)
        svc.client.delete.assert_called_once()
        must = svc.client.delete.call_args.kwargs["points_selector"].filter.must
        keys = {c.key: c.match.value for c in must}
        self.assertEqual(keys["website_id"], "43f3a581-ba90-4e9a-90ba-0298c97bf95f")
        self.assertEqual(keys["source_url"], "https://docs.xylusthemes.com/docs/deleted-page")
        self.assertEqual(keys["chunk_scheme"], "page_local_v2")


if __name__ == "__main__":
    unittest.main(verbosity=2)
