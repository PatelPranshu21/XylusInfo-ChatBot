from typing import List, Dict, Any, Optional
from typing_extensions import TypedDict


class ChatState(TypedDict, total=False):
    website_id: str
    website_name: str
    session_id: str
    user_question: str
    rewritten_query: str
    conversation_history: List[Dict[str, str]]
    retrieved_context: List[Dict[str, Any]]
    classification: str  # "greeting", "website_specific", "out_of_scope"
    answer: str
    sources: List[Dict[str, Any]]
    doc_images: List[Dict[str, str]]
    system_prompt_override: Optional[str]
    industry: Optional[str]
    chatbot_purpose: Optional[str]
    response_tone: Optional[str]
    escalation_contact: Optional[str]
    business_rules: Optional[List[str]]
    llm_error_code: Optional[str]
    llm_error_message: Optional[str]
    error: Optional[str]
