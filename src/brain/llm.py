"""Tiny client for the local Ollama server (no extra dependencies).

Anything that routes takes an object with `embed()` and `chat_json()`, so tests
can pass a fake and a future Claude backend can slot in with the same shape.
"""

from __future__ import annotations

import json
import math
import urllib.error
import urllib.request
from typing import Protocol


class LLM(Protocol):
    def embed(self, texts: list[str], kind: str) -> list[list[float]]: ...
    def chat_json(self, system: str, user: str, schema: dict) -> dict: ...


class Ollama:
    def __init__(self, chat_model: str, embed_model: str, host: str = "http://localhost:11434"):
        self.chat_model, self.embed_model, self.host = chat_model, embed_model, host.rstrip("/")

    def _post(self, path: str, payload: dict, timeout: float = 300) -> dict:
        req = urllib.request.Request(
            self.host + path,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())

    def available(self) -> bool:
        try:
            with urllib.request.urlopen(self.host + "/api/tags", timeout=3) as r:
                names = {m["name"] for m in json.loads(r.read())["models"]}
        except (urllib.error.URLError, OSError, KeyError, ValueError):
            return False
        want = {self.chat_model, self.embed_model}
        return all(w in names or f"{w}:latest" in names for w in want)

    def embed(self, texts: list[str], kind: str) -> list[list[float]]:
        # EmbeddingGemma expects task prompts: queries vs documents.
        if kind == "query":
            texts = [f"task: search result | query: {t}" for t in texts]
        else:
            texts = [f"title: none | text: {t}" for t in texts]
        return self._post("/api/embed", {"model": self.embed_model, "input": texts})["embeddings"]

    def chat_json(self, system: str, user: str, schema: dict) -> dict:
        out = self._post(
            "/api/chat",
            {
                "model": self.chat_model,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "format": schema,
                "stream": False,
                "think": False,
                "options": {"temperature": 0},
                "keep_alive": "5m",  # free the RAM a few minutes after the last item
            },
        )
        return json.loads(out["message"]["content"])


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0
