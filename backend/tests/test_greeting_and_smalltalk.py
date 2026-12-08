"""
Offline regression tests for Chatbot Greeting & Small-Talk Intent Handling.
Covers all 10 required scenarios with ZERO Groq/LLM calls and ZERO real emails.
"""
import importlib.util
import sys
import types
import unittest

# Stub minimal modules when running on host Python without backend venv
sys.modules.setdefault("backend", types.ModuleType("backend"))
sys.modules.setdefault("backend.graph", types.ModuleType("backend.graph"))
sys.modules.setdefault("backend.security", types.ModuleType("backend.security"))
sys.modules.setdefault("backend.rag", types.ModuleType("backend.rag"))

if "backend.graph.state" not in sys.modules:
    st = types.ModuleType("backend.graph.state")
    st.ChatState = dict
    sys.modules["backend.graph.state"] = st
if "backend.security.validation" not in sys.modules:
    val = types.ModuleType("backend.security.validation")
    val.sanitize_user_question = lambda q: (q or "").strip()
    sys.modules["backend.security.validation"] = val
if "backend.rag.retriever" not in sys.modules:
    ret = types.ModuleType("backend.rag.retriever")
    ret.tenant_retriever = object()
    sys.modules["backend.rag.retriever"] = ret
if "backend.rag.chain" not in sys.modules:
    ch = types.ModuleType("backend.rag.chain")
    ch.groq_rag_service = types.SimpleNamespace(rewrite_followup_question=lambda user_question, conversation_history: user_question)
    sys.modules["backend.rag.chain"] = ch

# Load real prompts, plugin_aliases, and nodes
_p_spec = importlib.util.spec_from_file_location("backend.rag.prompts", "backend/rag/prompts.py")
_p_mod = importlib.util.module_from_spec(_p_spec)
_p_spec.loader.exec_module(_p_mod)
sys.modules["backend.rag.prompts"] = _p_mod

_pa_spec = importlib.util.spec_from_file_location("backend.rag.plugin_aliases", "backend/rag/plugin_aliases.py")
_pa_mod = importlib.util.module_from_spec(_pa_spec)
_pa_spec.loader.exec_module(_pa_mod)
sys.modules["backend.rag.plugin_aliases"] = _pa_mod

_n_spec = importlib.util.spec_from_file_location("nodes_greeting_test", "backend/graph/nodes.py")
_n_mod = importlib.util.module_from_spec(_n_spec)
_n_spec.loader.exec_module(_n_mod)


class TestGreetingAndSmallTalk(unittest.TestCase):
    def _reply(self, question: str, history=None):
        state = {
            "website_name": "XylusThemes",
            "user_question": question,
            "conversation_history": history or [],
        }
        c = _n_mod.classify_and_rewrite_node(state)
        state.update(c)
        if state["classification"] in _n_mod.CONVERSATIONAL_INTENTS:
            f = _n_mod.fallback_node(state)
            state.update(f)
        return state

    def test_01_02_hi_returns_exact_greeting_with_nothing_after_today(self):
        res = self._reply("Hi")
        self.assertEqual(res["classification"], "greeting")
        self.assertEqual(res["answer"], "Hello! How can I assist you today?")
        self.assertTrue(res["answer"].endswith("today?"))
        self.assertEqual(res["sources"], [])
        self.assertEqual(res["doc_images"], [])

    def test_03_hello_and_time_greetings_short(self):
        for g in ("Hello", "Hey", "Good morning", "Good afternoon", "Good evening"):
            res = self._reply(g)
            self.assertEqual(res["classification"], "greeting")
            self.assertEqual(res["answer"], "Hello! How can I assist you today?")

    def test_04_how_are_you_is_small_talk_not_greeting(self):
        hist = [
            {"role": "user", "content": "Hi"},
            {"role": "assistant", "content": "Hello! How can I assist you today?"},
        ]
        res = self._reply("How are you?", hist)
        self.assertEqual(res["classification"], "small_talk_wellbeing")
        self.assertEqual(res["answer"], "I'm doing well, thank you! How can I help you?")
        self.assertNotEqual(res["answer"], "Hello! How can I assist you today?")

    def test_04b_what_are_you_doing_is_small_talk_activity(self):
        res = self._reply("What are you doing?")
        self.assertEqual(res["classification"], "small_talk_activity")
        self.assertEqual(res["answer"], "I'm here and ready to help! What can I assist you with?")

    def test_05_thank_you_short_acknowledgement(self):
        res = self._reply("Thank you")
        self.assertEqual(res["classification"], "thanks")
        self.assertEqual(res["answer"], "You're welcome!")

    def test_06_bye_farewell(self):
        res = self._reply("Bye")
        self.assertEqual(res["classification"], "farewell")
        self.assertEqual(res["answer"], "Goodbye! Have a great day!")

    def test_07_08_09_plugin_queries_and_followups_unaffected(self):
        # "What is IFE?" goes to website_specific RAG path, not greeting
        res = self._reply("What is IFE?")
        self.assertEqual(res["classification"], "website_specific")
        self.assertIn("import facebook events", res["rewritten_query"].lower())

        # Follow-up retains plugin context
        hist = [
            {"role": "user", "content": "What is IFE?"},
            {"role": "assistant", "content": "Import Facebook Events imports Facebook events into WordPress."},
        ]
        res2 = self._reply("How do I configure it?", hist)
        self.assertEqual(res2["classification"], "website_specific")
        self.assertIn("Import Facebook Events", res2["rewritten_query"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
