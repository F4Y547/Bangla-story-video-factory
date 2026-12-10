"""LLM provider interface.

The pipeline never talks to a vendor SDK directly. Engines request a client from
`get_llm()`; when no client is configured they fall back to the deterministic
local composer, which is a first-class provider rather than a stub.
"""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from typing import Any, Optional

from ...config import settings


class LLMError(RuntimeError):
    pass


class LLMClient(ABC):
    name: str = "abstract"
    model: str = ""

    @abstractmethod
    def available(self) -> bool: ...

    @abstractmethod
    def generate_json(self, system: str, user: str, schema_hint: str = "") -> dict[str, Any]: ...

    def generate_text(self, system: str, user: str) -> str:
        raise LLMError(f"{self.name} does not implement generate_text")


def _extract_json(raw: str) -> dict[str, Any]:
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.lstrip().startswith("json"):
            raw = raw.lstrip()[4:]
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end == -1:
        raise LLMError("model response contained no JSON object")
    return json.loads(raw[start : end + 1])


def get_llm() -> Optional[LLMClient]:
    """Return a configured LLM client, or None to use the local composer."""
    provider = settings.llm_provider
    if provider == "gemini":
        from .gemini import GeminiClient

        client = GeminiClient()
        return client if client.available() else None
    return None
