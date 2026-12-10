"""Audio post-processing for the Bangla Cartoon Voice Studio.

All processing uses FFmpeg filters (argument arrays, no shell) so it works on the
existing Windows setup without adding native audio dependencies.
"""
from .effects import apply_effects, duck_music, sample_rate
from .presets import PRESETS, preset_settings
from .bengali_text import prepare_text, split_sentences
from .waveform import waveform_peaks

__all__ = [
    "apply_effects", "duck_music", "sample_rate", "PRESETS", "preset_settings",
    "prepare_text", "split_sentences", "waveform_peaks",
]
