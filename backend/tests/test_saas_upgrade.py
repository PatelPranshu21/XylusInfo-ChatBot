"""
Offline mocked unit tests for the SaaS Upgrade (Security, Customer Auth, Groq Quota & Rate-Limit Handling).
ZERO Groq API calls, ZERO network calls, ZERO database/Qdrant writes.
"""
import ast
import importlib.util
import os
import types
import unittest

_spec = importlib.util.spec_from_file_location("groq_usage", "backend/rag/groq_usage.py")
_gu = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_gu)

classify_groq_error = _gu.classify_groq_error
GroqQuotaState = _gu.GroqQuotaState
QUOTA_EXHAUSTED_MESSAGE = _gu.QUOTA_EXHAUSTED_MESSAGE
RESET_TIME_UNAVAILABLE_NOTICE = _gu.RESET_TIME_UNAVAILABLE_NOTICE


class FakeExc(Exception):
    def __init__(self, msg, status_code=None, headers=None):
        super().__init__(msg)
        self.status_code = status_code
        self.response = types.SimpleNamespace(status_code=status_code, headers=headers or {})


class TestSaaSUpgrade(unittest.TestCase):
    def test_01_ast_all_modified_and_new_files(self):
        files = [
            "backend/main.py",
            "backend/security/authentication.py",
            "backend/database/models.py",
            "backend/api/__init__.py",
            "backend/api/customers.py",
            "backend/rag/groq_usage.py",
        ]
        for path in files:
            with open(path, encoding="utf-8") as f:
                ast.parse(f.read())

    def test_02_usage_feature_removed_cleanly(self):
        self.assertFalse(os.path.exists("backend/api/usage.py"))
        with open("backend/main.py", encoding="utf-8") as f:
            self.assertNotIn("usage_router", f.read())
        with open("backend/database/models.py", encoding="utf-8") as f:
            models_src = f.read()
            self.assertNotIn("class AITokenUsage", models_src)
            self.assertIn("class Customer", models_src)
        with open("dashboard/src/api.js", encoding="utf-8") as f:
            self.assertNotIn("/api/usage", f.read())
        with open("dashboard/src/App.jsx", encoding="utf-8") as f:
            self.assertNotIn("AI Token Usage", f.read())

    def test_03_security_hardening_static_checks(self):
        with open("docker-compose.yml", encoding="utf-8") as f:
            dc = f.read()
        self.assertNotIn("BusinessDB@2026", dc)
        self.assertIn("${POSTGRES_PASSWORD", dc)

        with open("backend/security/authentication.py", encoding="utf-8") as f:
            auth = f.read()
        self.assertIn("hmac.compare_digest", auth)
        self.assertIn("pbkdf2_hmac", auth)

        with open("backend/main.py", encoding="utf-8") as f:
            main_src = f.read()
        self.assertIn("SELECT 1", main_src)
        self.assertIn("HTTP_503_SERVICE_UNAVAILABLE", main_src)
        self.assertIn("cors_allow_credentials = False", main_src)

    def test_04_groq_error_classification(self):
        exc_temp = FakeExc("Rate limit reached (RPM)", status_code=429, headers={"Retry-After": "12"})
        c_temp = classify_groq_error(exc_temp)
        self.assertEqual(c_temp.category, "temporary_rate_limit")
        self.assertEqual(c_temp.retry_after_seconds, 12.0)

        exc_quota = FakeExc("Rate limit reached for tokens per day (TPD)", status_code=429)
        c_quota = classify_groq_error(exc_quota)
        self.assertEqual(c_quota.category, "quota_exhausted")
        self.assertIn(QUOTA_EXHAUSTED_MESSAGE, c_quota.user_message)
        self.assertIn(RESET_TIME_UNAVAILABLE_NOTICE, c_quota.user_message)

        exc_quota_hdr = FakeExc(
            "Daily limit exceeded (RPD)",
            status_code=429,
            headers={"x-ratelimit-reset-requests": "45m12s"},
        )
        c_quota_hdr = classify_groq_error(exc_quota_hdr)
        self.assertEqual(c_quota_hdr.category, "quota_exhausted")
        self.assertIn("45m12s", c_quota_hdr.user_message)

        exc_auth = FakeExc("Invalid API Key", status_code=401)
        c_auth = classify_groq_error(exc_auth)
        self.assertEqual(c_auth.category, "auth_error")
        self.assertNotIn("quota", c_auth.user_message.lower())

        exc_500 = FakeExc("Internal server error", status_code=500)
        self.assertEqual(classify_groq_error(exc_500).category, "provider_error")

    def test_05_quota_state_circuit_breaker_and_recovery(self):
        state = GroqQuotaState()
        self.assertIsNone(state.check_blocked())
        c = classify_groq_error(FakeExc("tokens per day (TPD) exceeded", status_code=429))
        state.record_error(c)
        blocked = state.check_blocked()
        self.assertIsNotNone(blocked)
        self.assertEqual(blocked.category, "quota_exhausted")
        state.clear()
        self.assertIsNone(state.check_blocked())


if __name__ == "__main__":
    unittest.main(verbosity=2)
