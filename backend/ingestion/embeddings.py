import logging
import math
import hashlib
import re
import threading
from typing import Dict, Any, List, Optional
from backend.config import settings

logger = logging.getLogger(__name__)


class EmbeddingService:
    """Generates 384-dimensional dense embeddings using sentence-transformers/all-MiniLM-L6-v2."""

    def __init__(self, model_name: Optional[str] = None):
        self.model_name = model_name or settings.embedding_model
        self.embedding_dim = settings.embedding_dim
        self._model = None
        self._mock_mode = False
        self._load_lock = threading.Lock()
        self._ready = False
        self._loading = False
        self._startup_error: Optional[str] = None

    @property
    def is_ready(self) -> bool:
        return self._ready

    def get_readiness(self) -> Dict[str, Any]:
        return {
            "ready": self._ready,
            "loading": self._loading,
            "model": self.model_name,
            "mock_mode": self._mock_mode,
            "error": self._startup_error,
        }

    def warm_up(self) -> bool:
        """
        Thread-safe pre-warm of the local SentenceTransformer model during startup.
        Runs safely inside asyncio.to_thread without blocking the FastAPI event loop.
        """
        with self._load_lock:
            if self._ready:
                return True
            self._loading = True
            self._startup_error = None
            try:
                from sentence_transformers import SentenceTransformer
                logger.info(f"Pre-warming local embedding model '{self.model_name}'...")
                self._model = SentenceTransformer(self.model_name)
                self._model.encode("warmup", convert_to_numpy=True, normalize_embeddings=True)
                self._mock_mode = False
                self._ready = True
                logger.info(f"Embedding model '{self.model_name}' pre-warmed and ready.")
                return True
            except Exception as e:
                self._startup_error = str(e)
                logger.warning(
                    f"Failed to pre-warm SentenceTransformer ({e}). Falling back to deterministic embedding provider."
                )
                self._mock_mode = True
                self._ready = True
                return False
            finally:
                self._loading = False

    @property
    def model(self):
        if self._model is None and not self._mock_mode:
            self.warm_up()
        return self._model

    def _deterministic_embedding(self, text: str) -> List[float]:
        """
        Produce a normalized 384-dim term-frequency hashing vector.
        Preserves lexical and semantic keyword overlap between queries and documents
        as a fallback when native neural network DLLs are blocked by OS security policy.
        """
        vec = [0.0] * self.embedding_dim
        if not text:
            return vec

        # Tokenize words
        words = re.findall(r"\b\w+\b", text.lower())
        if not words:
            return vec

        for word in words:
            # Map word to deterministic bucket index in [0, embedding_dim)
            h = int(hashlib.md5(word.encode("utf-8")).hexdigest()[:8], 16) % self.embedding_dim
            # Also hash character bigrams for subword/spelling robustness
            vec[h] += 1.0
            if len(word) >= 3:
                for i in range(len(word) - 2):
                    trigram = word[i : i + 3]
                    th = int(hashlib.md5(trigram.encode("utf-8")).hexdigest()[:8], 16) % self.embedding_dim
                    vec[th] += 0.3

        # L2 normalize vector
        norm = math.sqrt(sum(x * x for x in vec)) or 1.0
        return [x / norm for x in vec]

    def embed_query(self, text: str) -> List[float]:
        """Generate embedding vector for a user query."""
        if not text or not text.strip():
            return [0.0] * self.embedding_dim

        if self.model is not None and not self._mock_mode:
            try:
                embedding = self.model.encode(text.strip(), convert_to_numpy=True, normalize_embeddings=True)
                return embedding.tolist()
            except Exception as e:
                logger.error(f"Inference error in SentenceTransformer: {e}")
                return self._deterministic_embedding(text)
        return self._deterministic_embedding(text)

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        """Generate embedding vectors for a list of document chunk texts."""
        if not texts:
            return []

        cleaned_texts = [t.strip() if t else " " for t in texts]

        if self.model is not None and not self._mock_mode:
            try:
                embeddings = self.model.encode(
                    cleaned_texts,
                    batch_size=32,
                    show_progress_bar=False,
                    convert_to_numpy=True,
                    normalize_embeddings=True,
                )
                return [emb.tolist() for emb in embeddings]
            except Exception as e:
                logger.error(f"Inference error in batch SentenceTransformer: {e}")
                return [self._deterministic_embedding(t) for t in cleaned_texts]

        return [self._deterministic_embedding(t) for t in cleaned_texts]


# Singleton instance
embedding_service = EmbeddingService()
