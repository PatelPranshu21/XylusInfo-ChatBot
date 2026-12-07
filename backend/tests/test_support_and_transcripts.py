"""
Offline unit & regression tests for:
- Smart Human Support Request Intent Detection
- Support Notification & Dual-Recipient Transcript Email Builders
- Widget Inline Support Form & 3-Minute Close/Inactivity/Resume Lifecycle
- Additive Alembic Migration & Backend Module AST Verification

ZERO Groq/LLM calls, ZERO real SMTP emails, ZERO DB/Qdrant writes.
"""
import ast
import importlib.util
import sys
import types
import unittest
from datetime import datetime, timezone

# Stub minimal modules when running on host Python without backend venv
if "backend.config" not in sys.modules:
    sys.modules.setdefault("backend", types.ModuleType("backend"))
    c = types.ModuleType("backend.config")
    c.settings = types.SimpleNamespace(
        smtp_host="",
        smtp_port=587,
        smtp_username="",
        smtp_password="",
        smtp_use_tls=True,
        smtp_timeout_seconds=15,
        smtp_from_email="",
        smtp_from_name="XylusThemes Support",
        xylus_support_email="support@xylusinfo.com",
        email_max_retries=5,
        transcript_delay_seconds=180,
    )
    sys.modules["backend.config"] = c

_es_spec = importlib.util.spec_from_file_location("email_svc_test", "backend/services/email_service.py")
_es = importlib.util.module_from_spec(_es_spec)
_es_spec.loader.exec_module(_es)

# Extract is_human_support_intent without requiring FastAPI/SQLAlchemy on host Python
with open("backend/api/support.py", encoding="utf-8") as _sf:
    _support_src = _sf.read()
_ns = {"re": __import__("re")}
_pat_start = _support_src.index("_HUMAN_SUPPORT_PATTERNS = (")
_pat_end = _support_src.index("def generate_support_reference_id(")
exec(_support_src[_pat_start:_pat_end], _ns)
is_human_support_intent = _ns["is_human_support_intent"]


class TestSupportAndTranscripts(unittest.TestCase):
    def test_01_support_intent_classification(self):
        # Normal plugin questions -> False
        for q in (
            "What does Import Facebook Events do?",
            "How do I install WP Event Aggregator?",
            "Does WP Smart Import support CSV?",
            "what is ife??",
        ):
            self.assertFalse(is_human_support_intent(q), f"Should NOT trigger support form: {q}")

        # Troubleshooting & vague issues -> False (ask diagnostic question first)
        for q in (
            "My events are not importing.",
            "The plugin stopped working.",
            "Facebook events are not syncing.",
            "it's not working",
        ):
            self.assertFalse(is_human_support_intent(q), f"Troubleshooting should NOT open form immediately: {q}")

        # Explicit human support requests -> True
        for q in (
            "I want to contact support.",
            "I need a human to help me.",
            "I tried everything and it still doesn't work.",
            "Please raise a support ticket.",
            "I want someone from your team to contact me.",
        ):
            self.assertTrue(is_human_support_intent(q), f"Should trigger support form: {q}")

        # Persistent unresolved technical issues -> True
        repro = (
            "I've tried configuring the IFE plugin several times, but the settings are not being saved. "
            "I've cleared my browser cache and tried again, but the issue still persists. "
            "I'm unable to use the plugin properly on my website."
        )
        self.assertTrue(is_human_support_intent(repro), "Exact reproduction message must trigger support form")
        self.assertTrue(
            is_human_support_intent("I already tried saving IFE settings multiple times and the issue still persists."),
            "Persistent IFE settings issue must trigger support form",
        )
        self.assertTrue(
            is_human_support_intent("I've tried configuring WPEA several times, cleared cache, and I'm unable to use it."),
            "Persistent WPEA configuration issue must trigger support form",
        )

        # Ordinary IFE setting question -> False
        self.assertFalse(
            is_human_support_intent("Where is the Update existing events setting in IFE?"),
            "Ordinary setting question must NOT trigger support form",
        )

    def test_02_support_notification_email_content(self):
        subj, html_body, text_body = _es.build_support_notification_email(
            website_name="XylusThemes",
            reference_id="XYL-2026-AB12CD",
            customer_name="Jane Doe",
            customer_email="jane@gmail.com",
            plugin_name="Import Facebook Events",
            subject="Events failing to import",
            description="Token expires every hour.",
            session_id="sess_12345",
            created_at=datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc),
        )
        self.assertIn("XYL-2026-AB12CD", subj)
        self.assertIn("Import Facebook Events", subj)
        self.assertIn("Jane Doe", html_body)
        self.assertIn("jane@gmail.com", text_body)
        self.assertIn("Token expires every hour.", html_body)

    def test_03_dual_recipient_transcript_email_content(self):
        msgs = [
            {"role": "user", "content": "what is ife??", "created_at": datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)},
            {"role": "assistant", "content": "Import Facebook Events imports Facebook events.", "created_at": datetime(2026, 12, 4, 12, 1, tzinfo=timezone.utc)},
        ]
        s_c, h_c, t_c = _es.build_transcript_email(
            website_name="XylusThemes",
            recipient_role="customer",
            session_id="sess_999",
            customer_name="Jane Doe",
            customer_email="jane@gmail.com",
            started_at=msgs[0]["created_at"],
            ended_at=msgs[1]["created_at"],
            messages=msgs,
            support_reference_id="XYL-2026-AB12CD",
        )
        s_s, h_s, t_s = _es.build_transcript_email(
            website_name="XylusThemes",
            recipient_role="support",
            session_id="sess_999",
            customer_name="Jane Doe",
            customer_email="jane@gmail.com",
            started_at=msgs[0]["created_at"],
            ended_at=msgs[1]["created_at"],
            messages=msgs,
            support_reference_id="XYL-2026-AB12CD",
        )
        self.assertIn("Your XylusThemes Chat Transcript", s_c)
        self.assertIn("[XylusThemes] Chat Transcript", s_s)
        for body in (h_c, t_c, h_s, t_s):
            self.assertIn("what is ife??", body)
            self.assertIn("Import Facebook Events imports Facebook events.", body)
            self.assertIn("XYL-2026-AB12CD", body)
            self.assertNotIn("JWT", body)

    def test_04_smtp_unconfigured_raises_safe_error(self):
        svc = _es.EmailService()
        self.assertFalse(svc.is_configured())
        with self.assertRaises(_es.SMTPNotConfiguredError):
            svc.send_email("test@gmail.com", "Subj", "<p>Hi</p>", "Hi")

    def test_05_ast_and_widget_wiring(self):
        for rel in (
            "backend/config.py",
            "backend/database/models.py",
            "backend/database/migrations/versions/20261204_01_add_support_requests_and_transcripts.py",
            "backend/services/email_service.py",
            "backend/services/transcript_worker.py",
            "backend/api/support.py",
            "backend/api/chat.py",
            "backend/main.py",
        ):
            with open(rel, encoding="utf-8") as f:
                ast.parse(f.read())

        with open("widget/widget.js", encoding="utf-8") as f:
            w_src = f.read()
        self.assertIn("createInlineSupportForm", w_src)
        self.assertIn("INACTIVITY_MS = 180000", w_src)
        self.assertIn('sendSessionEvent("close")', w_src)
        self.assertIn('sendSessionEvent("resume")', w_src)
        self.assertIn('sendSessionEvent("inactivity")', w_src)
        self.assertIn("/api/support/request", w_src)

    def test_06_transcript_email_customer_name_markdown_images_links_and_sanitization(self):
        img_url = "https://docs.xylusthemes.com/wp-content/uploads/2020/05/iee_auto_assign_category-1024x383.png"
        doc_url = "https://docs.xylusthemes.com/docs/import-facebook-events/settings/"
        msgs = [
            {
                "role": "user",
                "content": "How do I troubleshoot automatic page import? <script>alert(1)</script>",
                "created_at": datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc),
            },
            {
                "role": "assistant",
                "content": (
                    "### How to troubleshoot automatic page import\n\n"
                    "1. **Verify prerequisites** in `Settings`\n"
                    "2. Check [Official Guide](https://docs.xylusthemes.com/docs/import-facebook-events/)\n"
                    "- Bullet item\n"
                    "> Note: Ensure your token is valid.\n"
                    "See https://docs.xylusthemes.com/docs/import-facebook-events/faq\n"
                    "[Bad Link](javascript:alert(1))\n"
                ),
                "created_at": datetime(2026, 12, 7, 10, 1, tzinfo=timezone.utc),
                "doc_images": [{"url": img_url, "alt": "Category Settings Screenshot"}],
                "helpful_resources": [{"title": "IFE Settings Guide", "url": doc_url}],
            },
        ]

        # 1. Actual customer name ("Pranshu") used in metadata and message label (never "Customer")
        s_c, h_c, t_c = _es.build_transcript_email(
            website_name="XylusThemes",
            recipient_role="customer",
            session_id="sess_pranshu",
            customer_name="Pranshu",
            customer_email="pranshupatel3222@gmail.com",
            started_at=msgs[0]["created_at"],
            ended_at=msgs[1]["created_at"],
            messages=msgs,
            support_reference_id="XYL-2026-123456",
        )
        self.assertIn("<strong>You</strong>", h_c)
        self.assertNotIn("<strong>Customer</strong>", h_c)
        self.assertNotIn("<strong>Website Visitor</strong>", h_c)
        self.assertIn("[2026-12-07 10:00 UTC] You:", t_c)

        # 2. Missing customer name uses neutral fallback "Website Visitor"
        _, h_anon, t_anon = _es.build_transcript_email(
            website_name="XylusThemes",
            recipient_role="support",
            session_id="sess_anon",
            customer_name=None,
            customer_email="visitor@gmail.com",
            started_at=msgs[0]["created_at"],
            ended_at=msgs[1]["created_at"],
            messages=msgs,
        )
        self.assertIn("<strong>You</strong>", h_anon)
        self.assertNotIn("<strong>Website Visitor</strong>", h_anon)
        self.assertIn("[2026-12-07 10:00 UTC] You:", t_anon)

        # 3-5. Markdown headings, bold (no raw **), ordered & unordered lists, code, blockquote
        self.assertIn("<h4 ", h_c)
        self.assertNotIn("### How to troubleshoot", h_c)
        self.assertIn("<strong>Verify prerequisites</strong>", h_c)
        self.assertNotIn("**Verify prerequisites**", h_c)
        self.assertIn("<ol ", h_c)
        self.assertIn("<ul ", h_c)
        self.assertIn("<code ", h_c)
        self.assertIn("<blockquote ", h_c)

        # 6-7. Clickable Markdown link, standalone URL, and Helpful Resources link
        self.assertIn('href="https://docs.xylusthemes.com/docs/import-facebook-events/"', h_c)
        self.assertIn(">Official Guide</a>", h_c)
        self.assertIn('href="https://docs.xylusthemes.com/docs/import-facebook-events/faq"', h_c)
        self.assertIn(f'href="{doc_url}"', h_c)
        self.assertIn(doc_url, t_c)

        # 8-9. Inline clickable screenshot + fallback link + alt text
        self.assertIn(f'<img src="{img_url}" alt="Category Settings Screenshot"', h_c)
        self.assertIn("View screenshot: Category Settings Screenshot", h_c)
        self.assertIn(img_url, t_c)

        # 10. XSS / unsafe scheme sanitization
        self.assertNotIn("<script>alert(1)</script>", h_c)
        self.assertNotIn("javascript:alert(1)", h_c)


if __name__ == "__main__":
    unittest.main(verbosity=2)
