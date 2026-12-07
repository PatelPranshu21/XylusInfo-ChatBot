"""
Offline unit tests for Customer Email Provider Allowlist (Backend & Frontend).
ZERO Groq/LLM calls, ZERO DB/Qdrant writes, ZERO network calls.
"""
import ast
import importlib.util
import sys
import types
import unittest

# Stub fastapi & backend.config if running on host Python without backend venv
if "fastapi" not in sys.modules:
    fa = types.ModuleType("fastapi")
    class HTTPException(Exception):
        def __init__(self, status_code, detail=""):
            super().__init__(detail)
            self.status_code = status_code
            self.detail = detail
    class _Status:
        HTTP_400_BAD_REQUEST = 400
        HTTP_413_REQUEST_ENTITY_TOO_LARGE = 413
    fa.HTTPException = HTTPException
    fa.status = _Status
    sys.modules["fastapi"] = fa

if "backend.config" not in sys.modules:
    sys.modules.setdefault("backend", types.ModuleType("backend"))
    cfg = types.ModuleType("backend.config")
    cfg.settings = types.SimpleNamespace(
        max_upload_size_mb=15,
        allowed_customer_email_domains="gmail.com,yahoo.com,yahoo.in,hotmail.com,hotmail.co.uk",
        qdrant_url="http://localhost:6333",
        qdrant_api_key=None,
        qdrant_collection="chatbot_documents",
        embedding_dim=384,
        qdrant_prefer_v2_websites="",
        crawl_timeout_seconds=10,
        allow_local_crawl=False,
        crawl_request_delay=0.1,
        crawl_user_agent="test",
    )
    sys.modules["backend.config"] = cfg

_spec = importlib.util.spec_from_file_location("validation_under_test", "backend/security/validation.py")
_vmod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_vmod)

validate_customer_email = _vmod.validate_customer_email
UNSUPPORTED_EMAIL_PROVIDER_MSG = _vmod.UNSUPPORTED_EMAIL_PROVIDER_MSG
HTTPException = sys.modules["fastapi"].HTTPException


class TestEmailProviderAllowlist(unittest.TestCase):
    def test_01_ast_modified_backend_files(self):
        for path in ("backend/config.py", "backend/security/validation.py", "backend/api/widget.py"):
            with open(path, encoding="utf-8") as f:
                ast.parse(f.read())

    def test_02_all_five_allowed_domains_accepted_and_normalized(self):
        cases = [
            ("  Alice@GMAIL.COM  ", "alice@gmail.com"),
            ("bob.smith@Yahoo.Com", "bob.smith@yahoo.com"),
            ("priya_99@YAHOO.IN", "priya_99@yahoo.in"),
            ("john+tag@Hotmail.com", "john+tag@hotmail.com"),
            ("uk.user@HOTMAIL.CO.UK", "uk.user@hotmail.co.uk"),
        ]
        for raw, expected in cases:
            self.assertEqual(validate_customer_email(raw), expected)

    def test_03_unsupported_domains_rejected_with_http_400(self):
        for bad in (
            "user@test.com",
            "user@TEST.COM",
            "user@outlook.com",
            "user@mail.gmail.com",
            "user@proton.me",
            "user@company.io",
        ):
            with self.assertRaises(HTTPException) as ctx:
                validate_customer_email(bad)
            self.assertEqual(ctx.exception.status_code, 400)
            self.assertEqual(ctx.exception.detail, UNSUPPORTED_EMAIL_PROVIDER_MSG)

    def test_04_invalid_or_incomplete_formats_rejected_with_http_400(self):
        for invalid in ("", "   ", "notanemail", "user@", "@gmail.com", "a..b@gmail.com", "user@gmail", ".a@gmail.com"):
            with self.assertRaises(HTTPException) as ctx:
                validate_customer_email(invalid)
            self.assertEqual(ctx.exception.status_code, 400)

    def test_05_backend_widget_session_enforces_allowlist(self):
        with open("backend/api/widget.py", encoding="utf-8") as f:
            src = f.read()
        self.assertIn("validate_customer_email(payload.email)", src)
        # Ensure validation happens before Visitor creation
        self.assertLess(src.index("validate_customer_email(payload.email)"), src.index("Visitor("))

    def test_06_frontend_enforces_allowlist_and_message(self):
        for path in ("dashboard/src/App.jsx", "widget/widget.js"):
            with open(path, encoding="utf-8") as f:
                src = f.read()
            self.assertIn("Please use a Gmail, Yahoo, or Hotmail email address.", src)
            for dom in ("gmail.com", "yahoo.com", "yahoo.in", "hotmail.com", "hotmail.co.uk"):
                self.assertIn(dom, src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
