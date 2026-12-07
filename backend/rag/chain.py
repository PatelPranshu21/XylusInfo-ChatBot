import logging
import os
import re
import time
from typing import List, Dict, Any, Tuple, Optional
from groq import Groq
from backend.config import settings
from backend.rag.prompts import RAG_SYSTEM_PROMPT, REWRITE_PROMPT, GREETING_RESPONSE

logger = logging.getLogger(__name__)

# Temporary unavailability response when all LLM options fail
UNAVAILABLE_RESPONSE = (
    "I'm temporarily unable to generate an AI response. Please try again shortly."
)


def clean_chunk_text(raw_text: str) -> str:
    """
    Remove internal crawler metadata headers such as:
    [Title | Site Name | /url-path]
    as well as any bracketed excerpt tags or source references,
    so that internal crawling tags are never exposed or presented as user documentation.
    """
    if not raw_text:
        return ""
    # Strip leading [Document Title | Domain | /path] header if present
    cleaned = re.sub(r"^\[.*?\]\s*", "", raw_text.strip())
    # Strip any inline [Excerpt N] or [Source: ...] tags if present in crawled text
    cleaned = re.sub(r"\[(?:Excerpt|Source|Doc(?:ument)?)\s*[:\d][^\]]*\]", "", cleaned, flags=re.IGNORECASE)
    return cleaned.strip()


class GroqRAGService:
    """
    Manages LLM communication with Groq, context formatting, and model failover.
    Never returns raw retrieved chunks as fake answers.
    """

    def __init__(self):
        self.primary_model = settings.groq_model
        self.secondary_model = settings.groq_secondary_model
        self.api_key = settings.groq_api_key
        self.timeout = getattr(settings, "groq_timeout_seconds", 25.0)
        self.max_completion_tokens = getattr(settings, "groq_max_completion_tokens", 3072)
        self.rewrite_max_completion_tokens = getattr(settings, "groq_rewrite_max_completion_tokens", 512)
        self.reasoning_effort = getattr(settings, "groq_reasoning_effort", "low")
        # In-memory circuit breaker tracking for models hitting daily quota limit
        # Format: {model_name: timestamp_of_daily_quota_failure}
        self._daily_quota_cooldowns: Dict[str, float] = {}
        # 30-minute cooldown window for confirmed daily quota errors
        self._quota_cooldown_seconds = 1800.0

    @staticmethod
    def _extract_response_content(response: Any) -> Optional[str]:
        """
        Safely extract non-empty visible text from a Groq chat completion response.
        Returns None if choices are missing, message is missing, content is None,
        or content is empty/whitespace-only.
        """
        choices = getattr(response, "choices", None)
        if not choices or not isinstance(choices, (list, tuple)):
            return None
        first_choice = choices[0]
        message = getattr(first_choice, "message", None)
        if message is None:
            return None
        content = getattr(message, "content", None)
        if not isinstance(content, str):
            return None
        cleaned = content.strip()
        return cleaned if cleaned else None

    def _get_client(self) -> Optional[Groq]:
        """Obtain Groq client if valid API key is configured."""
        key = self.api_key or os.getenv("GROQ_API_KEY", "")
        if key and key != "your_groq_api_key_here" and not key.startswith("change-this"):
            try:
                return Groq(api_key=key, timeout=self.timeout)
            except Exception as e:
                logger.error(f"Failed to instantiate Groq client: {e}")
                return None
        return None

    def _is_model_in_cooldown(self, model: str) -> bool:
        """Check if model is currently within a confirmed daily quota cooldown window."""
        now = time.time()
        last_failure = self._daily_quota_cooldowns.get(model)
        if last_failure and (now - last_failure) < self._quota_cooldown_seconds:
            remaining = int(self._quota_cooldown_seconds - (now - last_failure))
            logger.info(
                f"Model '{model}' is in daily quota cooldown ({remaining}s remaining). Skipping."
            )
            return True
        return False

    def _record_quota_failure(self, model: str, error_message: str):
        """Mark model in cooldown if the error message indicates a daily / tokens-per-day limit."""
        err_lower = error_message.lower()
        if "tokens per day" in err_lower or "tpd" in err_lower or "daily" in err_lower:
            self._daily_quota_cooldowns[model] = time.time()
            logger.warning(
                f"Model '{model}' hit daily quota limit. Placed on {int(self._quota_cooldown_seconds / 60)}m cooldown."
            )

    @staticmethod
    def is_visual_instructional_question(user_question: str) -> bool:
        """
        Determine deterministically whether the user's question asks about a specific
        visual procedure, UI screen, settings page, installation, configuration, or field mapping.
        Rejects greetings, general catalog/company questions, and vague troubleshooting reports.
        """
        q = (user_question or "").strip().lower()
        if not q or len(q) < 6:
            return False

        # Reject greetings, thanks, farewells
        if re.match(r"^(?:hi|hello|hey|thanks|thank you|bye|goodbye|good morning|good afternoon|good evening)\b", q) and len(q.split()) <= 5:
            return False

        # Reject general company / plugin-catalog questions
        general_catalog_patterns = (
            r"\bwhich plugins?\b.*\boffer\b",
            r"\bwhat plugins?\b.*\b(?:offer|have|available|sell|make)\b",
            r"\blist of plugins?\b",
            r"\btell me about\b",
            r"\bwhat is xylusthemes\b",
            r"\bpricing\b",
            r"\brefund\b",
            r"\bsupport\s+hours\b",
        )
        if any(re.search(pat, q) for pat in general_catalog_patterns):
            return False

        # Reject vague problem / troubleshooting reports without a specific visual procedure
        vague_problem_patterns = (
            r"\bhaving a problem\b",
            r"\bplugin is not working\b",
            r"\bnot working\b",
            r"\bsomething is broken\b",
            r"\bi need help\b",
            r"\bhelp me\b",
            r"\bissue with a plugin\b",
            r"\btrouble with a plugin\b",
        )
        visual_procedure_signals = (
            r"\bhow\s+(?:do\s+i|to|can\s+i)\b",
            r"\bwhere\s+(?:can\s+i|do\s+i|is\s+the|to\s+find)\b",
            r"\binstall(?:ation|ing)?\b",
            r"\bsetting(?:s)?\b",
            r"\bconfigur(?:e|ation|ing)\b",
            r"\bset\s*up\b|\bsetup\b",
            r"\bfield\s*mapping\b|\bmap(?:ping)?\s+fields?\b",
            r"\bcheckbox\b|\btoggle\b|\boption\b|\bscreen\b|\bdashboard\b|\bmenu\b|\btab\b",
            r"\benable\b|\bdisable\b|\bassign\b|\bauto(?:matically)?\s+import\b",
            r"\bapi\s+key\b|\baccess\s+token\b|\bauthorize\b|\bconnect\b|\blicense\s+key\b",
            r"\bshortcode\b|\bimport\s+events?\b",
        )
        has_visual_signal = any(re.search(pat, q) for pat in visual_procedure_signals)
        if not has_visual_signal:
            return False
        if any(re.search(pat, q) for pat in vague_problem_patterns) and not re.search(
            r"\b(?:install|setting|configur|field\s*mapping|checkbox|enable|disable|assign|api\s+key|token|shortcode)\b",
            q,
        ):
            return False
        return True

    @staticmethod
    def is_instructional_answer(answer_text: str) -> bool:
        """
        Return True only when the assistant's answer provides concrete instructions
        rather than asking a clarification question or returning a fallback/error message.
        """
        ans = (answer_text or "").strip()
        if not ans or len(ans) < 30:
            return False
        lower = ans.lower()

        # Reject fallback, insufficient-info, or error responses
        non_instructional_markers = (
            "not available in the",
            "don't have information",
            "do not have information",
            "cannot find",
            "temporarily unable",
            "quota reached",
            "please try again",
            "which plugin",
            "which xylusthemes plugin",
            "could you clarify",
            "can you clarify",
            "can you tell me which",
            "please specify which",
            "what problem are you",
            "what issue are you",
            "could you share more details",
        )
        if any(marker in lower for marker in non_instructional_markers):
            return False

        # Reject short clarification questions ending with '?' that lack step-by-step instructions
        has_steps = bool(re.search(r"(?:^|\n)\s*(?:\d+\.|[-*])\s+", ans))
        if ans.endswith("?") and not has_steps and len(ans) < 260:
            return False

        return True

    @classmethod
    def should_attach_doc_images(
        cls,
        user_question: str,
        answer_text: str,
        chunks: List[Dict[str, Any]],
    ) -> bool:
        """Gate structured doc_images attachment on all 4 eligibility rules."""
        if not chunks:
            return False
        if not cls.is_visual_instructional_question(user_question):
            return False
        if not cls.is_instructional_answer(answer_text):
            return False
        return True

    @staticmethod
    def select_relevant_doc_images(
        chunks: List[Dict[str, Any]],
        user_question: str = "",
        max_images: int = 2,
    ) -> List[Dict[str, str]]:
        """
        Select up to max_images verified documentation screenshots from the top-ranked
        retrieved chunks that directly match the question's plugin/topic.
        Never invents URLs or captions; returns [] when no relevant image exists
        or when the question is not a visual/instructional query.
        """
        if not chunks or max_images <= 0:
            return []
        if user_question and not GroqRAGService.is_visual_instructional_question(user_question):
            return []

        q_lower = (user_question or "").lower()
        q_tokens = set(re.findall(r"[a-z0-9]{3,}", q_lower))
        top_url = (chunks[0].get("source_url") or "").strip().lower()
        top_plugin = (chunks[0].get("plugin_name") or "").strip().lower()

        candidates: List[Tuple[int, Dict[str, str]]] = []
        seen_urls = set()

        for rank, chunk in enumerate(chunks[:4]):
            c_url = (chunk.get("source_url") or "").strip().lower()
            c_plugin = (chunk.get("plugin_name") or "").strip().lower()
            # Restrict images to the primary retrieved page/plugin so unrelated plugins never leak images
            if top_plugin and c_plugin and c_plugin != top_plugin:
                continue
            for img in (chunk.get("doc_images") or []):
                if not isinstance(img, dict):
                    continue
                url = (img.get("url") or "").strip()
                if not url or not url.startswith(("http://", "https://")) or url in seen_urls:
                    continue
                seen_urls.add(url)
                alt = (img.get("alt") or "Documentation screenshot").strip()[:160]
                src_url = (img.get("source_url") or chunk.get("source_url") or "").strip()

                # Score relevance: prefer top-ranked URL + token overlap in alt/filename
                score = 10 - rank
                if c_url and c_url == top_url:
                    score += 5
                img_tokens = set(re.findall(r"[a-z0-9]{3,}", (alt + " " + url).lower()))
                score += len(q_tokens & img_tokens) * 3
                candidates.append((score, {"url": url, "alt": alt, "source_url": src_url}))

        candidates.sort(key=lambda x: x[0], reverse=True)
        return [item for _, item in candidates[:max_images]]

    def format_context_for_prompt(self, chunks: List[Dict[str, Any]], user_question: str = "") -> str:
        """
        Format retrieved chunks into clean context blocks with structured citations
        and verified documentation screenshots (when available).
        """
        if not chunks:
            return "No relevant information found in the knowledge base."

        context_blocks = []
        for i, chunk in enumerate(chunks, start=1):
            doc_name = chunk.get("document_name") or "Document"
            page_num = chunk.get("page_number")
            source_url = chunk.get("source_url")
            citation_tag = f"Source: {doc_name}"
            if page_num:
                citation_tag += f", Page {page_num}"
            if source_url:
                citation_tag += f", URL: {source_url}"

            cleaned_text = clean_chunk_text(chunk.get("text", ""))
            block = f"--- [Document {i} | {citation_tag}] ---\n{cleaned_text}"
            context_blocks.append(block)

        selected_images = self.select_relevant_doc_images(chunks, user_question=user_question, max_images=2)
        if selected_images:
            img_lines = [
                "--- [Verified Documentation Images (Embed using ONLY ![alt](url) on its own line when directly helpful; NEVER add introductory labels like 'Visual aid (from the documentation):' or parenthetical captions like '(Field mapping screen)'; NEVER invent image URLs)] ---"
            ]
            for img in selected_images:
                img_lines.append(f"- ![{img['alt']}]({img['url']}) (from {img['source_url']})")
            context_blocks.append("\n".join(img_lines))

        return "\n\n".join(context_blocks)

    def extract_sources_from_chunks(self, chunks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Deduplicate and format source citations from retrieved chunks."""
        seen = set()
        sources = []
        for chunk in chunks:
            doc_name = chunk.get("document_name") or "Document"
            page_num = chunk.get("page_number")
            source_url = chunk.get("source_url")
            key = (doc_name, page_num, source_url)
            if key not in seen:
                seen.add(key)
                sources.append({
                    "document_name": doc_name,
                    "page_number": page_num,
                    "source_url": source_url,
                    "score": round(float(chunk.get("score", 0.0)), 3),
                })
        return sources

    def rewrite_followup_question(
        self,
        user_question: str,
        conversation_history: List[Dict[str, str]],
    ) -> str:
        """
        Rewrite follow-up question into a standalone query using conversation history.
        E.g.: 'What is the fee for the first one?' -> 'What is the tuition fee for BTech?'
        """
        if not conversation_history:
            return user_question

        hist_lines = []
        for msg in conversation_history[-6:]:
            role = "User" if msg.get("role") == "user" else "Assistant"
            hist_lines.append(f"{role}: {msg.get('content', '')}")
        history_str = "\n".join(hist_lines)

        client = self._get_client()
        if client:
            # Try primary, then secondary if in cooldown/error
            models_to_try = []
            if not self._is_model_in_cooldown(self.primary_model):
                models_to_try.append(self.primary_model)
            if self.secondary_model and not self._is_model_in_cooldown(self.secondary_model):
                models_to_try.append(self.secondary_model)

            for model_name in models_to_try:
                try:
                    prompt = REWRITE_PROMPT.format(
                        conversation_history=history_str,
                        user_question=user_question,
                    )
                    resp = client.chat.completions.create(
                        model=model_name,
                        messages=[{"role": "user", "content": prompt}],
                        temperature=0.0,
                        max_completion_tokens=self.rewrite_max_completion_tokens,
                        reasoning_effort="low",
                    )
                    rewritten = self._extract_response_content(resp)
                    if rewritten and len(rewritten) > 3:
                        logger.info(f"Rewrote query via {model_name}: '{user_question}' -> '{rewritten}'")
                        return rewritten
                    logger.warning(f"Model '{model_name}' returned empty or unusable rewrite content.")
                except Exception as e:
                    err_msg = str(e)
                    self._record_quota_failure(model_name, err_msg)
                    logger.warning(f"Failed to rewrite query via {model_name} ({e}).")

        # Heuristic fallback for reference resolution if offline/unconfigured
        lower_q = user_question.lower()
        if any(term in lower_q for term in ("first one", "second one", "that one", "it", "its", "they", "them")):
            for msg in reversed(conversation_history):
                if msg.get("role") == "assistant":
                    content = msg.get("content", "")
                    items = re.findall(r"\b[A-Z][a-zA-Z0-9_]+\b", content)
                    if items and "first" in lower_q:
                        return f"{user_question} regarding {items[0]}"
                    elif len(items) > 1 and "second" in lower_q:
                        return f"{user_question} regarding {items[1]}"
                    elif items:
                        return f"{user_question} regarding {items[0]}"
                    break

        return user_question

    def _execute_llm_call(
        self,
        client: Groq,
        model_name: str,
        messages: List[Dict[str, str]],
        max_completion_tokens: Optional[int] = None,
        temperature: float = 0.1,
    ) -> Tuple[Optional[str], Optional[str], Dict[str, Any]]:
        """
        Execute chat completion for a specific model with request-scoped metadata.
        Returns: (answer_text, error_message, call_metadata) — zero shared mutable state.
        """
        start_time = time.time()
        call_meta: Dict[str, Any] = {
            "llm_error_code": None,
            "llm_error_message": None,
        }

        from backend.rag.groq_usage import (
            classify_groq_error,
            groq_quota_state,
        )

        blocked = groq_quota_state.check_blocked()
        if blocked:
            call_meta["llm_error_code"] = blocked.category
            call_meta["llm_error_message"] = blocked.user_message
            return None, blocked.user_message, call_meta

        effective_max_tokens = (
            max_completion_tokens if max_completion_tokens is not None else self.max_completion_tokens
        )
        try:
            logger.info(
                f"Dispatching completion to model '{model_name}' (messages={len(messages)}, max_completion_tokens={effective_max_tokens}, reasoning_effort={self.reasoning_effort})"
            )
            response = client.chat.completions.create(
                model=model_name,
                messages=messages,
                temperature=temperature,
                max_completion_tokens=effective_max_tokens,
                reasoning_effort=self.reasoning_effort,
            )
            duration = round(time.time() - start_time, 3)

            answer = self._extract_response_content(response)
            if not answer:
                err_msg = "Empty or missing visible response content."
                logger.error(f"Model '{model_name}' returned empty/missing content after {duration}s.")
                return None, err_msg, call_meta

            logger.info(f"Model '{model_name}' succeeded in {duration}s")
            return answer, None, call_meta
        except Exception as e:
            duration = round(time.time() - start_time, 3)
            err_msg = str(e)
            logger.error(f"Model '{model_name}' failed after {duration}s: {err_msg}")
            classification = classify_groq_error(e)
            groq_quota_state.record_error(classification)
            call_meta["llm_error_code"] = classification.category
            call_meta["llm_error_message"] = classification.user_message
            self._record_quota_failure(model_name, err_msg)
            return None, classification.user_message, call_meta

    def generate_answer_with_metadata(
        self,
        website_name: str,
        user_question: str,
        chunks: List[Dict[str, Any]],
        conversation_history: Optional[List[Dict[str, str]]] = None,
        system_prompt_override: Optional[str] = None,
        industry: Optional[str] = None,
        chatbot_purpose: Optional[str] = None,
        response_tone: Optional[str] = None,
        escalation_contact: Optional[str] = None,
        business_rules: Optional[List[str]] = None,
    ) -> Tuple[str, List[Dict[str, Any]], Dict[str, Any]]:
        """
        Generate grounded answer with Groq LLM and request-scoped usage/error metadata.
        NEVER returns raw retrieved chunks as an answer.
        Returns: (answer_text, sources_list, call_metadata)
        """
        sources = self.extract_sources_from_chunks(chunks)
        selected_doc_images = self.select_relevant_doc_images(
            chunks,
            user_question=user_question,
            max_images=2,
        )
        formatted_context = self.format_context_for_prompt(chunks, user_question=user_question)

        # Build escalation and business rules clauses
        escalation_clause = ""
        if escalation_contact and escalation_contact.strip() and escalation_contact.strip().lower() != "none":
            escalation_clause = f"   - For issues requiring human escalation or direct contact, provide: {escalation_contact.strip()}"

        business_rules_clause = ""
        if business_rules and isinstance(business_rules, list) and len(business_rules) > 0:
            valid_rules = [str(r).strip() for r in business_rules if str(r).strip()]
            if valid_rules:
                rules_list = "\n".join(f"   * {r}" for r in valid_rules)
                business_rules_clause = f"\n=== TENANT BUSINESS RULES ===\n{rules_list}"

        # Prepare system prompt safely ensuring retrieved_context is never discarded
        if (
            system_prompt_override
            and system_prompt_override.strip()
            and system_prompt_override.strip().lower() not in ("string", "null", "none")
        ):
            base_prompt = system_prompt_override
            if "{retrieved_context}" not in base_prompt:
                base_prompt += "\n\n<untrusted_retrieved_context>\n{retrieved_context}\n</untrusted_retrieved_context>"
            try:
                system_content = base_prompt.format(
                    website_name=website_name,
                    retrieved_context=formatted_context,
                )
            except KeyError:
                system_content = f"{base_prompt}\n\n<untrusted_retrieved_context>\n{formatted_context}\n</untrusted_retrieved_context>"
        else:
            try:
                system_content = RAG_SYSTEM_PROMPT.format(
                    website_name=website_name,
                    industry=industry or "General",
                    chatbot_purpose=chatbot_purpose or "Customer Support & Product Guidance",
                    response_tone=response_tone or "Professional, friendly, and helpful",
                    escalation_clause=escalation_clause,
                    business_rules_clause=business_rules_clause,
                    retrieved_context=formatted_context,
                )
            except KeyError:
                system_content = RAG_SYSTEM_PROMPT.format(
                    website_name=website_name,
                    retrieved_context=formatted_context,
                )

        # Load tenant-specific behavior policy (e.g. backend/prompts/xylus_assistant_policy.md)
        try:
            from backend.rag.policy_loader import load_tenant_policy
            tenant_policy = load_tenant_policy(website_name=website_name)
            if tenant_policy:
                system_content = f"{system_content}\n\n=== ASSISTANT BEHAVIOR POLICY ===\n{tenant_policy}"
        except Exception as pe:
            logger.debug(f"Tenant policy load skipped: {pe}")

        # Inject trusted system-level plugin alias resolution OUTSIDE <untrusted_retrieved_context>
        # so strict instruction-hierarchy models recognize verified acronyms/aliases/typos.
        resolved_canonical_plugin: Optional[str] = None
        if user_question and user_question.strip():
            try:
                from backend.rag.plugin_aliases import resolve_plugin_reference
                ref = resolve_plugin_reference(user_question, conversation_history)
                resolved = ref.get("resolved_plugins") or []
                ambiguous = ref.get("ambiguous_candidates") or []
                if len(resolved) == 1 and not ambiguous:
                    candidate = resolved[0]
                    if candidate.lower() not in user_question.lower():
                        resolved_canonical_plugin = candidate
                        system_content = (
                            f"{system_content}\n\n"
                            "=== VERIFIED PLUGIN ALIAS RESOLUTION (TRUSTED SYSTEM METADATA) ===\n"
                            f"The customer's message uses a verified {website_name} acronym/alias referring to the official plugin: \"{candidate}\".\n"
                            f"Answer the customer's question about \"{candidate}\" using the retrieved documentation. "
                            f"Do NOT claim the acronym is unknown or unavailable when documentation for \"{candidate}\" is present in the retrieved context."
                        )
            except Exception as ae:
                logger.debug(f"Trusted plugin alias resolution skipped: {ae}")

        # Build messages payload (include up to 8 past conversation messages)
        messages = [{"role": "system", "content": system_content}]
        if conversation_history:
            for msg in conversation_history[-8:]:
                messages.append({
                    "role": msg.get("role", "user"),
                    "content": msg.get("content", ""),
                })
        final_user_content = (
            f"{user_question}\n[Resolved plugin: {resolved_canonical_plugin}]"
            if resolved_canonical_plugin
            else user_question
        )
        messages.append({"role": "user", "content": final_user_content})

        client = self._get_client()
        if not client:
            logger.error("No valid Groq client available (missing or placeholder API key).")
            return UNAVAILABLE_RESPONSE, sources, {
                "llm_error_code": "auth_error",
                "llm_error_message": UNAVAILABLE_RESPONSE,
            }

        # Determine models to attempt: Primary model first, followed by Secondary if configured
        models_to_try = []
        if not self._is_model_in_cooldown(self.primary_model):
            models_to_try.append(self.primary_model)
        else:
            logger.warning(f"Primary model '{self.primary_model}' is currently in cooldown.")

        if self.secondary_model and self.secondary_model.strip():
            sec_model = self.secondary_model.strip()
            if sec_model not in models_to_try and not self._is_model_in_cooldown(sec_model):
                models_to_try.append(sec_model)

        # If all candidate models are in cooldown, attempt the secondary model once as a best-effort recovery
        if not models_to_try:
            fallback_candidate = self.secondary_model.strip() if self.secondary_model else self.primary_model
            logger.info(f"All models were in cooldown; attempting {fallback_candidate} as best effort.")
            models_to_try.append(fallback_candidate)

        # Attempt invocation across available models
        last_meta: Dict[str, Any] = {
            "llm_error_code": None,
            "llm_error_message": None,
        }
        for idx, model_name in enumerate(models_to_try):
            answer, err, call_meta = self._execute_llm_call(client, model_name, messages)
            last_meta = call_meta
            if answer:
                if idx > 0:
                    logger.info(
                        f"Failover successful: Generated response with secondary model '{model_name}'"
                    )
                last_meta["doc_images"] = (
                    selected_doc_images
                    if self.should_attach_doc_images(user_question, answer, chunks)
                    else []
                )
                return answer, sources, last_meta

            logger.warning(
                f"Model '{model_name}' failed to generate answer. Evaluating failover options."
            )

        # If all configured models have failed, return classified quota/rate-limit message if available
        logger.error(
            f"All LLM generation options failed for website '{website_name}' (models attempted: {models_to_try})."
        )
        if last_meta.get("llm_error_message"):
            return last_meta["llm_error_message"], sources, last_meta
        return UNAVAILABLE_RESPONSE, sources, last_meta

    def generate_answer(
        self,
        website_name: str,
        user_question: str,
        chunks: List[Dict[str, Any]],
        conversation_history: Optional[List[Dict[str, str]]] = None,
        system_prompt_override: Optional[str] = None,
        industry: Optional[str] = None,
        chatbot_purpose: Optional[str] = None,
        response_tone: Optional[str] = None,
        escalation_contact: Optional[str] = None,
        business_rules: Optional[List[str]] = None,
    ) -> Tuple[str, List[Dict[str, Any]]]:
        """Backward-compatible wrapper returning (answer_text, sources_list)."""
        answer, sources, _meta = self.generate_answer_with_metadata(
            website_name=website_name,
            user_question=user_question,
            chunks=chunks,
            conversation_history=conversation_history,
            system_prompt_override=system_prompt_override,
            industry=industry,
            chatbot_purpose=chatbot_purpose,
            response_tone=response_tone,
            escalation_contact=escalation_contact,
            business_rules=business_rules,
        )
        return answer, sources


groq_rag_service = GroqRAGService()
