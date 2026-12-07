"""
Offline mocked integration tests for Groq Quota & Rate-Limit Handling (token usage removed).
ZERO real Groq API calls, ZERO DB/Qdrant writes, ZERO network calls.
"""
import ast
import importlib.util
import threading
import types
import unittest
from concurrent.futures import ThreadPoolExecutor

_spec = importlib.util.spec_from_file_location("groq_usage", "backend/rag/groq_usage.py")
_gu = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_gu)

classify_groq_error = _gu.classify_groq_error
QUOTA_EXHAUSTED_MESSAGE = _gu.QUOTA_EXHAUSTED_MESSAGE


class TestGroqQuotaIntegration(unittest.TestCase):
    def test_01_ast_all_integrated_files(self):
        for path in [
            "backend/rag/chain.py",
            "backend/graph/state.py",
            "backend/graph/nodes.py",
            "backend/api/chat.py",
            "backend/rag/groq_usage.py",
        ]:
            with open(path, encoding="utf-8") as f:
                ast.parse(f.read())

    def test_02_chain_py_quota_wiring_and_no_token_tracking(self):
        with open("backend/rag/chain.py", encoding="utf-8") as f:
            src = f.read()
        self.assertIn("groq_quota_state.check_blocked()", src)
        self.assertIn("classify_groq_error(e)", src)
        self.assertIn("groq_quota_state.record_error(classification)", src)
        self.assertIn("def generate_answer_with_metadata(", src)
        self.assertNotIn("extract_groq_usage", src)
        self.assertNotIn("self._last_usage", src)

    def test_03_graph_state_and_nodes_error_propagation(self):
        with open("backend/graph/state.py", encoding="utf-8") as f:
            state_src = f.read()
        self.assertIn("llm_error_code", state_src)
        self.assertIn("llm_error_message", state_src)
        self.assertNotIn("token_usage", state_src)

        with open("backend/graph/nodes.py", encoding="utf-8") as f:
            nodes_src = f.read()
        self.assertIn("groq_rag_service.generate_answer_with_metadata(", nodes_src)
        self.assertIn('"llm_error_code"', nodes_src)
        self.assertNotIn('"token_usage"', nodes_src)

    def test_04_chat_api_error_code_preserved_and_usage_removed(self):
        with open("backend/api/chat.py", encoding="utf-8") as f:
            chat_src = f.read()
        self.assertIn("error_code: Optional[str] = None", chat_src)
        self.assertIn("error_code=llm_error_code", chat_src)
        self.assertNotIn("persist_token_usage", chat_src)

    def test_05_widget_js_quota_and_rate_limit_handling_preserved(self):
        with open("widget/widget.js", encoding="utf-8") as f:
            w_src = f.read()
        self.assertIn('data.error_code === "quota_exhausted"', w_src)
        self.assertIn('data.error_code === "temporary_rate_limit"', w_src)
        self.assertIn("state.quotaBlockedUntil", w_src)
        self.assertIn(QUOTA_EXHAUSTED_MESSAGE, w_src)

    def test_06_overlapping_concurrent_error_classification_isolated(self):
        barrier = threading.Barrier(2, timeout=5.0)

        def run_classify(msg, code):
            barrier.wait()
            exc = types.SimpleNamespace(status_code=code, response=None)
            class _E(Exception):
                status_code = code
            return classify_groq_error(_E(msg)).category

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(run_classify, "tokens per day (TPD) exceeded", 429)
            f2 = pool.submit(run_classify, "Rate limit reached (RPM)", 429)
            self.assertEqual(f1.result(timeout=5.0), "quota_exhausted")
            self.assertEqual(f2.result(timeout=5.0), "temporary_rate_limit")


if __name__ == "__main__":
    unittest.main(verbosity=2)
