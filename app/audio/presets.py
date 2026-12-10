"""Named cartoon voice presets mapped to real, distinct processing parameters."""
from __future__ import annotations

from typing import Any

# Every entry changes at least one measurable DSP parameter. Presets are voice
# *direction*, not claims about model-native emotional control.
PRESETS: dict[str, dict[str, Any]] = {
    "normal_narrator": {
        "label": "Normal Narrator", "description": "Clean, natural storytelling voice",
        "pitch_semitones": 0.0, "speed": 1.0, "volume": 1.0,
        "normalize": True, "denoise": False, "echo": 0.0,
    },
    "funny_cartoon": {
        "label": "Funny Cartoon", "description": "Bouncy, slightly brighter and quicker",
        "pitch_semitones": 4.0, "speed": 1.12, "volume": 1.05,
        "normalize": False, "denoise": False, "echo": 0.12,
    },
    "cute_character": {
        "label": "Cute Character", "description": "Higher, light and gentle",
        "pitch_semitones": 6.0, "speed": 1.06, "volume": 1.0,
        "normalize": False, "denoise": True, "echo": 0.0,
    },
    "deep_character": {
        "label": "Deep Character", "description": "Lower, slower and resonant",
        "pitch_semitones": -5.0, "speed": 0.94, "volume": 1.0,
        "normalize": False, "denoise": False, "echo": 0.22,
    },
    "elderly_character": {
        "label": "Elderly Character", "description": "Mature, measured delivery",
        "pitch_semitones": -2.0, "speed": 0.90, "volume": 0.95,
        "normalize": True, "denoise": True, "echo": 0.0,
    },
    "dramatic_villain": {
        "label": "Dramatic Villain", "description": "Deep, slow, spacious and loud",
        "pitch_semitones": -7.0, "speed": 0.88, "volume": 1.12,
        "normalize": False, "denoise": False, "echo": 0.38,
    },
    "excited_hero": {
        "label": "Excited Hero", "description": "Bright, fast and energetic",
        "pitch_semitones": 2.0, "speed": 1.18, "volume": 1.10,
        "normalize": True, "denoise": False, "echo": 0.0,
    },
    "whispering_character": {
        "label": "Whispering Character", "description": "Quiet and close, denoised",
        "pitch_semitones": 1.0, "speed": 0.92, "volume": 0.45,
        "normalize": False, "denoise": True, "echo": 0.0,
    },
    "angry_character": {
        "label": "Angry Character", "description": "Lower, fast and forceful",
        "pitch_semitones": -3.0, "speed": 1.20, "volume": 1.15,
        "normalize": False, "denoise": False, "echo": 0.08,
    },
    "surprised_character": {
        "label": "Surprised Character", "description": "Much higher and lightly lifted",
        "pitch_semitones": 8.0, "speed": 1.10, "volume": 1.05,
        "normalize": False, "denoise": False, "echo": 0.0,
    },
}


def preset_settings(name: str, overrides: dict | None = None) -> dict:
    """Return a copy of a preset's real DSP settings, optionally overridden."""
    base = PRESETS.get(name)
    if base is None:
        raise ValueError(f"unknown voice preset: {name}")
    result = {k: v for k, v in base.items() if k not in {"label", "description"}}
    if overrides:
        for key in result:
            if key in overrides and overrides[key] is not None:
                result[key] = overrides[key]
    return result
