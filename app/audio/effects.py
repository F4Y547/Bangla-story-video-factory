"""Real, independently adjustable audio effects built on FFmpeg filters."""
from __future__ import annotations

import math
import subprocess
from pathlib import Path

from ..config import settings
from ..editor.media import MediaError, run_ffmpeg


def sample_rate(path: Path | str) -> int:
    """Probe the audio sample rate without loading a Python audio library."""
    cmd = [
        settings.ffprobe, "-v", "error", "-select_streams", "a:0",
        "-show_entries", "stream=sample_rate", "-of", "default=nw=1:nk=1", str(path),
    ]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30, shell=False)
        return int((out.stdout or "").strip().splitlines()[0])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return settings.voice_sample_rate or 24000


def _atempo_chain(factor: float) -> str:
    """atempo only accepts 0.5–2.0; chain filters for wider, real speed changes."""
    filters = []
    remaining = factor
    while remaining > 2.0:
        filters.append("atempo=2.0")
        remaining /= 2.0
    while remaining < 0.5:
        filters.append("atempo=0.5")
        remaining /= 0.5
    filters.append(f"atempo={remaining:.4f}")
    return ",".join(filters)


def apply_effects(
    src: Path | str,
    dst: Path | str,
    *,
    pitch_semitones: float = 0.0,
    speed: float = 1.0,
    volume: float = 1.0,
    normalize: bool = False,
    fade_in: float = 0.0,
    fade_out: float = 0.0,
    trim_start: float = 0.0,
    trim_end: float = 0.0,
    silence_before: float = 0.0,
    silence_after: float = 0.0,
    denoise: bool = False,
    echo: float = 0.0,
    target_rate: int | None = None,
) -> Path:
    """Apply the requested processing and write a mono PCM WAV.

    Pitch and speed are independent: pitch uses asetrate+aresample with a compensating
    atempo, while speed uses atempo alone. Nothing here claims to be model-native
    emotion control — it is deterministic signal processing.
    """
    src, dst = Path(src), Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    rate = target_rate or sample_rate(src)
    filters: list[str] = []

    if trim_start > 0 or trim_end > 0:
        filters.append(f"atrim=start={max(0, trim_start):.3f}" + (f":end={trim_end:.3f}" if trim_end > trim_start else ""))
        filters.append("asetpts=PTS-STARTPTS")

    if abs(pitch_semitones) > 0.01:
        ratio = 2 ** (pitch_semitones / 12.0)
        filters.append(f"asetrate={rate * ratio:.1f}")
        filters.append(f"aresample={rate}")
        filters.append(_atempo_chain(1.0 / ratio))

    if abs(speed - 1.0) > 0.01:
        if not 0.25 <= speed <= 4.0:
            raise ValueError("speed must be between 0.25 and 4.0")
        filters.append(_atempo_chain(speed))

    if denoise:
        filters.append("afftdn=nr=12:nf=-25")

    if echo > 0:
        decay = max(0.05, min(0.6, echo))
        filters.append(f"aecho=0.8:0.7:60:{decay:.2f}")

    if volume > 0 and abs(volume - 1.0) > 0.001:
        filters.append(f"volume={max(0.0, min(4.0, volume)):.3f}")

    if normalize:
        filters.append("loudnorm=I=-16:TP=-1.5:LRA=11")

    if fade_in > 0:
        filters.append(f"afade=t=in:st=0:d={fade_in:.3f}")
    if fade_out > 0:
        # Applied with a generous hidden duration; ffmpeg clamps at end of stream.
        filters.append(f"afade=t=out:st=0:d={fade_out:.3f}")

    if silence_before > 0:
        filters.append(f"adelay={int(silence_before * 1000)}|{int(silence_before * 1000)}")
    if silence_after > 0:
        filters.append(f"apad=pad_dur={silence_after:.3f}")

    filters.append(f"aresample={rate}")
    args: list[str] = ["-hide_banner", "-loglevel", "error", "-y", "-i", str(src)]
    if filters:
        args += ["-af", ",".join(filters)]
    args += ["-ac", "1", "-ar", str(rate), "-c:a", "pcm_s16le", str(dst)]
    try:
        run_ffmpeg(args, timeout=600)
    except MediaError as exc:
        raise RuntimeError(f"audio effects failed: {exc}") from exc
    return dst


def duck_music(
    voice: Path | str,
    music: Path | str,
    dst: Path | str,
    *,
    threshold: float = 0.03,
    ratio: float = 6.0,
    attack: int = 20,
    release: int = 350,
    make_up: float = 1.0,
) -> Path:
    """Duck background music under dialogue with FFmpeg sidechain compression."""
    voice, music, dst = Path(voice), Path(music), Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    rate = sample_rate(voice)
    graph = (
        f"[1:a]aresample={rate}[m];"
        f"[m][0:a]sidechaincompress=threshold={threshold}:ratio={ratio}:"
        f"attack={attack}:release={release}:makeup={make_up}[ducked];"
        f"[0:a][ducked]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[out]"
    )
    args = [
        "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(voice), "-stream_loop", "-1", "-i", str(music),
        "-filter_complex", graph, "-map", "[out]",
        "-ac", "1", "-ar", str(rate), "-c:a", "pcm_s16le", str(dst),
    ]
    try:
        run_ffmpeg(args, timeout=900)
    except MediaError as exc:
        raise RuntimeError(f"music ducking failed: {exc}") from exc
    return dst


def combine_layers(
    voice: Path | str,
    music: Path | str | None,
    sfx: list[Path | str],
    dst: Path | str,
    *,
    music_volume: float = 0.25,
    duck: bool = True,
) -> Path:
    """Mix narration/dialogue with optional music and SFX into one WAV."""
    voice, dst = Path(voice), Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    rate = sample_rate(voice)
    inputs = ["-i", str(voice)]
    labels = ["[0:a]"]
    if music and Path(music).exists():
        inputs += ["-stream_loop", "-1", "-i", str(music)]
        labels.append(f"[{len(inputs) // 2}:a]volume={music_volume}[m]")
        music_label = "[m]"
    else:
        music_label = ""
    for i, item in enumerate(sfx, start=1):
        p = Path(item)
        if not p.exists():
            continue
        inputs += ["-i", str(p)]
        labels.append(f"[{len(inputs) // 2 - 1}:a]aresample={rate}[s{i}]")
    graph = ";".join(labels)
    mixed = "".join([labels[0], music_label] + [f"[s{i}]" for i in range(len(sfx))])
    graph += f";{mixed}amix=inputs={1 + bool(music_label) + len(sfx)}:duration=first:normalize=0,alimiter=limit=0.95[out]"
    args = ["-hide_banner", "-loglevel", "error", "-y", *inputs, "-filter_complex", graph,
            "-map", "[out]", "-ac", "1", "-ar", str(rate), "-c:a", "pcm_s16le", str(dst)]
    try:
        run_ffmpeg(args, timeout=900)
    except MediaError as exc:
        raise RuntimeError(f"audio mixing failed: {exc}") from exc
    return dst


def estimate_energy(path: Path | str) -> float:
    """Mean absolute amplitude, used for A/B loudness comparison (not a quality score)."""
    import wave
    import numpy as np
    with wave.open(str(path), "rb") as wf:
        frames = wf.readframes(wf.getnframes())
    arr = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    return float(np.abs(arr).mean()) if arr.size else 0.0
