"""Bangla Story Video Factory - application configuration.

All paths are derived from the repository root. No secrets are read here except
from the environment, and they are never written to the database.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _env_path(name: str, default: Path) -> Path:
    raw = os.environ.get(name, "").strip()
    return Path(raw) if raw else default


PROJECTS_DIR = _env_path("BSVF_PROJECTS_DIR", ROOT / "projects")
STORAGE_DIR = _env_path("BSVF_STORAGE_DIR", ROOT / "storage")
ASSETS_DIR = _env_path("BSVF_ASSETS_DIR", ROOT / "assets")
FONTS_DIR = ASSETS_DIR / "fonts"
MUSIC_DIR = ASSETS_DIR / "music"
SFX_DIR = ASSETS_DIR / "sfx"

for _p in (PROJECTS_DIR, STORAGE_DIR, FONTS_DIR, MUSIC_DIR, SFX_DIR):
    _p.mkdir(parents=True, exist_ok=True)


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


@dataclass(frozen=True)
class Settings:
    db_url: str = field(default_factory=lambda: _env("BSVF_DB_URL", f"sqlite:///{(STORAGE_DIR / 'factory.db').as_posix()}"))
    host: str = field(default_factory=lambda: _env("BSVF_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(_env("BSVF_PORT", "8080")))

    # Provider selection: "offline" (deterministic local engine) or "gemini".
    llm_provider: str = field(default_factory=lambda: _env("BSVF_LLM_PROVIDER", "offline").lower())
    gemini_api_key: str = field(default_factory=lambda: _env("GEMINI_API_KEY"))
    gemini_model: str = field(default_factory=lambda: _env("GEMINI_MODEL", "gemini-2.5-flash"))

    # Text to speech: "edge" (Microsoft neural, free, needs network) or "none".
    tts_provider: str = field(default_factory=lambda: _env("BSVF_TTS_PROVIDER", "edge").lower())
    tts_voice_male: str = field(default_factory=lambda: _env("BSVF_TTS_VOICE_MALE", "bn-BD-PradeepNeural"))
    tts_voice_female: str = field(default_factory=lambda: _env("BSVF_TTS_VOICE_FEMALE", "bn-BD-NabanitaNeural"))

    # Local open-source TTS (AI4Bharat IndicF5). Never loaded at startup.
    indicf5_model: str = field(default_factory=lambda: _env("BSVF_INDICF5_MODEL", "ai4bharat/IndicF5"))
    indicf5_device: str = field(default_factory=lambda: _env("BSVF_INDICF5_DEVICE", "auto").lower())
    indicf5_cache_dir: str = field(default_factory=lambda: _env("BSVF_INDICF5_CACHE_DIR", ""))
    indicf5_local_only: bool = field(default_factory=lambda: _env("BSVF_INDICF5_LOCAL_ONLY", "0") == "1")
    voice_sample_rate: int = field(default_factory=lambda: int(_env("BSVF_VOICE_SAMPLE_RATE", "24000")))
    voice_batch_size: int = field(default_factory=lambda: int(_env("BSVF_VOICE_BATCH_SIZE", "4")))
    voice_max_jobs: int = field(default_factory=lambda: int(_env("BSVF_VOICE_MAX_JOBS", "1")))

    subtitle_font: str = field(default_factory=lambda: _env("BSVF_SUBTITLE_FONT", "Noto Sans Bengali"))
    ffmpeg: str = field(default_factory=lambda: _env("BSVF_FFMPEG", "ffmpeg"))
    ffprobe: str = field(default_factory=lambda: _env("BSVF_FFPROBE", "ffprobe"))

    # Guard rails
    max_concurrent_jobs: int = field(default_factory=lambda: int(_env("BSVF_MAX_JOBS", "2")))
    require_approval_before_video: bool = field(default_factory=lambda: _env("BSVF_REQUIRE_APPROVAL", "1") == "1")
    default_budget_usd: float = field(default_factory=lambda: float(_env("BSVF_BUDGET_USD", "0")))


settings = Settings()

EXPORT_PROFILES: dict[str, dict] = {
    "youtube_1080p": {"width": 1920, "height": 1080, "fps": 30, "label": "YouTube Full HD 1920x1080"},
    "youtube_4k": {"width": 3840, "height": 2160, "fps": 30, "label": "YouTube 4K 3840x2160"},
    "shorts_1080x1920": {"width": 1080, "height": 1920, "fps": 30, "label": "YouTube Shorts 1080x1920"},
    "square_1080": {"width": 1080, "height": 1080, "fps": 30, "label": "Square 1080x1080"},
    "preview_720p": {"width": 1280, "height": 720, "fps": 30, "label": "Preview 1280x720"},
}

VISUAL_STYLE = (
    "high quality stylized cinematic 3D animation, warm Bengali village palette, "
    "soft volumetric light, film-grade depth of field, expressive character faces"
)

NEGATIVE_BASE = (
    "character redesign, distorted face, deformed hands, extra fingers, extra limbs, "
    "random clothing change, unwanted text, watermark, logo, subtitles burned in, "
    "duplicate characters, plastic skin, motion smear, low resolution, flicker"
)
