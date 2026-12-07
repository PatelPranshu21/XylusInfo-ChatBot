"""
Deterministic automated test suite for XylusThemes Global Plugin Keyword Intelligence.
Covers ALL 26+ catalog plugins/addons across:
- Official names, acronyms, short names, natural language, typos
- Intent classification (identification, features, installation, configuration, troubleshooting, integration, licensing, general)
- Follow-up context preservation ("what is ife?" -> "how do I configure it?")
- Ambiguous keywords & cross-plugin confusion prevention
- Acronym pre-embedding expansion in retriever.py

ZERO Groq/LLM calls, ZERO DB/Qdrant writes, ZERO network calls.
"""
import importlib.util
import unittest

_spec = importlib.util.spec_from_file_location("pa_global_test", "backend/rag/plugin_aliases.py")
_pa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_pa)


class TestGlobalPluginIntelligence(unittest.TestCase):
    def test_01_all_catalog_plugins_resolve_by_official_name_and_short_name(self):
        self.assertGreaterEqual(len(_pa.PLUGIN_CATALOG), 26)
        for canonical, vocab in _pa.PLUGIN_CATALOG.items():
            # Official name
            res = _pa.resolve_plugin_reference(f"How do I configure {canonical}?")
            self.assertIn(canonical, res["resolved_plugins"], f"Official name failed: {canonical}")
            # Every acronym, short_name, natural_language, and typo
            for bucket in ("acronyms", "short_names", "natural_language", "typos"):
                for term in vocab.get(bucket, []):
                    r2 = _pa.resolve_plugin_reference(f"Help with {term}")
                    self.assertIn(canonical, r2["resolved_plugins"], f"{bucket} term '{term}' -> expected {canonical}, got {r2}")

    def test_02_required_regression_queries(self):
        # what is ife?
        r1 = _pa.resolve_plugin_reference("what is ife?")
        self.assertEqual(r1["resolved_plugins"], ["Import Facebook Events"])
        self.assertEqual(_pa.classify_query_intent("what is ife?"), "plugin_identification")

        # what does the Import Facebook Events plugin do?
        r2 = _pa.resolve_plugin_reference("what does the Import Facebook Events plugin do?")
        self.assertEqual(r2["resolved_plugins"], ["Import Facebook Events"])
        self.assertEqual(_pa.classify_query_intent("what does the Import Facebook Events plugin do?"), "plugin_features")

        # Facebook events are not importing
        r3 = _pa.resolve_plugin_reference("Facebook events are not importing")
        self.assertEqual(r3["resolved_plugins"], ["Import Facebook Events"])
        self.assertEqual(_pa.classify_query_intent("Facebook events are not importing"), "troubleshooting")

        # Natural language queries across different plugins
        nl_cases = [
            ("What does the Facebook importer do?", "Import Facebook Events"),
            ("How can I import Facebook events?", "Import Facebook Events"),
            ("How can I delete old events in bulk?", "WP Bulk Delete"),
            ("How can users submit events from the frontend?", "Xylus Frontend Event Submission"),
            ("How do I import events from Eventbrite?", "Import Eventbrite Events"),
            ("How do I import events from Meetup?", "Import Meetup Events"),
        ]
        for q, expected in nl_cases:
            res = _pa.resolve_plugin_reference(q)
            self.assertIn(expected, res["resolved_plugins"], f"NL query failed: {q} -> {res}")

    def test_03_followup_pronoun_preserves_plugin_after_identification(self):
        history = [
            {"role": "user", "content": "what is ife?"},
            {"role": "assistant", "content": "Import Facebook Events lets you import events from Facebook into WordPress."},
        ]
        res = _pa.resolve_plugin_reference("how do I configure it?", history)
        self.assertEqual(res["resolved_plugins"], ["Import Facebook Events"])
        merged = _pa.merge_followup_context("how do I configure it?", history)
        self.assertIn("Import Facebook Events", merged)

    def test_04_ambiguous_terms_ask_clarification_without_history(self):
        for amb in ("facebook plugin", "event importer", "fb plugin"):
            res = _pa.resolve_plugin_reference(f"How do I configure the {amb}?", [])
            self.assertEqual(res["resolved_plugins"], [], f"Should be ambiguous: {amb}")
            self.assertGreaterEqual(len(res["ambiguous_candidates"]), 2)

    def test_05_intent_classification_categories(self):
        self.assertEqual(_pa.classify_query_intent("What is IFE?"), "plugin_identification")
        self.assertEqual(_pa.classify_query_intent("How do I install WPEA?"), "installation")
        self.assertEqual(_pa.classify_query_intent("Where are the plugin settings?"), "configuration")
        self.assertEqual(_pa.classify_query_intent("IFE is not working"), "troubleshooting")
        self.assertEqual(_pa.classify_query_intent("What shortcode should I use?"), "integration")
        self.assertEqual(_pa.classify_query_intent("How do I activate my license key?"), "licensing")
        self.assertEqual(_pa.classify_query_intent("Which plugins does XylusThemes offer?"), "general_xylus")

    def test_06_retriever_expands_acronym_before_embedding(self):
        with open("backend/rag/retriever.py", encoding="utf-8") as f:
            src = f.read()
        self.assertIn("expanded_subq = expand_query_with_canonical_aliases(subq)", src)
        self.assertIn("embedding_service.embed_query(expanded_subq)", src)

    def test_07_chain_format_context_injects_alias_header_only_when_unambiguous(self):
        import sys
        import types

        # Stub groq + config + prompts if running on host Python without backend venv
        if "groq" not in sys.modules:
            g = types.ModuleType("groq")
            g.Groq = object
            sys.modules["groq"] = g
        if "backend.config" not in sys.modules:
            sys.modules.setdefault("backend", types.ModuleType("backend"))
            c = types.ModuleType("backend.config")
            c.settings = types.SimpleNamespace(
                groq_model="mock", groq_secondary_model="", groq_api_key="",
                groq_timeout_seconds=25.0, groq_max_completion_tokens=3072,
                groq_rewrite_max_completion_tokens=512, groq_reasoning_effort="low",
            )
            sys.modules["backend.config"] = c
        if "backend.rag.prompts" not in sys.modules:
            sys.modules.setdefault("backend.rag", types.ModuleType("backend.rag"))
            p = types.ModuleType("backend.rag.prompts")
            p.RAG_SYSTEM_PROMPT = "{website_name} {retrieved_context}"
            p.REWRITE_PROMPT = "{conversation_history} {user_question}"
            p.GREETING_RESPONSE = "hello"
            sys.modules["backend.rag.prompts"] = p
        sys.modules["backend.rag.plugin_aliases"] = _pa

        cspec = importlib.util.spec_from_file_location("chain_alias_hdr_test", "backend/rag/chain.py")
        cmod = importlib.util.module_from_spec(cspec)
        cspec.loader.exec_module(cmod)
        svc = cmod.GroqRAGService()
        svc.primary_model = "mock-model"
        svc.secondary_model = ""
        svc._get_client = lambda: object()

        captured = {}

        def fake_exec(client, model_name, messages):
            captured["messages"] = messages
            return (
                "Import Facebook Events is a WordPress plugin that imports Facebook events.",
                None,
                {"llm_error_code": None, "llm_error_message": None},
            )

        svc._execute_llm_call = fake_exec

        sample_chunks = [{
            "document_name": "Docs",
            "source_url": "https://docs.xylusthemes.com/docs/import-facebook-events",
            "text": "Import Facebook Events documentation.",
        }]

        # Acronym & typo queries -> trusted system metadata OUTSIDE <untrusted_retrieved_context> + user annotation
        for q, expected in [
            ("what is ife??", "Import Facebook Events"),
            ("what is iee?", "Import Eventbrite Events"),
            ("what is ime?", "Import Meetup Events"),
            ("what is wpea?", "WP Event Aggregator"),
            ("what is wpbd?", "WP Bulk Delete"),
            ("what is wpsi?", "WP Smart Import"),
            ("help with eventbright", "Import Eventbrite Events"),
        ]:
            svc.generate_answer_with_metadata("XylusThemes", q, sample_chunks)
            sys_msg = captured["messages"][0]["content"]
            usr_msg = captured["messages"][-1]["content"]
            self.assertIn("VERIFIED PLUGIN ALIAS RESOLUTION (TRUSTED SYSTEM METADATA)", sys_msg)
            self.assertIn(f'"{expected}"', sys_msg)
            self.assertIn(f"[Resolved plugin: {expected}]", usr_msg)
            self.assertTrue(usr_msg.startswith(q))
            # Must NOT be inside untrusted retrieved context
            ctx = svc.format_context_for_prompt(sample_chunks, user_question=q)
            self.assertNotIn("VERIFIED PLUGIN ALIAS RESOLUTION", ctx)

        # Full plugin name already verbatim -> NO unnecessary alias header
        svc.generate_answer_with_metadata("XylusThemes", "What is Import Facebook Events?", sample_chunks)
        self.assertNotIn("VERIFIED PLUGIN ALIAS RESOLUTION", captured["messages"][0]["content"])
        self.assertEqual(captured["messages"][-1]["content"], "What is Import Facebook Events?")

        # Ambiguous term -> NO alias header
        svc.generate_answer_with_metadata("XylusThemes", "How do I configure the facebook plugin?", sample_chunks)
        self.assertNotIn("VERIFIED PLUGIN ALIAS RESOLUTION", captured["messages"][0]["content"])

        # Unresolved term -> NO alias header
        svc.generate_answer_with_metadata("XylusThemes", "What is xyz123unknown?", sample_chunks)
        self.assertNotIn("VERIFIED PLUGIN ALIAS RESOLUTION", captured["messages"][0]["content"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
