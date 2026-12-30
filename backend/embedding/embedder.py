"""Embedding layer abstraction supporting SentenceTransformers, OpenAI, and offline fallback."""

from __future__ import annotations

from abc import ABC, abstractmethod
import hashlib
import math
import re
import threading
from typing import Sequence

import numpy as np


class BaseEmbedder(ABC):
    """Produces L2-normalized dense embeddings for batched texts."""

    dimension: int
    model_name: str

    @abstractmethod
    def embed_documents(self, texts: Sequence[str], batch_size: int = 32) -> np.ndarray:
        """Return float32 array of shape (len(texts), dimension), L2-normalized."""

    @abstractmethod
    def embed_query(self, query: str) -> np.ndarray:
        """Return float32 array of shape (dimension,), L2-normalized."""


class SentenceTransformerEmbedder(BaseEmbedder):
    """Batch embedder powered by SentenceTransformers (default: all-MiniLM-L6-v2)."""

    def __init__(self, model_name: str = "all-MiniLM-L6-v2") -> None:
        self.model_name = model_name
        self._model = None
        self._lock = threading.Lock()
        self.dimension = 384

    def _load(self):
        if self._model is None:
            with self._lock:
                if self._model is None:
                    from sentence_transformers import SentenceTransformer

                    model = SentenceTransformer(self.model_name)
                    if hasattr(model, "get_embedding_dimension"):
                        self.dimension = int(model.get_embedding_dimension())
                    else:
                        self.dimension = int(model.get_sentence_embedding_dimension())
                    self._model = model
        return self._model

    def embed_documents(self, texts: Sequence[str], batch_size: int = 32) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dimension), dtype=np.float32)
        model = self._load()
        vecs = model.encode(
            list(texts),
            batch_size=batch_size,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return np.asarray(vecs, dtype=np.float32)

    def embed_query(self, query: str) -> np.ndarray:
        model = self._load()
        vec = model.encode(
            [query],
            normalize_embeddings=True,
            show_progress_bar=False,
        )[0]
        return np.asarray(vec, dtype=np.float32)


class OpenAIEmbedder(BaseEmbedder):
    """Optional OpenAI embedding provider (requires OPENAI_API_KEY and openai package)."""

    def __init__(
        self,
        api_key: str,
        model_name: str = "text-embedding-3-small",
        dimension: int = 1536,
    ) -> None:
        self.api_key = api_key
        self.model_name = model_name
        self.dimension = dimension
        self._client = None

    def _get_client(self):
        if self._client is None:
            from openai import OpenAI

            self._client = OpenAI(api_key=self.api_key)
        return self._client

    def embed_documents(self, texts: Sequence[str], batch_size: int = 64) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dimension), dtype=np.float32)
        client = self._get_client()
        all_vecs: list[list[float]] = []
        for i in range(0, len(texts), batch_size):
            batch = list(texts[i : i + batch_size])
            resp = client.embeddings.create(model=self.model_name, input=batch)
            all_vecs.extend([item.embedding for item in resp.data])
        arr = np.asarray(all_vecs, dtype=np.float32)
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return arr / norms

    def embed_query(self, query: str) -> np.ndarray:
        return self.embed_documents([query])[0]


class HashFallbackEmbedder(BaseEmbedder):
    """Deterministic feature-hashing embedder for air-gapped environments/unit tests."""

    def __init__(self, dimension: int = 384) -> None:
        self.dimension = dimension
        self.model_name = "hash-fallback-v1"

    def _encode_one(self, text: str) -> np.ndarray:
        vec = np.zeros(self.dimension, dtype=np.float32)
        tokens = re.findall(r"[a-z0-9]+", text.lower())
        if not tokens:
            return vec
        for tok in tokens:
            for feat in (tok, f"pre:{tok[:4]}", f"suf:{tok[-4:]}"):
                digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
                idx = int.from_bytes(digest[:4], "little") % self.dimension
                sign = 1.0 if (digest[4] & 1) == 0 else -1.0
                weight = 1.0 / (1.0 + math.log1p(len(tok)))
                vec[idx] += sign * (1.0 + weight)
        norm = float(np.linalg.norm(vec))
        if norm > 0:
            vec /= norm
        return vec

    def embed_documents(self, texts: Sequence[str], batch_size: int = 32) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dimension), dtype=np.float32)
        return np.vstack([self._encode_one(t) for t in texts]).astype(np.float32)

    def embed_query(self, query: str) -> np.ndarray:
        return self._encode_one(query)


def build_embedder(
    provider: str,
    model_name: str,
    openai_api_key: str = "",
    dimension: int = 384,
) -> BaseEmbedder:
    if provider == "openai":
        if not openai_api_key:
            raise ValueError("OPENAI_API_KEY is required when EMBEDDING_PROVIDER=openai.")
        return OpenAIEmbedder(api_key=openai_api_key, model_name=model_name, dimension=dimension)
    if provider == "hash_fallback":
        return HashFallbackEmbedder(dimension=dimension)
    return SentenceTransformerEmbedder(model_name=model_name)
