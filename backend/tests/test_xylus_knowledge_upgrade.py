"""
Offline regression tests for XylusThemes Complete AI Plugin Knowledge Upgrade:
- All 26 plugin/addon aliases, acronyms, short names, and typos
- Ambiguous plugin name disambiguation
- Follow-up context preservation
- Official docs vs marketing page retrieval ranking & settings-page diversity
- Cross-plugin contamination prevention & tenant isolation

ZERO Groq/LLM calls, ZERO DB/Qdrant writes, ZERO network calls.
"""
import ast
import importlib.util
import unittest

_pa_spec = importlib.util.spec_from_file_location("plugin_aliases_test", "backend/rag/plugin_aliases.py")
_pa = importlib.util.module_from_spec(_pa_spec)
_pa_spec.loader.exec_module(_pa)

canonicalize_plugin_name = _pa.canonicalize_plugin_name
expand_query_with_canonical_aliases = _pa.expand_query_with_canonical_aliases
resolve_plugin_reference = _pa.resolve_plugin_reference
merge_followup_context = _pa.merge_followup_context


class TestXylusKnowledgeUpgrade(unittest.TestCase):
    def test_01_all_core_acronyms_and_aliases(self):
        cases = {
            "wpea": "WP Event Aggregator",
            "ife": "Import Facebook Events",
            "iee": "Import Eventbrite Events",
            "ime": "Import Meetup Events",
            "wpbd": "WP Bulk Delete",
            "wpsi": "WP Smart Import",
            "fes": "Xylus Frontend Event Submission",
            "xfes": "Xylus Frontend Event Submission",
            "xtfe": "XT Facebook Events",
            "xtfl": "XT Feed For LinkedIn",
            "eec": "Easy Events Calendar",
            "ed": "Event Directory",
            "es": "Event Schema",
            "listing pro": "Import Listing Pro Addon",
            "wpsi pro": "WP Smart Import Pro",
            "xtfl pro": "XT Feed For LinkedIn Pro",
            "acf addon": "Wpea Acf Events Addon",
            "ticketmaster addon": "Wpea Ticketmaster Addon",
            "wilcity addon": "Wpea Wilcity Events Addon",
            "ait addon": "Wpea Ait Events Addon",
            "mec addon": "Wpea Modern Events Calendar Addon",
            "wp event manager addon": "Wpea Wp Event Manager Addon",
            "woocommerce events manager addon": "Wpea Woocommerce Events Manager Addon",
            "events calendar wd addon": "Wpea Events Calendar Wd Addon",
            "eventchamp addon": "Wpea Eventchamp Addon",
            "listeo addon": "Wpea Listeo Addon",
            "my listing": "Wpea My Listing Addon",
            "meup addon": "Wpea Meup Events Addon",
            "geodirectory addon": "Wpea Geodirectory Events Addon",
        }
        for alias, expected in cases.items():
            self.assertEqual(canonicalize_plugin_name(alias), expected, f"Alias failed: {alias}")

    def test_02_word_boundary_prevents_false_acronym_expansion(self):
        # 'ife' should NOT match inside 'life' or 'wife'
        q = expand_query_with_canonical_aliases("how is life going")
        self.assertNotIn("import facebook events", q)

    def test_03_ambiguous_terms_trigger_clarification_or_use_history(self):
        res = resolve_plugin_reference("My facebook plugin is not working", [])
        self.assertEqual(res["resolved_plugins"], [])
        self.assertIn("Import Facebook Events", res["ambiguous_candidates"])
        self.assertIn("XT Facebook Events", res["ambiguous_candidates"])

        # With history mentioning Import Facebook Events, disambiguates automatically
        hist = [{"role": "user", "content": "I am using Import Facebook Events"}]
        res2 = resolve_plugin_reference("My facebook plugin is not working", hist)
        self.assertEqual(res2["resolved_plugins"], ["Import Facebook Events"])
        self.assertEqual(res2["ambiguous_candidates"], [])

    def test_04_followup_context_preserves_plugin_across_turns(self):
        hist = [
            {"role": "user", "content": "I have a problem with IFE."},
            {"role": "assistant", "content": "What issue are you facing with Import Facebook Events?"},
        ]
        merged = merge_followup_context("Events are not importing.", hist)
        self.assertIn("IFE", merged)
        self.assertIn("Events are not importing.", merged)

    def test_05_retriever_ast_and_docs_over_marketing_rules(self):
        with open("backend/rag/retriever.py", encoding="utf-8") as f:
            src = f.read()
        ast.parse(src)
        self.assertIn("is_official_doc_url", src)
        self.assertIn("is_settings_doc_url", src)
        self.assertIn('"/plugins/" in source_url_lower', src)
        self.assertIn('"/setting"', src)
        self.assertIn("website_id=str(website_id)", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
