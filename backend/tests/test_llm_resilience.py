import pytest
from unittest.mock import MagicMock, patch
from backend.rag.chain import GroqRAGService, UNAVAILABLE_RESPONSE, clean_chunk_text


def test_clean_chunk_text():
    raw = "[My Submissions (Front-End Dashboard) | Xylus Themes Documentation | /docs/my-submissions]\nThis is the actual documentation body."
    cleaned = clean_chunk_text(raw)
    assert cleaned == "This is the actual documentation body."
    assert "[My Submissions" not in cleaned

    normal = "Standard text without bracket header."
    assert clean_chunk_text(normal) == normal


def test_primary_model_succeeds():
    service = GroqRAGService()
    mock_client = MagicMock()
    mock_choice = MagicMock()
    mock_choice.message.content = "Here is the exact answer."
    mock_response = MagicMock(choices=[mock_choice], usage=MagicMock(completion_tokens=10, total_tokens=50))
    mock_client.chat.completions.create.return_value = mock_response

    with patch.object(service, "_get_client", return_value=mock_client):
        chunks = [{"text": "Sample context", "document_name": "Doc 1"}]
        answer, sources = service.generate_answer(
            website_name="TestSite",
            user_question="What is the shortcode?",
            chunks=chunks,
        )

        assert answer == "Here is the exact answer."
        assert len(sources) == 1
        assert sources[0]["document_name"] == "Doc 1"
        assert mock_client.chat.completions.create.call_count == 1
        # Called with primary model
        call_kwargs = mock_client.chat.completions.create.call_args[1]
        assert call_kwargs["model"] == service.primary_model


def test_primary_model_fails_secondary_model_succeeds():
    service = GroqRAGService()
    service.secondary_model = "llama-3.3-70b-versatile"
    mock_client = MagicMock()

    # Primary fails with 429 daily rate limit, secondary succeeds
    def side_effect(*args, **kwargs):
        if kwargs.get("model") == service.primary_model:
            raise Exception("Rate limit reached for model openai/gpt-oss-120b on tokens per day (TPD)")
        mock_choice = MagicMock()
        mock_choice.message.content = "Secondary model generated answer."
        return MagicMock(choices=[mock_choice], usage=MagicMock(completion_tokens=15, total_tokens=60))

    mock_client.chat.completions.create.side_effect = side_effect

    with patch.object(service, "_get_client", return_value=mock_client):
        chunks = [{"text": "Sample context", "document_name": "Doc 1"}]
        answer, sources = service.generate_answer(
            website_name="TestSite",
            user_question="How to configure?",
            chunks=chunks,
        )

        assert answer == "Secondary model generated answer."
        assert mock_client.chat.completions.create.call_count == 2
        # Verify primary was placed on cooldown
        assert service._is_model_in_cooldown(service.primary_model) is True


def test_both_models_fail_returns_graceful_unavailable():
    service = GroqRAGService()
    mock_client = MagicMock()
    mock_client.chat.completions.create.side_effect = Exception("Groq connection timeout")

    with patch.object(service, "_get_client", return_value=mock_client):
        chunks = [{"text": "[Internal Header]\nRaw documentation chunk", "document_name": "Doc 1"}]
        answer, sources = service.generate_answer(
            website_name="TestSite",
            user_question="Question that fails",
            chunks=chunks,
        )

        # MUST NEVER return raw chunk as answer
        assert answer == UNAVAILABLE_RESPONSE
        assert "Raw documentation chunk" not in answer
        assert "[Internal Header]" not in answer
        # Sources are still retained for user context
        assert len(sources) == 1


def test_invalid_or_missing_api_key_returns_graceful_unavailable():
    service = GroqRAGService()
    with patch.object(service, "_get_client", return_value=None):
        chunks = [{"text": "Raw documentation chunk", "document_name": "Doc 1"}]
        answer, sources = service.generate_answer(
            website_name="TestSite",
            user_question="Question without client",
            chunks=chunks,
        )

        assert answer == UNAVAILABLE_RESPONSE
        assert "Raw documentation chunk" not in answer
