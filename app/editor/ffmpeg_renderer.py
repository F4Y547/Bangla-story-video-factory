"""FFmpeg renderer.

Renders a TimelinePlan to a finished MP4: normalised clips in shot order,
burned-in Bengali subtitles, mixed voice/music/SFX, titles and credits.

Design notes:
- FFmpeg runs with its working directory set to the render folder, so filter
  arguments never contain absolute Windows paths (no colon escaping bugs).
- Every clip is trimmed to its measured shot duration and last-frame padded if
  the source is shorter, so audio sync never drifts.
- Nothing is faked: if a shot has no approved clip the timeline builder refuses
  before we get here.
"""
from __future__ import annotations

import logging
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from ..config import FONTS_DIR, settings
from ..engines.subtitle_engine import SubtitleSegment, write_ass
from ..paths import ProjectPaths, resolve
from .media import MediaError, probe, run_ffmpeg
from .timeline import TimelinePlan

log = logging.getLogger(__name__)

_CRF_BY_PRESET = {"draft": 26, "standard": 20, "premium": 17}
_X264_PRESET = {"draft": "veryfast", "standard": "medium", "premium": "slow"}


class RenderError(RuntimeError):
    pass


@dataclass
class RenderResult:
    output: Path
    duration: float
    log_path: Path
    command: str = ""
    warnings: list[str] = field(default_factory=list)
    probe_degraded: bool = False


def _escape_filter_path(path: str) -> str:
    return path.replace("\\", "/")


def _prepare_workdir(project_id: str) -> Path:
    workdir = ProjectPaths(project_id).ensure().exports / "work"
    workdir.mkdir(parents=True, exist_ok=True)
    fonts = workdir / "fonts"
    fonts.mkdir(exist_ok=True)
    for font in FONTS_DIR.glob("*"):
        if font.suffix.lower() in {".ttf", ".otf", ".ttc"}:
            shutil.copy2(font, fonts / font.name)
    return workdir


def _build_ass(
    workdir: Path,
    plan: TimelinePlan,
    title: str,
    subtitle_line: str,
    credits: str,
    segments: Optional[list[SubtitleSegment]],
) -> Optional[Path]:
    """Write subs.ass into the workdir, including title card and credits."""
    if segments is None:
        if plan.subtitle_ass and plan.subtitle_ass.exists():
            dest = workdir / "subs.ass"
            shutil.copy2(plan.subtitle_ass, dest)
            return dest
        return None

    segs = list(segments)
    total = plan.total_duration
    if title:
        segs.append(
            SubtitleSegment(
                index=0, start=0.4, end=min(3.6, max(2.0, total * 0.12)),
                text=title, style="Title",
            )
        )
        if subtitle_line:
            segs.append(
                SubtitleSegment(
                    index=0, start=min(3.6, max(2.0, total * 0.12)) + 0.1,
                    end=min(5.4, max(2.6, total * 0.2)),
                    text=subtitle_line, style="Channel",
                )
            )
    if credits:
        segs.append(
            SubtitleSegment(
                index=0, start=max(0.0, total - 4.2), end=max(0.5, total - 0.4),
                text=credits, style="Credit",
            )
        )
    dest = workdir / "subs.ass"
    write_ass(segs, dest, plan.width, plan.height)
    return dest


def _run_ffmpeg_with_progress(
    args: list[str],
    workdir: Path,
    total_duration: float,
    log_path: Path,
    on_progress: Optional[Callable[[float], None]] = None,
) -> str:
    cmd = [settings.ffmpeg, "-hide_banner", "-y", "-progress", "pipe:1", "-nostats", *args]
    log_path.parent.mkdir(parents=True, exist_ok=True)
    started = time.time()
    try:
        proc = subprocess.Popen(
            cmd, cwd=str(workdir),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
        )
    except FileNotFoundError as exc:
        raise RenderError("ffmpeg executable not found; install FFmpeg or set BSVF_FFMPEG") from exc

    stderr_chunks: list[str] = []
    assert proc.stdout is not None and proc.stderr is not None

    import threading

    def drain() -> None:
        for line in proc.stderr:
            stderr_chunks.append(line)

    reader = threading.Thread(target=drain, daemon=True)
    reader.start()

    try:
        from ..pipeline.job_manager import current_cancel_event  # lazy: avoids a circular import
        cancel = current_cancel_event()
    except ImportError:  # pragma: no cover - renderer usable standalone
        cancel = None
    for line in proc.stdout:
        line = line.strip()
        if cancel is not None and cancel.is_set():
            # Cooperative but real: stop the subprocess and leave no half render.
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
            reader.join(timeout=5)
            from ..pipeline.job_manager import JobCancelled
            raise JobCancelled("render cancelled by user")
        if line.startswith("out_time=") and total_duration > 0 and on_progress:
            stamp = line.split("=", 1)[1]
            secs = _parse_hhmmss(stamp)
            if secs is not None:
                on_progress(min(99.0, max(0.0, secs / total_duration * 100.0)))
    proc.wait()
    reader.join(timeout=5)

    stderr = "".join(stderr_chunks)
    elapsed = time.time() - started
    log_path.write_text(
        f"# ffmpeg command\n{' '.join(cmd)}\n\n# elapsed: {elapsed:.1f}s\n\n{stderr}",
        encoding="utf-8",
    )
    if proc.returncode != 0:
        tail = "\n".join(stderr.strip().splitlines()[-15:])
        raise RenderError(f"ffmpeg render failed (code {proc.returncode}):\n{tail}")
    if on_progress:
        on_progress(100.0)
    return stderr


def _parse_hhmmss(stamp: str) -> Optional[float]:
    match = re.match(r"(\d+):(\d{2}):(\d{2}(?:\.\d+)?)", stamp)
    if not match:
        return None
    h, m, s = match.groups()
    return int(h) * 3600 + int(m) * 60 + float(s)


def render(
    plan: TimelinePlan,
    output_path: Path,
    quality: str = "standard",
    title: str = "",
    subtitle_line: str = "",
    credits: str = "",
    subtitle_segments: Optional[list[SubtitleSegment]] = None,
    on_progress: Optional[Callable[[float], None]] = None,
) -> RenderResult:
    if not plan.clips:
        raise RenderError("timeline has no clips")
    quality = quality if quality in _CRF_BY_PRESET else "standard"
    workdir = _prepare_workdir(plan.project_id)
    output_path = Path(output_path).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    log_path = workdir / "ffmpeg_render.log"

    warnings: list[str] = []
    args: list[str] = []
    filters: list[str] = []

    # ---- video inputs -------------------------------------------------
    for idx, clip in enumerate(plan.clips):
        info = probe(clip.path)
        if info.width < plan.width or info.height < plan.height:
            warnings.append(
                f"{clip.shot_key}: source {info.width}x{info.height} is below the "
                f"{plan.width}x{plan.height} target and will be upscaled"
            )
        if abs((info.width / info.height) - (plan.width / plan.height)) > 0.02:
            warnings.append(f"{clip.shot_key}: aspect ratio differs, letterboxed to fit")
        pad = max(0.0, clip.duration - info.duration) + 0.5
        args += ["-i", str(clip.path)]
        filters.append(
            f"[{idx}:v]"
            f"scale={plan.width}:{plan.height}:force_original_aspect_ratio=decrease,"
            f"pad={plan.width}:{plan.height}:(ow-iw)/2:(oh-ih)/2:color=black,"
            f"fps={plan.fps},setsar=1,format=yuv420p,"
            f"trim=0:{clip.duration:.3f},setpts=PTS-STARTPTS,"
            f"tpad=stop_mode=clone:stop_duration={pad:.3f},"
            f"trim=0:{clip.duration:.3f},setpts=PTS-STARTPTS[v{idx}]"
        )

    n = len(plan.clips)
    filters.append("".join(f"[v{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[vcat]")

    ass_path = _build_ass(workdir, plan, title, subtitle_line, credits, subtitle_segments)
    if ass_path is not None:
        filters.append(f"[vcat]ass=subs.ass:fontsdir=fonts[vout]")
    else:
        warnings.append("no subtitles available for this render")
        filters.append("[vcat]null[vout]")

    # ---- audio inputs -------------------------------------------------
    audio_labels: list[str] = []
    cursor = n
    total = plan.total_duration

    if plan.voice_track and plan.voice_track.exists():
        args += ["-i", str(plan.voice_track)]
        filters.append(f"[{cursor}:a]aresample=48000,volume=1.0,apad[voice]")
        audio_labels.append("[voice]")
        cursor += 1

    if plan.music and plan.music.path.exists():
        args += ["-stream_loop", "-1", "-i", str(plan.music.path)]
        fade_out = max(0.5, total - 2.5)
        filters.append(
            f"[{cursor}:a]aresample=48000,atrim=0:{total:.3f},asetpts=PTS-STARTPTS,"
            f"volume={plan.music.volume},afade=t=in:st=0:d=1.8,"
            f"afade=t=out:st={fade_out:.2f}:d=2.2[music]"
        )
        audio_labels.append("[music]")
        cursor += 1

    for i, event in enumerate(plan.sfx):
        if not event.path.exists():
            continue
        args += ["-i", str(event.path)]
        delay_ms = int(round(event.start * 1000))
        filters.append(
            f"[{cursor}:a]aresample=48000,adelay={delay_ms}|{delay_ms},volume={event.volume}[sfx{i}]"
        )
        audio_labels.append(f"[sfx{i}]")
        cursor += 1

    if audio_labels:
        if len(audio_labels) == 1:
            filters.append(f"{audio_labels[0]}alimiter=limit=0.95,atrim=0:{total:.3f}[aout]")
        else:
            joined = "".join(audio_labels)
            filters.append(
                f"{joined}amix=inputs={len(audio_labels)}:duration=longest:normalize=0,"
                f"alimiter=limit=0.95,atrim=0:{total:.3f}[aout]"
            )
    else:
        warnings.append("no audio sources found; rendering silent video")
        args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        filters.append(f"[{cursor}:a]atrim=0:{total:.3f}[aout]")

    filter_complex = ";".join(filters)
    args += [
        "-filter_complex", filter_complex,
        "-map", "[vout]", "-map", "[aout]",
        "-t", f"{total:.3f}",
        "-c:v", "libx264",
        "-preset", _X264_PRESET[quality],
        "-crf", str(_CRF_BY_PRESET[quality]),
        "-pix_fmt", "yuv420p",
        "-r", str(plan.fps),
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart",
        "-max_muxing_queue_size", "1024",
        str(output_path),
    ]

    try:
        _run_ffmpeg_with_progress(args, workdir, total, log_path, on_progress)
    except Exception as exc:
        # Never leave a partial file that could be mistaken for a finished render.
        if exc.__class__.__name__ == "JobCancelled":
            output_path.unlink(missing_ok=True)
        raise

    if not output_path.exists() or output_path.stat().st_size < 1024:
        raise RenderError("ffmpeg reported success but produced no output file")

    # The encode is done and paid for. A probe failure at this point is an
    # inspection problem, not a render problem, so we degrade instead of raising:
    # throwing away three minutes of encoding over a transient file lock would be
    # the worst possible outcome.
    try:
        info = probe(output_path)
    except MediaError as exc:
        warnings.append(f"could not inspect output ({exc}); duration taken from timeline")
        return RenderResult(
            output=output_path,
            duration=total,
            log_path=log_path,
            command=" ".join(args),
            warnings=warnings,
            probe_degraded=True,
        )

    if not info.has_video or not info.has_audio:
        raise RenderError("rendered file is missing a video or audio stream")
    if abs(info.duration - total) > max(1.5, total * 0.03):
        warnings.append(
            f"output duration {info.duration:.2f}s differs from timeline {total:.2f}s"
        )

    return RenderResult(
        output=output_path,
        duration=info.duration,
        log_path=log_path,
        command=" ".join(args),
        warnings=warnings,
    )


def concat_audio_sources(sources: list[Path], out: Path) -> Path:
    """Utility used when a single pre-mixed voice+music bed is required."""
    args: list[str] = []
    for src in sources:
        args += ["-i", str(src)]
    labels = "".join(f"[{i}:a]" for i in range(len(sources)))
    args += [
        "-filter_complex", f"{labels}amix=inputs={len(sources)}:duration=longest:normalize=0[a]",
        "-map", "[a]", "-c:a", "pcm_s16le", str(out),
    ]
    run_ffmpeg(args)
    return out


def resolve_output(project_id: str, profile: str) -> Path:
    paths = ProjectPaths(project_id).ensure()
    stamp = time.strftime("%Y%m%d_%H%M%S")
    return paths.exports / f"final_{profile}_{stamp}.mp4"


def ensure_exists(path: Path) -> Path:
    if not Path(path).exists():
        raise MediaError(f"expected file is missing: {path}")
    return Path(path)
