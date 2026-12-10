"""Text-to-speech provider interface."""
from __future__ import annotations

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


def get_tts() -> Optional[TTSProvider]:
    provider = settings.tts_provider
    if provider == "edge":
        from .edge import EdgeTTS

        client = EdgeTTS()
        return client if client.available() else None
    return None
