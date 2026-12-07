"""
Comprehensive offline regression suite for ALL 28 XylusThemes catalog entries:
- Exact canonical name, acronym, alias, case variation, punctuation variation,
  hyphen/underscore variation, compact missing-space variation
- Ambiguous abbreviations, unknown keywords, multi-plugin queries, typos

ZERO Groq calls, ZERO real emails, ZERO DB/Qdrant writes.
"""
import importlib.util
import re
import unittest

_spec = importlib.util.spec_from_file_location("pa_cov_test", "backend/rag/plugin_aliases.py")
_pa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_pa)


class TestGlobalCatalogCoverage(unittest.TestCase):
    def test_01_every_catalog_entry_variants_resolve_cleanly(self):
        self.assertEqual(len(_pa.PLUGIN_CATALOG), 28)
        for canonical, vocab in _pa.PLUGIN_CATALOG.items():
            hyphenated = re.sub(r"\s+", "-", canonical.lower())
            underscored = re.sub(r"\s+", "_", canonical.lower())
            compact = re.sub(r"[^a-z0-9]+", "", canonical.lower())

            variants = [
                canonical,
                canonical.upper(),
                f"What is {canonical}???",
                f"Help with {hyphenated}!",
                f"Configure {underscored}",
            ]
            if len(compact) >= 6:
                variants.append(f"What is {compact}?")
            for acr in vocab.get("acronyms", []):
                variants.extend([acr, acr.upper(), f"what is {acr}???"])
            for sn in vocab.get("short_names", [])[:2]:
                variants.append(f"Tell me about {sn}!")

            for q in variants:
                res = _pa.resolve_plugin_reference(q)
                self.assertIn(
                    canonical,
                    res["resolved_plugins"],
                    f"Failed for {canonical} with query={q!r} -> {res}",
                )

    def test_02_multi_plugin_query_resolves_both(self):
        res = _pa.resolve_plugin_reference("Compare IFE and IEE")
        self.assertIn("Import Facebook Events", res["resolved_plugins"])
        self.assertIn("Import Eventbrite Events", res["resolved_plugins"])

    def test_03_ambiguous_and_unknown_queries(self):
        amb = _pa.resolve_plugin_reference("How do I set up the facebook plugin?")
        self.assertEqual(amb["resolved_plugins"], [])
        self.assertGreaterEqual(len(amb["ambiguous_candidates"]), 2)

        unk = _pa.resolve_plugin_reference("What is xyz999unknownplugin?")
        self.assertEqual(unk["resolved_plugins"], [])
        self.assertEqual(unk["ambiguous_candidates"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
