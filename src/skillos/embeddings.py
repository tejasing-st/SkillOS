"""Embedding engines.

* `sentence-transformers` (default) - local model, no API calls.
* `hashing` - dependency-free bag-of-words hashing. Not semantic; used by the test
  suite and as an offline smoke-test engine. Never the default.
"""

from __future__ import annotations

import hashlib
import os
import re
from typing import Protocol

import numpy as np

TOKEN_RE = re.compile(r"[a-z0-9]+")


class Embedder(Protocol):
    name: str
    dim: int

    def encode(self, texts: list[str]) -> np.ndarray: ...


def _normalize(m: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return (m / norms).astype(np.float32)


class SentenceTransformerEmbedder:
    def __init__(self, model_name: str):
        os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
        os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
        os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
        os.environ.setdefault("HF_HUB_VERBOSITY", "error")
        try:
            import huggingface_hub
            import transformers

            transformers.logging.set_verbosity_error()
            transformers.logging.disable_progress_bar()
            huggingface_hub.utils.logging.set_verbosity_error()
        except Exception:  # pragma: no cover - best effort quieting
            pass
        from sentence_transformers import SentenceTransformer

        self.name = f"sentence-transformers:{model_name}"
        try:
            # Use the local cache when present: no network call, works offline.
            self._model = SentenceTransformer(model_name, local_files_only=True)
        except Exception:
            self._model = SentenceTransformer(model_name)  # first run: download (~90 MB)
        get_dim = getattr(self._model, "get_embedding_dimension", None) or self._model.get_sentence_embedding_dimension
        self.dim = int(get_dim())

    def encode(self, texts: list[str]) -> np.ndarray:
        vecs = self._model.encode(texts, normalize_embeddings=True, show_progress_bar=False, convert_to_numpy=True)
        return np.asarray(vecs, dtype=np.float32)


class HashingEmbedder:
    def __init__(self, dim: int = 384):
        self.name = f"hashing:{dim}"
        self.dim = dim

    def _bucket(self, token: str) -> int:
        return int.from_bytes(hashlib.md5(token.encode()).digest()[:4], "little") % self.dim

    def encode(self, texts: list[str]) -> np.ndarray:
        m = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            toks = TOKEN_RE.findall(text.lower())
            for tok in toks:
                m[row, self._bucket(tok)] += 1.0
            for a, b in zip(toks, toks[1:]):
                m[row, self._bucket(f"{a}_{b}")] += 0.5
        return _normalize(m)


_CACHE: dict[str, Embedder] = {}


def get_embedder(kind: str, model_name: str) -> Embedder:
    key = f"{kind}:{model_name}"
    if key not in _CACHE:
        if kind == "hashing":
            _CACHE[key] = HashingEmbedder()
        elif kind == "sentence-transformers":
            _CACHE[key] = SentenceTransformerEmbedder(model_name)
        else:
            raise ValueError(f"unknown embedder {kind!r} (use 'sentence-transformers' or 'hashing')")
    return _CACHE[key]
