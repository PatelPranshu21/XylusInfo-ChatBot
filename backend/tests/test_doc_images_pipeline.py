"""
Offline mocked tests for Documentation Images in AI Responses & Widget Rendering.
ZERO Groq/LLM calls, ZERO DB/Qdrant writes, ZERO network calls.
"""
import ast
import importlib.util
import sys
import types
import unittest

# Stub groq + backend modules if running on host Python without backend venv
if "groq" not in sys.modules:
    g = types.ModuleType("groq")
    g.Groq = object
    sys.modules["groq"] = g
if "backend.config" not in sys.modules:
    sys.modules.setdefault("backend", types.ModuleType("backend"))
    c = types.ModuleType("backend.config")
    c.settings = types.SimpleNamespace(
        groq_model="llama-3.3-70b-versatile",
        groq_secondary_model="",
        groq_api_key="",
        groq_timeout_seconds=25.0,
        groq_max_completion_tokens=3072,
        groq_rewrite_max_completion_tokens=512,
        groq_reasoning_effort="low",
        qdrant_url="http://localhost:6333",
        qdrant_api_key=None,
        qdrant_collection="chatbot_documents",
        embedding_dim=384,
        qdrant_prefer_v2_websites="",
        max_upload_size_mb=15,
        allowed_customer_email_domains="gmail.com,yahoo.com,yahoo.in,hotmail.com,hotmail.co.uk",
        crawl_timeout_seconds=10,
        allow_local_crawl=False,
        crawl_request_delay=0.1,
        crawl_user_agent="test",
    )
    sys.modules["backend.config"] = c
if "backend.rag.prompts" not in sys.modules:
    sys.modules.setdefault("backend.rag", types.ModuleType("backend.rag"))
    p = types.ModuleType("backend.rag.prompts")
    p.RAG_SYSTEM_PROMPT = "{website_name} {retrieved_context}"
    p.REWRITE_PROMPT = "{conversation_history} {user_question}"
    p.GREETING_RESPONSE = "hello"
    p.FALLBACK_RESPONSE = "fallback"
    p.UNAVAILABLE_RESPONSE = "unavailable"
    sys.modules["backend.rag.prompts"] = p

_spec = importlib.util.spec_from_file_location("chain_img_test", "backend/rag/chain.py")
_cmod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_cmod)

GroqRAGService = _cmod.GroqRAGService


class TestDocImagesPipeline(unittest.TestCase):
    def setUp(self):
        self.svc = GroqRAGService.__new__(GroqRAGService)

    def test_01_ast_chain_py(self):
        with open("backend/rag/chain.py", encoding="utf-8") as f:
            ast.parse(f.read())

    def test_02_relevant_eventbrite_images_selected_and_unrelated_excluded(self):
        chunks = [
            {
                "document_name": "General Settings",
                "source_url": "https://docs.xylusthemes.com/docs/import-eventbrite-events-plugin/settings/general-settings",
                "plugin_name": "Import Eventbrite Events",
                "text": "Automatically Import and Assign Eventbrite Categories checkbox.",
                "doc_images": [
                    {
                        "url": "https://docs.xylusthemes.com/wp-content/uploads/2026/02/iee_standard_api_setting.png",
                        "alt": "Eventbrite general settings screenshot",
                        "source_url": "https://docs.xylusthemes.com/docs/import-eventbrite-events-plugin/settings/general-settings",
                    }
                ],
            },
            {
                "document_name": "WP Bulk Delete",
                "source_url": "https://docs.xylusthemes.com/docs/wp-bulk-delete/settings",
                "plugin_name": "Wp Bulk Delete",
                "text": "Unrelated plugin settings.",
                "doc_images": [
                    {
                        "url": "https://docs.xylusthemes.com/wp-content/uploads/2020/01/bulk_delete.png",
                        "alt": "Bulk Delete screenshot",
                        "source_url": "https://docs.xylusthemes.com/docs/wp-bulk-delete/settings",
                    }
                ],
            },
        ]

        selected = self.svc.select_relevant_doc_images(chunks, "How do I automatically assign Eventbrite categories?")
        self.assertEqual(len(selected), 1)
        self.assertIn("iee_standard_api_setting.png", selected[0]["url"])

        ctx = self.svc.format_context_for_prompt(chunks, user_question="How do I automatically assign Eventbrite categories?")
        self.assertIn("Verified Documentation Images", ctx)
        self.assertIn("![Eventbrite general settings screenshot](https://docs.xylusthemes.com/wp-content/uploads/2026/02/iee_standard_api_setting.png)", ctx)
        self.assertNotIn("bulk_delete.png", ctx)

    def test_03_text_only_fallback_when_no_images(self):
        chunks = [
            {
                "document_name": "FAQ",
                "source_url": "https://docs.xylusthemes.com/docs/import-eventbrite-events-plugin/faq",
                "plugin_name": "Import Eventbrite Events",
                "text": "Frequently asked questions.",
                "doc_images": [],
            }
        ]
        ctx = self.svc.format_context_for_prompt(chunks, user_question="FAQ")
        self.assertNotIn("Verified Documentation Images", ctx)

    def test_04_widget_image_placeholders_protected_from_autolinker(self):
        with open("widget/widget.js", encoding="utf-8") as f:
            w_src = f.read()
        self.assertIn("var imagePlaceholders = [];", w_src)
        self.assertIn("@@IMGTOKEN", w_src)
        self.assertIn("imagePlaceholders.forEach", w_src)
        # Ensure placeholder restoration happens AFTER bare URL autolinker
        self.assertLess(w_src.index("Autolink plain http/https URLs"), w_src.index("imagePlaceholders.forEach"))

    def test_05_structured_doc_images_returned_even_without_llm_markdown(self):
        """Mocked LLM returns plain text with NO Markdown image; backend still returns structured doc_images."""
        svc = GroqRAGService()
        svc.primary_model = "mock-model"
        svc.secondary_model = ""
        svc._get_client = lambda: object()
        svc._execute_llm_call = lambda client, model, messages: (
            "Go to Import Eventbrite Events -> Settings -> General Settings and check Automatically Import and Assign Eventbrite Categories.",
            None,
            {"llm_error_code": None, "llm_error_message": None},
        )
        chunks = [
            {
                "document_name": "General Settings",
                "source_url": "https://docs.xylusthemes.com/docs/import-eventbrite-events-plugin/settings/general-settings/",
                "plugin_name": "Import Eventbrite Events",
                "text": "Automatically Import and Assign Eventbrite Categories checkbox.",
                "doc_images": [
                    {
                        "url": "https://docs.xylusthemes.com/wp-content/uploads/2020/05/iee_auto_assign_category-1024x383.png",
                        "alt": "Automatically Import and Assign Eventbrite Categories",
                        "source_url": "https://docs.xylusthemes.com/docs/import-eventbrite-events-plugin/settings/general-settings/",
                    },
                    {
                        "url": "javascript:alert(1)",
                        "alt": "Unsafe scheme",
                        "source_url": "https://docs.xylusthemes.com/docs/import-eventbrite-events-plugin/settings/general-settings/",
                    },
                ],
            },
            {
                "document_name": "WP Bulk Delete",
                "source_url": "https://docs.xylusthemes.com/docs/wp-bulk-delete/settings",
                "plugin_name": "Wp Bulk Delete",
                "text": "Unrelated plugin settings.",
                "doc_images": [
                    {
                        "url": "https://docs.xylusthemes.com/wp-content/uploads/2020/01/bulk_delete.png",
                        "alt": "Bulk Delete screenshot",
                        "source_url": "https://docs.xylusthemes.com/docs/wp-bulk-delete/settings",
                    }
                ],
            },
        ]
        answer, sources, meta = svc.generate_answer_with_metadata(
            website_name="XylusThemes",
            user_question="How do I automatically import and assign Eventbrite categories?",
            chunks=chunks,
        )
        self.assertNotIn("![", answer)
        self.assertEqual(len(meta.get("doc_images", [])), 1)
        self.assertEqual(
            meta["doc_images"][0]["url"],
            "https://docs.xylusthemes.com/wp-content/uploads/2020/05/iee_auto_assign_category-1024x383.png",
        )
        self.assertEqual(
            meta["doc_images"][0]["alt"],
            "Automatically Import and Assign Eventbrite Categories",
        )

    def test_06_backend_ast_and_schema_support_structured_doc_images(self):
        for rel in (
            "backend/graph/state.py",
            "backend/graph/nodes.py",
            "backend/graph/workflow.py",
            "backend/api/chat.py",
        ):
            with open(rel, encoding="utf-8") as f:
                src = f.read()
            ast.parse(src)
            self.assertIn("doc_images", src, f"doc_images missing in {rel}")

    def test_07_widget_structured_doc_images_rendering_and_history(self):
        with open("widget/widget.js", encoding="utf-8") as f:
            w_src = f.read()
        # Renders structured docImages before Helpful Resources
        self.assertIn("options.docImages", w_src)
        self.assertIn("ai-chat-doc-images", w_src)
        self.assertLess(w_src.index("ai-chat-doc-images"), w_src.index("Helpful Resources"))
        # Sanitizes URLs and blocks non-http(s) schemes
        self.assertIn("sanitizeUrl(imgItem.url)", w_src)
        self.assertIn("/^https?:\\/\\//i.test(safeImgUrl)", w_src)
        # Graceful onerror removal + no empty container when no images
        self.assertIn("imgEl.onerror", w_src)
        self.assertIn("if (addedCount > 0)", w_src)
        # Wired in both live sendMessage and restoreHistory
        self.assertIn("docImages: data.doc_images || []", w_src)
        self.assertIn("docImages: msg.doc_images || []", w_src)

    def _mock_service_with_answer(self, mocked_answer: str):
        svc = GroqRAGService()
        svc.primary_model = "mock-model"
        svc.secondary_model = ""
        svc._get_client = lambda: object()
        svc._execute_llm_call = lambda client, model, messages: (
            mocked_answer,
            None,
            {"llm_error_code": None, "llm_error_message": None},
        )
        return svc

    def test_08_eligibility_blocks_greeting_general_clarification_and_vague_troubleshooting(self):
        chunks = [
            {
                "document_name": "Installation",
                "source_url": "https://docs.xylusthemes.com/docs/import-facebook-events/installation/",
                "plugin_name": "Import Facebook Events",
                "text": "Install the plugin via Plugins -> Add New.",
                "doc_images": [
                    {
                        "url": "https://docs.xylusthemes.com/wp-content/uploads/2020/05/install_screen.png",
                        "alt": "Installation screen",
                        "source_url": "https://docs.xylusthemes.com/docs/import-facebook-events/installation/",
                    }
                ],
            }
        ]
        # 1. Greeting -> no image
        svc1 = self._mock_service_with_answer("Hello! How can I help you with XylusThemes today?")
        _, _, meta1 = svc1.generate_answer_with_metadata("XylusThemes", "Hello", chunks)
        self.assertEqual(meta1.get("doc_images"), [])

        # 2. General plugin catalog question -> no image
        svc2 = self._mock_service_with_answer(
            "XylusThemes offers Import Eventbrite Events, Import Facebook Events, WP Event Aggregator, and WP Bulk Delete."
        )
        _, _, meta2 = svc2.generate_answer_with_metadata(
            "XylusThemes", "Which plugins does XylusThemes offer?", chunks
        )
        self.assertEqual(meta2.get("doc_images"), [])

        # 3. Plugin identification clarification -> no image (even if question had a keyword)
        svc3 = self._mock_service_with_answer(
            "Sorry to hear that! Which XylusThemes plugin are you having trouble with?"
        )
        _, _, meta3 = svc3.generate_answer_with_metadata(
            "XylusThemes", "How do I fix my plugin?", chunks
        )
        self.assertEqual(meta3.get("doc_images"), [])

        # 4. Generic troubleshooting -> no image
        svc4 = self._mock_service_with_answer(
            "Could you tell me which plugin you are using and what issue you are experiencing?"
        )
        _, _, meta4 = svc4.generate_answer_with_metadata(
            "XylusThemes", "I am having a problem with a plugin.", chunks
        )
        self.assertEqual(meta4.get("doc_images"), [])

    def test_09_eligibility_allows_installation_settings_and_field_mapping_instructions(self):
        # 5. Specific installation instructions -> relevant image allowed
        install_chunks = [
            {
                "document_name": "Installation",
                "source_url": "https://docs.xylusthemes.com/docs/import-facebook-events/installation/",
                "plugin_name": "Import Facebook Events",
                "text": "Go to Plugins -> Add New -> Upload Plugin and click Install Now.",
                "doc_images": [
                    {
                        "url": "https://docs.xylusthemes.com/wp-content/uploads/2020/05/ife_install.png",
                        "alt": "Import Facebook Events installation",
                        "source_url": "https://docs.xylusthemes.com/docs/import-facebook-events/installation/",
                    }
                ],
            }
        ]
        svc_i = self._mock_service_with_answer(
            "1. Go to WordPress Dashboard -> Plugins -> Add New.\n2. Click Upload Plugin, select the ZIP file, and click Install Now."
        )
        _, _, meta_i = svc_i.generate_answer_with_metadata(
            "XylusThemes", "How do I install Import Facebook Events?", install_chunks
        )
        self.assertEqual(len(meta_i.get("doc_images", [])), 1)
        self.assertIn("ife_install.png", meta_i["doc_images"][0]["url"])

        # 6. Specific settings instructions -> relevant image allowed
        settings_chunks = [
            {
                "document_name": "General Settings",
                "source_url": "https://docs.xylusthemes.com/docs/wp-event-aggregator/settings/",
                "plugin_name": "WP Event Aggregator",
                "text": "Enable Automatically Import and Assign Categories in General Settings.",
                "doc_images": [
                    {
                        "url": "https://docs.xylusthemes.com/wp-content/uploads/2020/05/wpea_auto_cat.png",
                        "alt": "WP Event Aggregator auto category setting",
                        "source_url": "https://docs.xylusthemes.com/docs/wp-event-aggregator/settings/",
                    }
                ],
            }
        ]
        svc_s = self._mock_service_with_answer(
            "1. Open WP Event Aggregator -> Settings -> General Settings.\n2. Check Automatically Import and Assign Categories and click Save."
        )
        _, _, meta_s = svc_s.generate_answer_with_metadata(
            "XylusThemes",
            "Where can I enable automatic category assignment in WP Event Aggregator?",
            settings_chunks,
        )
        self.assertEqual(len(meta_s.get("doc_images", [])), 1)
        self.assertIn("wpea_auto_cat.png", meta_s["doc_images"][0]["url"])

        # 7. Specific field-mapping instructions -> relevant image allowed
        mapping_chunks = [
            {
                "document_name": "Field Mapping",
                "source_url": "https://docs.xylusthemes.com/docs/import-eventbrite-events/field-mapping/",
                "plugin_name": "Import Eventbrite Events",
                "text": "Map Eventbrite fields to WordPress event fields.",
                "doc_images": [
                    {
                        "url": "https://docs.xylusthemes.com/wp-content/uploads/2020/05/field_mapping.png",
                        "alt": "Field mapping screen",
                        "source_url": "https://docs.xylusthemes.com/docs/import-eventbrite-events/field-mapping/",
                    }
                ],
            }
        ]
        svc_m = self._mock_service_with_answer(
            "1. Open the Field Mapping tab in Import Eventbrite Events.\n2. Match each source field to the target WordPress field and save."
        )
        _, _, meta_m = svc_m.generate_answer_with_metadata(
            "XylusThemes",
            "How do I configure field mapping in Import Eventbrite Events?",
            mapping_chunks,
        )
        self.assertEqual(len(meta_m.get("doc_images", [])), 1)
        self.assertIn("field_mapping.png", meta_m["doc_images"][0]["url"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
