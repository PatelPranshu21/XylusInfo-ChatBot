import logging
import re
from typing import Dict, Any, List
from backend.graph.state import ChatState
from backend.security.validation import sanitize_user_question
from backend.rag.retriever import tenant_retriever
from backend.rag.chain import groq_rag_service
from backend.rag.prompts import GREETING_RESPONSE

logger = logging.getLogger(__name__)

GREETING_PHRASES = {
    "hi", "hello", "hey", "greetings", "good morning", "good afternoon",
    "good evening", "howdy", "hi there", "hello there", "hey there",
}
WELLBEING_PHRASES = {
    "how are you", "how are you doing", "hows it going", "how is it going",
    "hi how are you", "hello how are you", "hey how are you",
    "hi how are you doing", "hello how are you doing", "hey how are you doing",
    "good morning how are you", "good afternoon how are you", "good evening how are you",
    "how have you been", "how are things",
}
ACTIVITY_PHRASES = {
    "what are you doing", "what are you up to", "whats up", "what is up", "whatcha doing",
}
THANKS_PHRASES = {
    "thanks", "thank you", "thank you so much", "thanks a lot", "thx",
    "ty", "appreciate it", "much appreciated", "great thanks", "ok thanks",
    "okay thanks", "thanks for your help", "thank you for your help",
}
FAREWELL_PHRASES = {
    "bye", "goodbye", "good bye", "see you", "see ya", "take care",
    "have a nice day", "have a great day", "bye bye", "talk later", "cya",
}
CONVERSATIONAL_INTENTS = {
    "greeting",
    "small_talk_wellbeing",
    "small_talk_activity",
    "thanks",
    "farewell",
}


def classify_conversational_intent(question: str) -> str:
    """
    Lightweight deterministic classifier for purely conversational messages
    (greetings, wellbeing/activity small talk, thank-you notes, farewells) so they
    never trigger RAG retrieval, repeat the initial greeting, or attach unrelated links.
    """
    clean_q = re.sub(r"[^\w\s]", "", (question or "").lower()).strip()
    clean_q = re.sub(r"\s+", " ", clean_q)
    if not clean_q:
        return "website_specific"
    if clean_q in GREETING_PHRASES:
        return "greeting"
    if clean_q in WELLBEING_PHRASES:
        return "small_talk_wellbeing"
    if clean_q in ACTIVITY_PHRASES:
        return "small_talk_activity"
    if clean_q in THANKS_PHRASES:
        return "thanks"
    if clean_q in FAREWELL_PHRASES:
        return "farewell"
    return "website_specific"


def validate_input_node(state: ChatState) -> Dict[str, Any]:
    """Node 1: Validate and sanitize the visitor question."""
    raw_question = state.get("user_question", "")
    try:
        sanitized = sanitize_user_question(raw_question)
        return {"user_question": sanitized, "error": None}
    except Exception as e:
        logger.warning(f"Input validation rejected question: {e}")
        return {
            "answer": "Your question could not be processed due to invalid or prohibited characters.",
            "error": str(e),
            "sources": [],
            "doc_images": [],
        }


def classify_and_rewrite_node(state: ChatState) -> Dict[str, Any]:
    """Node 2: Classify intent (greeting vs query) and rewrite follow-up questions."""
    question = state.get("user_question", "").strip()
    history = state.get("conversation_history", [])

    # Check for purely conversational intents (greetings, thanks, farewells)
    intent = classify_conversational_intent(question)
    if intent in CONVERSATIONAL_INTENTS:
        return {
            "classification": intent,
            "rewritten_query": question,
        }

    # Deterministic follow-up context merge + plugin alias/acronym expansion
    from backend.rag.plugin_aliases import merge_followup_context, resolve_plugin_reference

    ref = resolve_plugin_reference(question, history)
    if ref.get("ambiguous_candidates"):
        opts = ", ".join(ref["ambiguous_candidates"])
        return {
            "classification": "clarification",
            "rewritten_query": question,
            "answer": f"Could you clarify which plugin you are referring to: {opts}?",
            "sources": [],
            "doc_images": [],
        }

    merged = merge_followup_context(question, history)

    # Rewrite follow-up question if history exists (falls back safely to deterministic merged query)
    rewritten = groq_rag_service.rewrite_followup_question(
        user_question=merged,
        conversation_history=history,
    )
    return {
        "classification": "website_specific",
        "rewritten_query": rewritten or merged,
    }


def retrieve_context_node(state: ChatState) -> Dict[str, Any]:
    """Node 3: Execute tenant-isolated retrieval using rewritten query."""
    website_id = state.get("website_id", "")
    query = state.get("rewritten_query") or state.get("user_question", "")

    chunks = tenant_retriever.retrieve(
        website_id=website_id,
        query=query,
    )
    return {
        "retrieved_context": chunks,
    }


def generate_answer_node(state: ChatState) -> Dict[str, Any]:
    """Node 4: Synthesize grounded response using Groq LLM with context."""
    website_name = state.get("website_name", "the website")
    question = state.get("user_question", "")
    chunks = state.get("retrieved_context", [])
    history = state.get("conversation_history", [])
    system_override = state.get("system_prompt_override")
    industry = state.get("industry")
    chatbot_purpose = state.get("chatbot_purpose")
    response_tone = state.get("response_tone")
    escalation_contact = state.get("escalation_contact")
    business_rules = state.get("business_rules")

    answer, sources, call_meta = groq_rag_service.generate_answer_with_metadata(
        website_name=website_name,
        user_question=question,
        chunks=chunks,
        conversation_history=history,
        system_prompt_override=system_override,
        industry=industry,
        chatbot_purpose=chatbot_purpose,
        response_tone=response_tone,
        escalation_contact=escalation_contact,
        business_rules=business_rules,
    )
    doc_images = [] if call_meta.get("llm_error_code") else (call_meta.get("doc_images") or [])
    return {
        "answer": answer,
        "sources": sources,
        "doc_images": doc_images,
        "llm_error_code": call_meta.get("llm_error_code"),
        "llm_error_message": call_meta.get("llm_error_message"),
    }


def fallback_node(state: ChatState) -> Dict[str, Any]:
    """Node 5: Handle greetings, missing information, or out-of-scope interactions."""
    website_name = state.get("website_name", "our website")
    classification = state.get("classification", "")
    escalation = state.get("escalation_contact")

    if classification == "greeting":
        return {
            "answer": GREETING_RESPONSE,
            "sources": [],
            "doc_images": [],
        }

    if classification == "small_talk_wellbeing":
        return {
            "answer": "I'm doing well, thank you! How can I help you?",
            "sources": [],
            "doc_images": [],
        }

    if classification == "small_talk_activity":
        return {
            "answer": "I'm here and ready to help! What can I assist you with?",
            "sources": [],
            "doc_images": [],
        }

    if classification == "thanks":
        return {
            "answer": "You're welcome!",
            "sources": [],
            "doc_images": [],
        }

    if classification == "farewell":
        return {
            "answer": "Goodbye! Have a great day!",
            "sources": [],
            "doc_images": [],
        }

    # Missing information fallback
    fallback_text = f"I'm sorry, but that information is not available in the {website_name} knowledge base."
    if escalation and escalation.strip() and escalation.strip().lower() != "none":
        fallback_text += f" For further assistance, please contact: {escalation.strip()}."

    return {
        "answer": fallback_text,
        "sources": [],
        "doc_images": [],
    }
