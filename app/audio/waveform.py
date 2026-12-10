"""Small waveform preview helper: real RMS/peak buckets from the audio file."""
from __future__ import annotations

import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np

from ..config import settings


def waveform_peaks(path: Path | str, bins: int = 80) -> list[float]:
    src = Path(path)
    if src.suffix.lower() != ".wav":
        with tempfile.TemporaryDirectory() as td:
            dst = Path(td) / "preview.wav"
            subprocess.run(
                [settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                 "-i", str(src), "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(dst)],
                check=True, timeout=120, shell=False,
            )
            return waveform_peaks(dst, bins)
    with wave.open(str(src), "rb") as wf:
        frames = wf.readframes(wf.getnframes())
    data = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if not data.size:
        return [0.0] * bins
    step = max(1, len(data) // bins)
    out = []
    for i in range(bins):
        chunk = data[i * step:(i + 1) * step]
        out.append(round(float(np.sqrt(np.mean(chunk ** 2))) if chunk.size else 0.0, 4))
    return out
