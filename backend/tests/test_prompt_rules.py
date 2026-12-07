import pytest
from backend.rag.prompts import ADVANCED_RAG_SYSTEM_PROMPT


def test_system_prompt_contains_critical_rules():
    prompt = ADVANCED_RAG_SYSTEM_PROMPT.format(
        website_name="XylusThemes",
        industry="WordPress Plugins & Themes",
        chatbot_purpose="Product Guidance",
        response_tone="Professional",
        escalation_clause="",
        business_rules_clause="",
        retrieved_context="Test context",
    )

    # 1. No raw boilerplate meta-openers rule
    assert "NEVER begin your responses with repetitive meta-phrases" in prompt
    assert "Based on the documentation" in prompt

    # 2. Strict troubleshooting rule
    assert "SPECIAL TROUBLESHOOTING & FAILURE INQUIRIES RULE" in prompt
    assert "NEVER repeat basic setup instructions as if they were troubleshooting steps" in prompt
    assert "EXPLICITLY state that the documentation does not specify troubleshooting reasons or fixes" in prompt

    # 3. Clean formatting and shortcode rule
    assert "Always format shortcodes, file names, API keys, URLs, and settings in inline code" in prompt
    assert "Never expose raw chunk IDs, excerpt labels" in prompt
