"""Text embeddings for meaning-based search (Playbook Cards, creatives), cached on disk.

    from core.knowledge.embed import Embedder
    e = Embedder(cache=Path("knowledge/playbooks/meta/.embeddings.json"))
    vecs = e.embed(["festive season budget plan"], task="RETRIEVAL_QUERY")   # unit vectors, or None

Gemini `gemini-embedding-001`. The key comes from GEMINI_API_KEY or the nearest .env above this repo (never
printed or stored). Without a key, or if the API fails, `embed` returns None and callers fall back to keyword
search only, so nothing breaks offline.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path

import httpx
import numpy as np

API = "https://generativelanguage.googleapis.com/v1beta"
MODEL = "gemini-embedding-001"
DIM = 768
BATCH = 100  # the API's own per-request maximum


def api_key(start: Path | None = None) -> str | None:
    if os.environ.get("GEMINI_API_KEY"):
        return os.environ["GEMINI_API_KEY"].strip()
    for d in [(start or Path(__file__)).resolve(), *(start or Path(__file__)).resolve().parents]:
        env = d / ".env"
        if env.is_file():
            for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("GEMINI_API_KEY="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None


# The parsed cache file (several MB), kept while the file is unchanged: path -> ((change time, size), dict).
_DISK: dict = {}
_DISK_LOCK = threading.Lock()


def _read_cache(cache: Path) -> dict:
    try:
        st = cache.stat()
    except OSError:
        return {}
    sig = (st.st_mtime_ns, st.st_size)
    with _DISK_LOCK:
        hit = _DISK.get(str(cache))
    if hit and hit[0] == sig:
        return hit[1]
    try:
        d = json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        d = {}
    d = d if isinstance(d, dict) else {}
    with _DISK_LOCK:
        _DISK[str(cache)] = (sig, d)
    return d


class Embedder:
    def __init__(self, cache: Path | None = None, key: str | None = None):
        self.key = key or api_key()
        self.cache_path = cache
        # a copy of the shared parsed file, so new entries stay with this embedder until it writes them
        self.cache: dict[str, list[float]] = dict(_read_cache(cache)) if cache else {}
        self.failed = False

    @staticmethod
    def _k(text: str, task: str) -> str:
        return hashlib.sha256(f"{MODEL}|{DIM}|{task}|{text}".encode()).hexdigest()

    def embed(self, texts: list[str], task: str = "RETRIEVAL_DOCUMENT") -> np.ndarray | None:
        keys = [self._k(t, task) for t in texts]
        todo = [(k, t) for k, t in zip(keys, texts) if k not in self.cache]
        if todo:
            if not self.key or self.failed:
                return None
            try:
                for i in range(0, len(todo), BATCH):
                    part = todo[i:i + BATCH]
                    body = {"requests": [{"model": f"models/{MODEL}", "content": {"parts": [{"text": t[:8000]}]},
                                          "taskType": task, "outputDimensionality": DIM} for _, t in part]}
                    r = httpx.post(f"{API}/models/{MODEL}:batchEmbedContents", json=body, timeout=120,
                                   headers={"x-goog-api-key": self.key})
                    r.raise_for_status()
                    for (k, _), e in zip(part, r.json()["embeddings"]):
                        self.cache[k] = e["values"]
            except (httpx.HTTPError, KeyError, ValueError):
                self.failed = True
                return None
            if self.cache_path:
                self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                self.cache_path.write_text(json.dumps(self.cache), encoding="utf-8")
        m = np.array([self.cache[k] for k in keys], dtype=float)
        n = np.linalg.norm(m, axis=1, keepdims=True)
        return m / np.where(n == 0, 1, n)
