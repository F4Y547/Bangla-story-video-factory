"""Media inspection and low-level FFmpeg helpers.

All FFmpeg invocations go through `run_ffmpeg`, which uses argument lists (never a
shell string) so no user-supplied text can inject commands.
"""
from __future__ import annotations

import json
import logging
import subprocess
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional, Sequence

from ..config import settings

log = logging.getLogger(__name__)


class MediaError(RuntimeError):
    pass


@dataclass
class MediaInfo:
    path: str
    duration: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    has_audio: bool = False
    has_video: bool = False
    vcodec: str = ""
    acodec: str = ""
    bitrate: int = 0
    size_bytes: int = 0

    @property
    def aspect(self) -> float:
        return (self.width / self.height) if self.height else 0.0


def run_ffmpeg(args: Sequence[str], log_path: Optional[Path] = None, timeout: int = 3600) -> str:
    cmd = [settings.ffmpeg, "-hide_banner", "-y", *args]
    log.debug("ffmpeg %s", " ".join(args[:8]))
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired as exc:
        raise MediaError(f"ffmpeg timed out after {timeout}s") from exc
    except FileNotFoundError as exc:
        raise MediaError("ffmpeg executable not found; install FFmpeg or set BSVF_FFMPEG") from exc

    output = (proc.stdout or "") + (proc.stderr or "")
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(output, encoding="utf-8")
    if proc.returncode != 0:
        tail = "\n".join(output.strip().splitlines()[-12:])
        raise MediaError(f"ffmpeg failed (code {proc.returncode}):\n{tail}")
    return output


def verify_decodable(path: Path | str, seconds: float = 5.0, timeout: int = 90) -> bool:
    """Decode a short sample to catch truncated or corrupt files ffprobe misses."""
    try:
        run_ffmpeg(
            ["-v", "error", "-i", str(path), "-t", str(seconds), "-f", "null", "-"],
            timeout=timeout,
        )
        return True
    except MediaError as exc:
        log.warning("decode check failed for %s: %s", path, exc)
        return False


def _wait_readable(p: Path, timeout: float = 8.0) -> bool:
    """Wait until the OS lets us open the file for reading.

    On Windows a file that another process has only just finished writing can stay
    share-locked for a moment. `exists()` and `stat()` both succeed while the lock
    is held, so the lock is invisible until something actually tries to read. This
    is why ffprobe can fail with completely empty stderr on a perfectly good file.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with open(p, "rb") as fh:
                fh.read(1)
            return True
        except OSError:
            time.sleep(0.15)
    return False


def _usable_json(raw: str) -> Optional[dict]:
    """Parse ffprobe output, tolerating a truncated tail.

    ffprobe occasionally exits non-zero after emitting complete JSON (a decoder
    warning on the last packet, for instance). In that case the data we need is
    already in hand and failing would throw away a good render.
    """
    if not raw or not raw.strip():
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) and data.get("format") else None


def probe(path: Path | str, retries: int = 6) -> MediaInfo:
    p = Path(path)
    if not p.exists():
        raise MediaError(f"file not found: {p}")
    _wait_readable(p)
    cmd = [
        settings.ffprobe, "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(p),
    ]
    proc = None
    data: Optional[dict] = None
    for attempt in range(retries):
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode == 0:
            data = _usable_json(proc.stdout or "")
            if data is not None:
                break
        else:
            # Accept complete JSON even when the exit code is unhappy, then keep
            # retrying only if we genuinely have nothing to work with.
            data = _usable_json(proc.stdout or "")
            if data is not None:
                log.debug("ffprobe exit %s but output parsed for %s", proc.returncode, p.name)
                break
        time.sleep(min(0.25 * (2 ** attempt), 1.5))
    if data is None:
        err = (proc.stderr or "").strip()[:300] if proc else ""
        code = proc.returncode if proc else "n/a"
        raise MediaError(
            f"ffprobe failed for {p.name} (exit {code}, {retries} attempts): {err or 'no diagnostic output'}"
        )
    fmt = data.get("format", {})
    info = MediaInfo(path=str(p), size_bytes=int(float(fmt.get("size") or 0)))
    info.duration = float(fmt.get("duration") or 0.0)
    info.bitrate = int(float(fmt.get("bit_rate") or 0))
    for stream in data.get("streams", []):
        if stream.get("codec_type") == "video" and not info.has_video:
            info.has_video = True
            info.vcodec = stream.get("codec_name", "")
            info.width = int(stream.get("width") or 0)
            info.height = int(stream.get("height") or 0)
            info.fps = _parse_fps(stream.get("avg_frame_rate") or stream.get("r_frame_rate") or "0/1")
            if not info.duration:
                info.duration = float(stream.get("duration") or 0.0)
        elif stream.get("codec_type") == "audio" and not info.has_audio:
            info.has_audio = True
            info.acodec = stream.get("codec_name", "")
    return info


def _parse_fps(value: str) -> float:
    try:
        if "/" in value:
            num, den = value.split("/")
            return round(float(num) / float(den), 3) if float(den) else 0.0
        return float(value)
    except (ValueError, ZeroDivisionError):
        return 0.0


def to_wav(src: Path, dst: Path, sample_rate: int = 48000, channels: int = 1) -> Path:
    """Normalise any audio source to PCM wav for exact sample-level assembly.

    Retried a couple of times: on Windows a file just written by another process
    can still hold a share lock for a fraction of a second.
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    last: Optional[Exception] = None
    for attempt in range(3):
        try:
            run_ffmpeg([
                "-i", str(src), "-vn",
                "-ac", str(channels), "-ar", str(sample_rate),
                "-c:a", "pcm_s16le", str(dst),
            ])
            if dst.exists() and dst.stat().st_size > 1024:
                return dst
            last = MediaError(f"conversion produced no audio for {src.name}")
        except MediaError as exc:
            last = exc
        time.sleep(0.4 * (attempt + 1))
    raise last if last else MediaError(f"could not convert {src}")


def wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as wf:
        return wf.getnframes() / float(wf.getframerate())


def write_silence(dst: Path, seconds: float, sample_rate: int = 48000, channels: int = 1) -> Path:
    frames = int(round(seconds * sample_rate))
    dst.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(dst), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * frames * channels)
    return dst


def concat_wavs(paths: Iterable[Path], dst: Path, sample_rate: int = 48000, channels: int = 1) -> Path:
    """Sample-exact concatenation using the stdlib wave module.

    FFmpeg's concat demuxer is faster but rounds to frame boundaries; for a voice
    track that must stay in sync with subtitles we want exact sample continuity.
    """
    paths = list(paths)
    if not paths:
        raise MediaError("concat_wavs called with no inputs")
    dst.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(dst), "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(2)
        out.setframerate(sample_rate)
        for p in paths:
            with wave.open(str(p), "rb") as wf:
                if wf.getnchannels() != channels or wf.getframerate() != sample_rate:
                    raise MediaError(f"format mismatch in {p.name}")
                out.writeframes(wf.readframes(wf.getnframes()))
    return dst


def normalize_loudness(src: Path, dst: Path, target_lufs: float = -16.0) -> Path:
    """Two-pass loudness normalisation (EBU R128)."""
    cmd = [
        settings.ffmpeg, "-hide_banner", "-i", str(src),
        "-af", f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11:print_format=json",
        "-f", "null", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    measured = {}
    if proc.returncode == 0:
        blob = proc.stderr
        start = blob.rfind("{")
        end = blob.rfind("}")
        if start != -1 and end > start:
            try:
                measured = json.loads(blob[start : end + 1])
            except json.JSONDecodeError:
                measured = {}
    if measured:
        af = (
            f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11:"
            f"measured_I={measured.get('input_i')}:measured_TP={measured.get('input_tp')}:"
            f"measured_LRA={measured.get('input_lra')}:measured_thresh={measured.get('input_thresh')}:"
            f"offset={measured.get('target_offset', 0)}:linear=true"
        )
    else:
        af = f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11"
    run_ffmpeg(["-i", str(src), "-af", af, "-c:a", "pcm_s16le", str(dst)])
    return dst


def make_thumbnail(video: Path, dst: Path, at_seconds: float = 3.0) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(["-ss", f"{max(0.0, at_seconds):.2f}", "-i", str(video), "-frames:v", "1", str(dst)])
    return dst


def detect_black(path: Path, min_duration: float = 1.0) -> list[dict]:
    cmd = [
        settings.ffmpeg, "-hide_banner", "-i", str(path),
        "-vf", f"blackdetect=d={min_duration}:pix_th=0.10", "-an", "-f", "null", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    hits = []
    for line in (proc.stderr or "").splitlines():
        if "black_start" in line:
            payload = {}
            for token in line.split():
                if ":" in token:
                    k, _, v = token.partition(":")
                    payload[k] = v
            hits.append(payload)
    return hits


def detect_freeze(path: Path, noise_db: float = -60, min_duration: float = 2.0) -> list[str]:
    cmd = [
        settings.ffmpeg, "-hide_banner", "-i", str(path),
        "-vf", f"freezedetect=n={noise_db}dB:d={min_duration}", "-an", "-f", "null", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return [ln.strip() for ln in (proc.stderr or "").splitlines() if "freeze_" in ln]


def measure_volume(path: Path) -> dict:
    cmd = [
        settings.ffmpeg, "-hide_banner", "-i", str(path),
        "-af", "volumedetect", "-vn", "-f", "null", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = {}
    for line in (proc.stderr or "").splitlines():
        if "mean_volume" in line or "max_volume" in line:
            for token in line.split("]"):
                token = token.strip()
                if token.startswith("mean_volume:"):
                    out["mean_db"] = float(token.split(":")[1].replace("dB", "").strip())
                elif token.startswith("max_volume:"):
                    out["max_db"] = float(token.split(":")[1].replace("dB", "").strip())
    return out
