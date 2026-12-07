"""
Offline mocked unit tests for Simplified Customer Experience & Internal Admin Dashboard.
ZERO Groq/LLM calls, ZERO DB/Qdrant writes, ZERO network calls.
"""
import ast
import unittest


class TestAdminAndCustomerExperience(unittest.TestCase):
    def test_01_customers_py_ast_and_admin_auth_enforcement(self):
        with open("backend/api/customers.py", encoding="utf-8") as f:
            src = f.read()
        tree = ast.parse(src)

        # Verify every admin_* endpoint requires verify_admin_key
        admin_funcs = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name.startswith("admin_")
        ]
        self.assertGreaterEqual(len(admin_funcs), 4)
        for fn in admin_funcs:
            fn_src = ast.get_source_segment(src, fn) or ""
            self.assertIn("verify_admin_key", fn_src, f"{fn.name} must enforce verify_admin_key")

    def test_02_customer_ui_has_no_technical_kb_or_sync_controls(self):
        with open("dashboard/src/App.jsx", encoding="utf-8") as f:
            app_src = f.read()

        # Isolate CustomerChatExperience component body
        start = app_src.index("function CustomerChatExperience()")
        end = app_src.index("function InternalAdminDashboard()")
        customer_ui = app_src[start:end]

        self.assertIn("Continue to Chat", customer_ui)
        self.assertIn("New Conversation", customer_ui)
        self.assertIn("Previous Conversations", customer_ui)
        for forbidden in ("Indexed Chunks", "Sync Now", "Weekly Sync", "Recent Crawl History", "X-Admin-Api-Key"):
            self.assertNotIn(forbidden, customer_ui)

    def test_03_admin_dashboard_displays_required_sync_and_crawl_metrics(self):
        with open("dashboard/src/App.jsx", encoding="utf-8") as f:
            app_src = f.read()

        admin_ui = app_src[app_src.index("function InternalAdminDashboard()"):]
        for required in (
            "Internal Admin Dashboard",
            "Indexed Chunks",
            "Indexed Pages / URLs",
            "Last Successful Sync",
            "Next Scheduled Sync",
            "Pages Checked",
            "Pages Updated",
            "Pages Unchanged",
            "Pages Deleted",
            "Pages Failed",
            "Last Sync Error",
            "Sync Now",
            "Recent Crawl History",
        ):
            self.assertIn(required, admin_ui)

    def test_04_no_hardcoded_admin_key_in_frontend(self):
        for path in ("dashboard/src/api.js", "dashboard/src/App.jsx"):
            with open(path, encoding="utf-8") as f:
                src = f.read()
            self.assertNotIn("ADMIN_API_KEY=", src)
            self.assertNotIn("change-this", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
