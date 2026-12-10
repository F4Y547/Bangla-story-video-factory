"""Text-to-speech provider interface."""
from __future__ import annotations

import importlib.util
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ...config import settings


class TTSError(RuntimeError):
    pass


@dataclass
class TTSSpec:
    text: str
    out_path: Path
    voice: str = ""
    rate: str = "+0%"
    pitch: str = "+0Hz"
    kind: str = "narration"
    speaker: str = ""
    shot_key: str = ""
    line_index: int = 0
    duration: float = 0.0
    metadata: dict = field(default_factory=dict)
    reference_audio: str = ""
    reference_text: str = ""
    profile_id: str = ""

    @property
    def tmp_mp3(self) -> Path:
        return Path(self.out_path).with_suffix(".src.mp3")


class TTSProvider(ABC):
    name = "abstract"

    @abstractmethod
    def available(self) -> bool: ...

    @abstractmethod
    def synthesize(
        self,
        text: str,
        out_path: Path,
        voice: str = "",
        rate: str = "+0%",
        pitch: str = "+0Hz",
    ) -> Path: ...

    def synthesize_many(self, specs: list[TTSSpec], concurrency: int = 4, progress=None) -> list[TTSSpec]:
        out: list[TTSSpec] = []
        for i, spec in enumerate(specs, start=1):
            self.synthesize(spec.text, spec.out_path, spec.voice, spec.rate, spec.pitch)
            out.append(spec)
            if progress:
                progress(i, len(specs))
        return out

    def resolve_voice(self, kind: str) -> str:
        if kind == "female":
            return settings.tts_voice_female
        return settings.tts_voice_male


_tts_instance: Optional[TTSProvider] = None
_tts_provider_name: str = ""


def get_tts() -> Optional[TTSProvider]:
    """Return the configured provider. Never silently switches providers."""
    global _tts_instance, _tts_provider_name
    provider = settings.tts_provider.lower()
    if provider == "none":
        return None
    if _tts_instance is not None and _tts_provider_name == provider:
        return _tts_instance
    if provider == "edge":
        from .edge import EdgeTTS
        candidate = EdgeTTS()
    elif provider == "indicf5":
        from .indicf5 import IndicF5TTS
        candidate = IndicF5TTS()
    else:
        return None
    if not candidate.available():
        return None
    _tts_instance, _tts_provider_name = candidate, provider
    return candidate


def configured_tts_or_error() -> TTSProvider:
    """Strict variant for services: explains how to enable a missing provider."""
    provider = get_tts()
    if provider is not None:
        return provider
    if settings.tts_provider.lower() == "indicf5":
        raise TTSError(
            "IndicF5 is selected but unavailable. Install it with "
            "`pip install git+https://github.com/AI4Bharat/IndicF5.git`, accept the "
            "model conditions on Hugging Face, and confirm transformers/torch/numpy are installed."
        )
    if settings.tts_provider.lower() == "edge":
        raise TTSError("Edge TTS is selected but edge-tts is not installed")
    raise TTSError("No TTS provider configured (BSVF_TTS_PROVIDER=none)")


def tts_providers() -> list[dict]:
    """Static catalogue used by the settings/health UI. No model loading."""
    from .indicf5 import IndicF5TTS
    edge_available = importlib.util.find_spec("edge_tts") is not None
    indic = IndicF5TTS()
    return [
        {
            "id": "indicf5", "name": "AI4Bharat IndicF5", "local": True,
            "available": indic.available(), "dependencies": indic.dependencies(),
            "requires_reference": True, "sample_rate": settings.voice_sample_rate,
            "license": "MIT (model card); HF gated access; explicit voice-consent terms",
        },
        {
            "id": "edge", "name": "Microsoft Edge neural TTS", "local": False,
            "available": edge_available, "requires_reference": False,
            "sample_rate": 24000, "license": "Service terms apply",
        },
        {
            "id": "none", "name": "Disabled", "local": True,
            "available": True, "requires_reference": False,
            "sample_rate": 0, "license": "n/a",
        },
    ]
