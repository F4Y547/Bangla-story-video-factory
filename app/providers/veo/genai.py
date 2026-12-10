"""Veo adapter using the official ``google-genai`` SDK only.

The SDK is optional; install it with ``pip install google-genai`` and set
``GEMINI_API_KEY`` (or ``GOOGLE_API_KEY``). No undocumented endpoint, private API,
account scraping or browser automation is used here.
"""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Any, Optional

import httpx

from ...config import settings
from .base import VeoError, VeoJob, VideoRequest, VeoProvider, sdk_available

log = logging.getLogger(__name__)


class GenaiVeoProvider(VeoProvider):
    name = "veo_official_api"

    def __init__(self) -> None:
        self.model = os.environ.get("BSVF_VEO_MODEL", "veo-3.1-generate-preview").strip() or self.model
        self._client: Any = None

    # ------------------------------------------------------------------
    def available(self) -> bool:
        if not sdk_available():
            log.warning("Veo adapter unavailable: install google-genai")
            return False
        if not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or settings.gemini_api_key):
            log.warning("Veo adapter unavailable: no official API key configured")
            return False
        return True

    def _get_client(self) -> Any:
        if self._client is None:
            if not self.available():
                raise VeoError(
                    "Official Veo API is not available. Install 'google-genai' and set "
                    "GEMINI_API_KEY; Flow remains the default manual mode."
                )
            from google import genai  # type: ignore[import-not-found]
            self._client = genai.Client(
                api_key=os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or settings.gemini_api_key
            )
        return self._client

    # ------------------------------------------------------------------
    def start(self, request: VideoRequest) -> VeoJob:
        request.validate()
        model = request.model or self.model
        if not model.startswith("veo-"):
            raise VeoError(f"unsupported model: {model}")
        from google.genai import types  # type: ignore[import-not-found]

        config_args: dict[str, Any] = {
            "duration_seconds": request.duration_seconds,
            "aspect_ratio": request.aspect_ratio,
            "resolution": request.resolution,
        }
        if request.negative_prompt:
            config_args["negative_prompt"] = request.negative_prompt
        try:
            operation = self._get_client().models.generate_videos(
                model=model,
                prompt=request.prompt,
                config=types.GenerateVideosConfig(**config_args),
            )
        except Exception as exc:  # noqa: BLE001 - SDK error types vary by version
            raise VeoError(f"Veo request failed: {self._friendly(exc)}") from exc
        return self._job_from_operation(operation, model)

    # ------------------------------------------------------------------
    def poll(self, operation_id: str) -> VeoJob:
        try:
            from google.genai import types  # type: ignore[import-not-found]
            op = types.GenerateVideosOperation(name=operation_id)
            updated = self._get_client().operations.get(op)
        except Exception as exc:  # noqa: BLE001
            raise VeoError(f"Veo status check failed: {self._friendly(exc)}") from exc
        job = self._job_from_operation(updated, self.model)
        job.operation_id = operation_id
        return job

    def cancel(self, operation_id: str) -> bool:
        try:
            from google.genai import types  # type: ignore[import-not-found]
            self._get_client().operations.cancel(types.GenerateVideosOperation(name=operation_id))
            return True
        except Exception as exc:  # noqa: BLE001
            log.warning("Veo cancellation not supported or failed: %s", exc)
            return False

    def download(self, video: dict, destination: Path) -> Path:
        uri = video.get("uri") or video.get("download_uri")
        if not uri:
            raise VeoError("completed operation did not include a downloadable video URI")
        destination.parent.mkdir(parents=True, exist_ok=True)
        key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or settings.gemini_api_key
        try:
            with httpx.stream("GET", uri, headers={"x-goog-api-key": key}, timeout=120, follow_redirects=True) as resp:
                resp.raise_for_status()
                with destination.open("wb") as fh:
                    for chunk in resp.iter_bytes(65536):
                        fh.write(chunk)
        except httpx.HTTPError as exc:
            raise VeoError(f"Veo video download failed: {exc}") from exc
        return destination

    # ------------------------------------------------------------------
    def wait(self, job: VeoJob, timeout: int = 1800, interval: int = 10, progress=None, cancel=None) -> VeoJob:
        """Poll safely until done. No unbounded busy loop."""
        deadline = time.monotonic() + timeout
        current = job
        while not current.done:
            if cancel is not None and cancel.is_set():
                self.cancel(current.operation_id)
                current.status = "CANCELLED"
                return current
            if time.monotonic() >= deadline:
                current.status = "TIMEOUT"
                current.error = "Veo operation exceeded the configured timeout"
                return current
            time.sleep(max(1, interval))
            current = self.poll(current.operation_id)
            if progress:
                progress(current.progress, f"Veo {current.status.lower()}")
        return current

    @staticmethod
    def _friendly(exc: Exception) -> str:
        text = str(exc)
        lowered = text.lower()
        if "quota" in lowered or "rate" in lowered or "429" in text:
            return f"quota or rate limit reached: {text[:200]}"
        if "permission" in lowered or "403" in text:
            return f"permission denied: {text[:200]}"
        return text[:300]

    @staticmethod
    def _job_from_operation(operation: Any, model: str) -> VeoJob:
        error = ""
        raw_error = getattr(operation, "error", None)
        if raw_error:
            error = str(getattr(raw_error, "message", raw_error))[:300]
        videos: list[dict] = []
        response = getattr(operation, "response", None)
        generated = getattr(response, "generated_videos", None) or []
        for item in generated:
            video = getattr(item, "video", item)
            videos.append({
                "uri": getattr(video, "uri", "") or getattr(video, "download_uri", ""),
                "mime_type": getattr(video, "mime_type", ""),
            })
        usage_raw = getattr(operation, "usage_metadata", None) or getattr(response, "usage_metadata", None)
        usage = {
            "prompt_tokens": getattr(usage_raw, "prompt_token_count", 0) if usage_raw else 0,
            "completion_tokens": getattr(usage_raw, "candidates_token_count", 0) if usage_raw else 0,
            "model": model,
        }
        name = str(getattr(operation, "name", "") or "")
        done = bool(getattr(operation, "done", False))
        status = "FAILED" if error else ("COMPLETED" if done else "RUNNING")
        return VeoJob(
            operation_id=name, status=status,
            progress=100.0 if done else (50.0 if status == "RUNNING" else 0.0),
            videos=videos, usage=usage, error=error,
        )
