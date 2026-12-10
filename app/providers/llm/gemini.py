"""Google Gemini adapter using the official public REST endpoint.

Only the documented `models/{model}:generateContent` method is used. No private
or reverse-engineered endpoints.
"""
from __future__ import annotations

import json
from typing import Any

import httpx

from ...config import settings
from .base import LLMClient, LLMError, _extract_json

_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class GeminiClient(LLMClient):
    name = "gemini"

    def __init__(self) -> None:
        self.model = settings.gemini_model
        self._key = settings.gemini_api_key

    def available(self) -> bool:
        return bool(self._key)

    def generate_json(self, system: str, user: str, schema_hint: str = "") -> dict[str, Any]:
        if not self.available():
            raise LLMError("GEMINI_API_KEY is not set")
        prompt = user if not schema_hint else f"{user}\n\nReturn JSON matching this schema:\n{schema_hint}"
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.9,
                "responseMimeType": "application/json",
                "maxOutputTokens": 8192,
            },
        }
        url = _ENDPOINT.format(model=self.model)
        try:
            with httpx.Client(timeout=120) as client:
                resp = client.post(url, params={"key": self._key}, json=payload)
        except httpx.HTTPError as exc:  # network problem -> let caller fall back
            raise LLMError(f"gemini request failed: {exc}") from exc

        if resp.status_code != 200:
            raise LLMError(f"gemini HTTP {resp.status_code}: {resp.text[:400]}")

        data = resp.json()
        try:
            text = data["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError) as exc:
            raise LLMError(f"unexpected gemini response shape: {json.dumps(data)[:400]}") from exc
        return _extract_json(text)

    def generate_text(self, system: str, user: str) -> str:
        if not self.available():
            raise LLMError("GEMINI_API_KEY is not set")
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": 0.9, "maxOutputTokens": 8192},
        }
        url = _ENDPOINT.format(model=self.model)
        with httpx.Client(timeout=120) as client:
            resp = client.post(url, params={"key": self._key}, json=payload)
        if resp.status_code != 200:
            raise LLMError(f"gemini HTTP {resp.status_code}: {resp.text[:400]}")
        return resp.json()["candidates"][0]["content"]["parts"][0]["text"]
