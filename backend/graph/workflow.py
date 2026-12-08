import logging
from typing import Dict, Any, Optional
from langgraph.graph import StateGraph, END

from backend.graph.state import ChatState
from backend.graph.nodes import (
    validate_input_node,
    classify_and_rewrite_node,
    retrieve_context_node,
    generate_answer_node,
    fallback_node,
)

logger = logging.getLogger(__name__)


try:
    from langgraph.graph import StateGraph, END
    _use_native_langgraph = True
except Exception as e:
    logger.warning(f"Native langgraph import unavailable ({e}), using graph engine fallback.")
    _use_native_langgraph = False
    END = "__end__"


def route_after_validation(state: ChatState) -> str:
    if state.get("error"):
        return END
    return "classify_and_rewrite"


def route_after_classification(state: ChatState) -> str:
    if state.get("classification") in (
        "greeting",
        "small_talk_wellbeing",
        "small_talk_activity",
        "thanks",
        "farewell",
    ):
        return "fallback"
    return "retrieve_context"


def route_after_retrieval(state: ChatState) -> str:
    chunks = state.get("retrieved_context", [])
    if not chunks:
        return "fallback"
    return "generate_answer"


def create_chatbot_graph():
    """Build and compile the conversational RAG LangGraph workflow."""
    if _use_native_langgraph:
        workflow = StateGraph(ChatState)

        # Add workflow nodes
        workflow.add_node("validate_input", validate_input_node)
        workflow.add_node("classify_and_rewrite", classify_and_rewrite_node)
        workflow.add_node("retrieve_context", retrieve_context_node)
        workflow.add_node("generate_answer", generate_answer_node)
        workflow.add_node("fallback", fallback_node)

        # Entry point
        workflow.set_entry_point("validate_input")

        # Conditional routing
        workflow.add_conditional_edges(
            "validate_input",
            route_after_validation,
            {
                "classify_and_rewrite": "classify_and_rewrite",
                END: END,
            },
        )

        workflow.add_conditional_edges(
            "classify_and_rewrite",
            route_after_classification,
            {
                "fallback": "fallback",
                "retrieve_context": "retrieve_context",
            },
        )

        workflow.add_conditional_edges(
            "retrieve_context",
            route_after_retrieval,
            {
                "generate_answer": "generate_answer",
                "fallback": "fallback",
            },
        )

        workflow.add_edge("generate_answer", END)
        workflow.add_edge("fallback", END)

        return workflow.compile()
    else:
        # Fallback graph runner executing identical LangGraph nodes and conditional edges
        class FallbackGraph:
            def invoke(self, state: ChatState) -> ChatState:
                current_state = dict(state)
                # Node 1: validate_input
                v_res = validate_input_node(current_state)
                current_state.update(v_res)
                if route_after_validation(current_state) == END:
                    return current_state

                # Node 2: classify_and_rewrite
                c_res = classify_and_rewrite_node(current_state)
                current_state.update(c_res)

                next_node = route_after_classification(current_state)
                if next_node == "fallback":
                    f_res = fallback_node(current_state)
                    current_state.update(f_res)
                    return current_state

                # Node 3: retrieve_context
                r_res = retrieve_context_node(current_state)
                current_state.update(r_res)

                next_node = route_after_retrieval(current_state)
                if next_node == "fallback":
                    f_res = fallback_node(current_state)
                    current_state.update(f_res)
                    return current_state

                # Node 4: generate_answer
                g_res = generate_answer_node(current_state)
                current_state.update(g_res)
                return current_state

        return FallbackGraph()


# Compiled graph instance
chatbot_graph = create_chatbot_graph()


def run_chatbot_workflow(
    website_id: str,
    website_name: str,
    session_id: str,
    user_question: str,
    conversation_history: Optional[list] = None,
    system_prompt_override: Optional[str] = None,
    industry: Optional[str] = None,
    chatbot_purpose: Optional[str] = None,
    response_tone: Optional[str] = None,
    escalation_contact: Optional[str] = None,
    business_rules: Optional[list] = None,
) -> Dict[str, Any]:
    """Execute the full LangGraph conversation flow and return final state."""
    initial_state: ChatState = {
        "website_id": str(website_id),
        "website_name": website_name,
        "session_id": session_id,
        "user_question": user_question,
        "conversation_history": conversation_history or [],
        "system_prompt_override": system_prompt_override,
        "industry": industry or "General",
        "chatbot_purpose": chatbot_purpose or "Customer Support & Product Guidance",
        "response_tone": response_tone or "Professional, friendly, and helpful",
        "escalation_contact": escalation_contact,
        "business_rules": business_rules or [],
    }

    final_state = chatbot_graph.invoke(initial_state)
    return {
        "answer": final_state.get("answer", ""),
        "sources": final_state.get("sources", []),
        "doc_images": final_state.get("doc_images", []),
        "rewritten_query": final_state.get("rewritten_query", user_question),
        "classification": final_state.get("classification", "website_specific"),
        "llm_error_code": final_state.get("llm_error_code"),
    }
