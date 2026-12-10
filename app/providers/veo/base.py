"""Interface for official Veo API adapters (optional feature)."""
from __future__ import annotations

import importlib.util
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ...config import settings


class VeoError(RuntimeError):
    """Expected, user-facing Veo configuration or API failure."""


@dataclass
class VideoRequest:
    prompt: str
    model: str = "veo-3.1-generate-preview"
    duration_seconds: int = 8
    aspect_ratio: str = "16:9"
    resolution: str = "1080p"
    reference_images: list[Path] = field(default_factory=list)
    negative_prompt: str = ""

    def validate(self) -> None:
        if not self.prompt.strip():
            raise VeoError("a prompt is required")
        if not self.model.startswith("veo-"):
            raise VeoError("Veo models must start with 'veo-'")
        if self.duration_seconds not in (4, 6, 8):
            raise VeoError("duration must be 4, 6 or 8 seconds")
        if self.aspect_ratio not in {"16:9", "9:16", "1:1"}:
            raise VeoError("aspect ratio must be 16:9, 9:16 or 1:1")
        if self.resolution not in {"720p", "1080p", "4k"}:
            raise VeoError("resolution must be 720p, 1080p or 4k")
        for image in self.reference_images:
            if not image.exists():
                raise VeoError(f"reference image does not exist: {image}")
            if image.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
                raise VeoError(f"unsupported reference image: {image.name}")


@dataclass
class VeoJob:
    operation_id: str
    status: str = "PENDING"
    progress: float = 0.0
    videos: list[dict] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    error: str = ""

    @property
    def done(self) -> bool:
        return self.status in {"COMPLETED", "FAILED", "CANCELLED", "TIMEOUT"}


class VeoProvider(ABC):
    name = "veo"
    model = "veo-3.1-generate-preview"

    @abstractmethod
    def available(self) -> bool: ...

    @abstractmethod
    def start(self, request: VideoRequest) -> VeoJob: ...

    @abstractmethod
    def poll(self, operation_id: str) -> VeoJob: ...

    @abstractmethod
    def cancel(self, operation_id: str) -> bool: ...

    @abstractmethod
    def download(self, video: dict, destination: Path) -> Path: ...


def get_veo() -> Optional[VeoProvider]:
    """Return the adapter when explicitly enabled with official credentials.

    Flow-assisted manual mode remains the default. A missing SDK or key returns
    ``None`` instead of raising, so the studio can label the feature unavailable.
    """
    if settings.llm_provider.lower() == "veo" or os.environ.get("BSVF_VIDEO_PROVIDER", "").lower() == "veo":
        from .genai import GenaiVeoProvider
        provider = GenaiVeoProvider()
        return provider if provider.available() else None
    return None


def sdk_available() -> bool:
    return importlib.util.find_spec("google.genai") is not None
