"""Bangla Cartoon Voice Studio service layer.

Everything here is shared by the REST API and NiceGUI handlers. Model inference is
never called from a UI request handler; generation goes through the existing persistent
JobManager. Only real generated files are registered, and approved takes are preserved.
"""
from __future__ import annotations

import logging
import os
import platform
import shutil
import time
from pathlib import Path
from typing import Callable, Optional

from sqlmodel import Session, select

from ..audio import apply_effects, preset_settings, prepare_text, sample_rate
from ..config import PROJECTS_DIR, STORAGE_DIR, settings
from ..editor.media import (
    MediaError, concat_wavs, probe, wav_duration, write_silence,
)
from ..engines import script_engine, story_engine, subtitle_engine
from ..models import (
    ApprovalState, AudioAsset, DialogueAudioLine, GenerationJob, JobStatus, Project,
    Script, VoiceGenerationJob, VoiceProfile, VoiceTake, utcnow,
)
from ..paths import ProjectPaths, PathSafetyError, within
from ..pipeline.job_manager import (
    JobCancelled, get_job_manager, raise_if_cancelled,
)
from ..providers.tts.base import (
    TTSError, TTSSpec, configured_tts_or_error, get_tts, tts_providers,
)
from .errors import ConflictError, NotFoundError, ValidationError

log = logging.getLogger(__name__)

AUDIO_SUFFIXES = {".wav", ".mp3", ".flac", ".ogg", ".m4a"}
MAX_REFERENCE_BYTES = 50 * 1024 * 1024


# ----------------------------------------------------------------------
# Providers, model and hardware
# ----------------------------------------------------------------------
def providers() -> dict:
    return {
        "active": settings.tts_provider,
        "providers": tts_providers(),
        "model": settings.indicf5_model,
        "device": settings.indicf5_device,
    }


def hardware() -> dict:
    from ..providers.tts.indicf5 import IndicF5TTS
    provider = IndicF5TTS()
    info = provider.hardware()
    try:
        info["cpu_count"] = os.cpu_count() or 1
    except Exception:  # noqa: BLE001
        info["cpu_count"] = 0
    info["platform"] = platform.platform()
    info["ram_gb"] = _ram_gb()
    info["recommendation"] = _recommendation(info)
    return info


def _ram_gb() -> float:
    try:
        if platform.system() == "Windows":
            import ctypes
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
            return round(stat.ullTotalPhys / (1024 ** 3), 1)
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    return round(int(line.split()[1]) / (1024 ** 2), 1)
    except Exception:  # noqa: BLE001
        pass
    return 0.0


def _recommendation(info: dict) -> str:
    if not info["dependencies"]["torch"] or not info["dependencies"]["transformers"]:
        return "Install IndicF5 dependencies before using local generation."
    if info["dependencies"].get("torch") and not info.get("cuda_available"):
        if info.get("ram_gb", 0) and info["ram_gb"] < 12:
            return "CPU-only with limited RAM: use short lines and a batch size of 1."
        return "CPU inference supported but slow; CUDA is recommended for batch work."
    return "CUDA detected; keep one model loaded and batch conservatively to avoid OOM."


def model_status() -> dict:
    from ..providers.tts.indicf5 import IndicF5TTS
    p = IndicF5TTS()
    cache = Path(settings.indicf5_cache_dir) if settings.indicf5_cache_dir else Path.home() / ".cache" / "huggingface" / "hub"
    return {
        "model": settings.indicf5_model,
        "available": p.available(),
        "loaded": p._model is not None,
        "device": p._device or settings.indicf5_device,
        "cache_dir": str(cache),
        "cache_bytes": _dir_size(cache) if cache.exists() else 0,
        "local_only": settings.indicf5_local_only,
        "license": "MIT model card; Hugging Face gated access; explicit voice-consent terms",
        "note": "IndicF5 conditions on reference audio + its exact transcript. No native emotion tags.",
    }


def load_model() -> dict:
    from ..providers.tts.indicf5 import IndicF5TTS
    p = IndicF5TTS()
    p.load()
    return model_status()


def unload_model() -> dict:
    from ..providers.tts.indicf5 import IndicF5TTS
    p = IndicF5TTS()
    p.unload()
    return model_status()


def _dir_size(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


# ----------------------------------------------------------------------
# Voice profiles
# ----------------------------------------------------------------------
def _profile(session: Session, profile_id: str) -> VoiceProfile:
    row = session.get(VoiceProfile, profile_id)
    if row is None:
        raise NotFoundError("voice profile not found")
    return row


def list_profiles(session: Session, project_id: str = "") -> list[dict]:
    rows = session.exec(
        select(VoiceProfile).where(
            (VoiceProfile.project_id == "") | (VoiceProfile.project_id == project_id)
        ).order_by(VoiceProfile.name)
    ).all()
    return [
        {
            "id": p.id, "project_id": p.project_id, "name": p.name,
            "character_name": p.character_name, "description": p.description,
            "voice_identity": p.voice_identity, "gender_presentation": p.gender_presentation,
            "age_style": p.age_style, "language": p.language, "notes": p.notes,
            "provider": p.provider, "reference_path": p.reference_path,
            "reference_transcript": p.reference_transcript,
            "reference_duration": p.reference_duration,
            "speed": p.speed, "pitch_semitones": p.pitch_semitones,
            "volume": p.volume, "preset": p.preset, "effects": p.effects_json or {},
            "is_active": p.is_active,
        }
        for p in rows
    ]


def create_profile(
    session: Session,
    project_id: str = "",
    name: str = "",
    character_name: str = "",
    description: str = "",
    voice_identity: str = "",
    gender_presentation: str = "",
    age_style: str = "",
    language: str = "bn",
    notes: str = "",
    preset: str = "normal_narrator",
    **extra: object,
) -> VoiceProfile:
    if not name.strip():
        raise ValidationError("voice profile name is required")
    if preset not in __import__("app.audio", fromlist=["PRESETS"]).PRESETS:
        raise ValidationError(f"unknown voice preset: {preset}")
    row = VoiceProfile(
        project_id=project_id, name=name.strip(), character_name=character_name.strip(),
        description=description, voice_identity=voice_identity,
        gender_presentation=gender_presentation, age_style=age_style,
        language=language, notes=notes, preset=preset,
        speed=float(extra.get("speed", 1.0)), pitch_semitones=float(extra.get("pitch_semitones", 0.0)),
        volume=float(extra.get("volume", 1.0)),
        effects_json=dict(extra.get("effects_json") or {}),
    )
    session.add(row)
    session.flush()
    return row


def update_profile(session: Session, profile_id: str, changes: dict) -> VoiceProfile:
    row = _profile(session, profile_id)
    for key in ("name", "character_name", "description", "voice_identity",
                "gender_presentation", "age_style", "language", "notes",
                "reference_transcript", "preset"):
        if key in changes and changes[key] is not None:
            setattr(row, key, str(changes[key]))
    if row.preset not in __import__("app.audio", fromlist=["PRESETS"]).PRESETS:
        raise ValidationError(f"unknown voice preset: {row.preset}")
    for key in ("speed", "pitch_semitones", "volume"):
        if key in changes and changes[key] is not None:
            setattr(row, key, float(changes[key]))
    if "effects_json" in changes and isinstance(changes["effects_json"], dict):
        row.effects_json = changes["effects_json"]
    if "is_active" in changes:
        row.is_active = bool(changes["is_active"])
    row.updated_at = utcnow()
    session.add(row)
    session.flush()
    return row


def delete_profile(session: Session, profile_id: str, confirm: bool = False) -> dict:
    if not confirm:
        raise ValidationError("deleting a voice profile requires confirm=true")
    row = _profile(session, profile_id)
    rel = row.reference_path
    session.delete(row)
    session.flush()
    if rel:
        try:
            path = within(ProjectPaths(row.project_id or "global").root.parent / rel, PROJECTS_DIR)
            path.unlink(missing_ok=True)
        except (PathSafetyError, OSError):
            log.warning("reference file kept: %s", rel)
    return {"deleted": profile_id}


def upload_reference(
    session: Session, profile_id: str, source: Path, transcript: str
) -> VoiceProfile:
    row = _profile(session, profile_id)
    src = Path(source)
    if not src.exists():
        raise ValidationError("reference audio does not exist")
    if src.suffix.lower() not in AUDIO_SUFFIXES:
        raise ValidationError(f"unsupported reference format: {src.suffix}")
    if src.stat().st_size > MAX_REFERENCE_BYTES:
        raise ValidationError("reference audio exceeds 50 MB")
    if not transcript.strip():
        raise ValidationError("the exact reference transcript is required by IndicF5")
    owner = row.project_id or "_global"
    dest_dir = ProjectPaths(owner).root / "audio" / "voices" / _safe_key(row.name)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / "reference.wav"
    if src.resolve() != dest.resolve():
        if src.suffix.lower() == ".wav":
            shutil.copy2(src, dest)
        else:
            from ..editor.media import to_wav
            try:
                to_wav(src, dest)
            except MediaError as exc:
                raise ValidationError(f"could not convert reference audio: {exc}") from exc
    row.reference_path = ProjectPaths(owner).rel(dest)
    row.reference_transcript = transcript.strip()
    try:
        row.reference_duration = round(wav_duration(dest), 3)
    except (OSError, EOFError, MediaError):
        row.reference_duration = 0.0
    row.updated_at = utcnow()
    session.add(row)
    session.flush()
    return row


def _safe_key(name: str) -> str:
    import re
    key = re.sub(r"[^a-zA-Z0-9\u0980-\u09FF]+", "-", name.strip()).strip("-").lower()
    return (key or "voice")[:48]


# ----------------------------------------------------------------------
# Dialogue extraction and assignment
# ----------------------------------------------------------------------
def extract_dialogue(session: Session, project_id: str, use_approved: bool = True) -> dict:
    """Import the project's structured script into editable dialogue lines."""
    script = (
        story_engine.latest_approved_story(session, project_id)
        and script_engine.approved_script(session, project_id)
    ) if use_approved else script_engine.latest_script(session, project_id)
    if script is None:
        script = script_engine.latest_script(session, project_id)
    if script is None:
        raise ValidationError("generate a script before importing dialogue")
    doc = script_engine.load_script_doc(script)
    profiles = list_profiles(session, project_id)
    by_char = {p["character_name"].strip().lower(): p["id"] for p in profiles if p["character_name"]}
    created, skipped = 0, 0
    for scene in doc.scenes:
        for shot in scene.shots:
            entries: list[tuple[str, str, str, float]] = []
            if shot.narration_bn.strip():
                entries.append(("N", "Narrator", shot.narration_bn.strip(), 0.35))
            for i, line in enumerate(shot.dialogue, start=1):
                entries.append(("D", line.speaker, line.text_bn.strip(), 0.25))
            counters: dict[str, int] = {}
            for kind, speaker, text, pause in entries:
                if not text:
                    continue
                counters[kind] = counters.get(kind, 0) + 1
                line_key = f"{shot.shot_id}_{kind}_{counters[kind]:03d}"
                existing = session.exec(
                    select(DialogueAudioLine).where(
                        DialogueAudioLine.project_id == project_id,
                        DialogueAudioLine.line_key == line_key,
                    )
                ).first()
                if existing:
                    skipped += 1
                    continue
                prepared = prepare_text(text, project_id=project_id)
                session.add(DialogueAudioLine(
                    project_id=project_id, scene_id=scene.scene_id, shot_id=shot.shot_id,
                    line_key=line_key, character=speaker,
                    text_original=prepared.original, text_prepared=prepared.prepared,
                    delivery="storytelling" if kind == "N" else "dialogue",
                    pause_after=pause, profile_id=by_char.get(speaker.strip().lower(), ""),
                ))
                created += 1
    session.flush()
    return {"created": created, "skipped_existing": skipped, "scenes": len(doc.scenes)}


def list_lines(session: Session, project_id: str, scene_id: str = "", status: str = "") -> list[dict]:
    query = select(DialogueAudioLine).where(DialogueAudioLine.project_id == project_id)
    if scene_id:
        query = query.where(DialogueAudioLine.scene_id == scene_id)
    if status:
        query = query.where(DialogueAudioLine.status == status)
    rows = session.exec(query.order_by(DialogueAudioLine.scene_id, DialogueAudioLine.id)).all()
    takes = session.exec(select(VoiceTake).where(VoiceTake.project_id == project_id)).all()
    by_line: dict[str, list[VoiceTake]] = {}
    for t in takes:
        by_line.setdefault(t.line_id, []).append(t)
    return [
        {
            "id": r.id, "line_key": r.line_key, "scene_id": r.scene_id, "shot_id": r.shot_id,
            "character": r.character, "text_original": r.text_original,
            "text_prepared": r.text_prepared, "delivery": r.delivery,
            "pause_after": r.pause_after, "profile_id": r.profile_id,
            "status": r.status, "error": r.error, "duration": r.duration,
            "takes": [
                {"id": t.id, "take": t.take, "path": t.file_path,
                 "duration": t.duration, "approval": t.approval, "selected": t.selected,
                 "sample_rate": t.sample_rate, "params": t.params_json}
                for t in sorted(by_line.get(r.id, []), key=lambda x: x.take)
            ],
        }
        for r in rows
    ]


def assign_profile(session: Session, line_id: str, profile_id: str) -> DialogueAudioLine:
    row = session.get(DialogueAudioLine, line_id)
    if row is None:
        raise NotFoundError("dialogue line not found")
    profile = session.get(VoiceProfile, profile_id)
    if profile is None:
        raise NotFoundError("voice profile not found")
    row.profile_id = profile_id
    row.character = profile.character_name or row.character
    session.add(row)
    session.flush()
    return row


def correct_speaker(session: Session, line_id: str, character: str) -> DialogueAudioLine:
    row = session.get(DialogueAudioLine, line_id)
    if row is None:
        raise NotFoundError("dialogue line not found")
    if not character.strip():
        raise ValidationError("speaker cannot be empty")
    row.character = character.strip()
    session.add(row)
    session.flush()
    return row


# ----------------------------------------------------------------------
# Generation (synchronous core used by jobs)
# ----------------------------------------------------------------------
def _reference_for(session: Session, profile: VoiceProfile) -> tuple[Path, str]:
    if not profile.reference_path or not profile.reference_transcript.strip():
        raise ValidationError(
            f"voice profile '{profile.name}' has no reference audio/transcript; IndicF5 requires both"
        )
    from ..paths import resolve
    path = resolve(profile.reference_path)
    if not path.exists():
        raise ValidationError(f"reference audio missing for profile '{profile.name}'")
    return path, profile.reference_transcript


def generate_line(
    session: Session,
    line_id: str,
    *,
    profile_id: str = "",
    preset: str = "",
    overrides: dict | None = None,
    progress: Callable[[float, str], None] | None = None,
    force: bool = False,
) -> VoiceTake:
    """Generate one real take. Approved takes are never replaced."""
    line = session.get(DialogueAudioLine, line_id)
    if line is None:
        raise NotFoundError("dialogue line not found")
    if line.status == ApprovalState.APPROVED.value and not force:
        raise ConflictError("this line is approved; regenerate explicitly to create another take")
    profile = session.get(VoiceProfile, profile_id or line.profile_id)
    if profile is None or not profile.is_active:
        raise ValidationError("assign an active voice profile to this line first")
    ref_audio, ref_text = _reference_for(session, profile)
    provider = configured_tts_or_error()
    params = preset_settings(preset or profile.preset, overrides or {})
    params["speed"] = float(overrides.get("speed", profile.speed)) if overrides else profile.speed
    params["volume"] = float(overrides.get("volume", profile.volume)) if overrides else profile.volume
    params["pitch_semitones"] = float(
        overrides.get("pitch_semitones", profile.pitch_semitones)
    ) if overrides else profile.pitch_semitones
    params["silence_after"] = float(line.pause_after or 0.0)

    paths = ProjectPaths(line.project_id).ensure()
    line_dir = paths.dialogue / line.scene_id / _safe_key(line.line_key)
    line_dir.mkdir(parents=True, exist_ok=True)
    existing = session.exec(
        select(VoiceTake).where(VoiceTake.project_id == line.project_id, VoiceTake.line_id == line.id)
    ).all()
    take_no = max([t.take for t in existing] + [0]) + 1
    raw = line_dir / f"raw_take_{take_no:03d}.wav"
    final = line_dir / f"take_{take_no:03d}.wav"

    spec = TTSSpec(
        text=line.text_prepared or line.text_original,
        out_path=raw, reference_audio=str(ref_audio), reference_text=ref_text,
        profile_id=profile.id, metadata={"reference_audio": str(ref_audio), "reference_text": ref_text},
    )
    try:
        provider.synthesize_many([spec])
        apply_effects(raw, final, **params)
    finally:
        raw.unlink(missing_ok=True)
    duration = round(wav_duration(final), 3)
    take = VoiceTake(
        project_id=line.project_id, line_id=line.id, take=take_no,
        file_path=paths.rel(final), duration=duration,
        sample_rate=sample_rate(final), profile_id=profile.id,
        provider=provider.name, model=settings.indicf5_model if provider.name.startswith("indic") else "edge",
        params_json=params, approval=ApprovalState.DRAFT.value, selected=not any(t.approval == ApprovalState.APPROVED.value for t in existing),
    )
    session.add(take)
    line.status = "GENERATED"
    line.error = ""
    line.duration = duration
    line.updated_at = utcnow()
    session.add(line)
    session.flush()
    if take.selected:
        _rebuild_audio_layout(session, line.project_id)
    if progress:
        progress(100, f"line {line.line_key} generated")
    return take


def generate_batch(
    session: Session,
    project_id: str,
    line_ids: list[str],
    *,
    progress: Callable[[float, str], None] | None = None,
    force: bool = False,
) -> dict:
    generated, failed = [], []
    for i, line_id in enumerate(line_ids, start=1):
        raise_if_cancelled()
        try:
            take = generate_line(session, line_id, force=force)
            generated.append(take.id)
        except Exception as exc:  # noqa: BLE001 - one bad line must not kill the batch
            line = session.get(DialogueAudioLine, line_id)
            if line:
                line.status = "FAILED"
                line.error = str(exc)[:500]
                session.add(line)
            failed.append({"line_id": line_id, "error": str(exc)[:500]})
        session.flush()
        if progress:
            progress(i / max(1, len(line_ids)) * 100, f"{i}/{len(line_ids)} lines")
    return {"generated": generated, "failed": failed}


def queue_generation(
    session: Session,
    project_id: str,
    line_ids: list[str],
    kind: str = "batch",
    *,
    force: bool = False,
) -> dict:
    """Queue real inference on the persistent job manager with idempotency."""
    if not line_ids:
        raise ValidationError("no dialogue lines selected")
    key = f"voice-{project_id}-{'-'.join(sorted(line_ids))}-{int(time.time() // 60)}"
    existing = session.exec(
        select(GenerationJob).where(
            GenerationJob.idempotency_key == key,
            GenerationJob.status.in_([JobStatus.QUEUED.value, JobStatus.RUNNING.value]),
        )
    ).first()
    if existing:
        return {"job_id": existing.id, "status": existing.status, "duplicate": True}
    record = VoiceGenerationJob(
        project_id=project_id, kind=kind, line_ids=list(line_ids),
        status=JobStatus.QUEUED.value,
    )
    session.add(record)
    session.flush()
    record_id = record.id

    def job_fn(progress):
        def track(pct, msg):
            with get_session() as s:
                row = s.get(VoiceGenerationJob, record_id)
                if row:
                    row.progress = round(pct, 2)
                    row.updated_at = utcnow()
                    s.add(row)
            progress(pct, msg)

        with get_session() as s:
            row = s.get(VoiceGenerationJob, record_id)
            if row:
                row.status = JobStatus.RUNNING.value
                s.add(row)
        try:
            result = generate_batch(s, project_id, line_ids, progress=track, force=force)
            with get_session() as s:
                row = s.get(VoiceGenerationJob, record_id)
                if row:
                    row.status = JobStatus.COMPLETED.value
                    row.progress = 100.0
                    row.updated_at = utcnow()
                    s.add(row)
            return result
        except JobCancelled:
            with get_session() as s:
                row = s.get(VoiceGenerationJob, record_id)
                if row:
                    row.status = JobStatus.CANCELLED.value
                    s.add(row)
            raise
        except Exception as exc:  # noqa: BLE001
            with get_session() as s:
                row = s.get(VoiceGenerationJob, record_id)
                if row:
                    row.status = JobStatus.FAILED.value
                    row.error = str(exc)[:500]
                    s.add(row)
            raise

    job = get_job_manager().submit(
        project_id, "voice_batch", job_fn, kind="voice",
        provider=settings.tts_provider, model=settings.indicf5_model,
        idempotency_key=key, request={"line_ids": line_ids, "force": force},
    )
    record.job_id = job.id
    session.add(record)
    session.flush()
    return {"job_id": job.id, "voice_job_id": record.id, "status": job.status, "duplicate": False}


def voice_jobs(session: Session, project_id: str) -> list[dict]:
    rows = session.exec(
        select(VoiceGenerationJob).where(VoiceGenerationJob.project_id == project_id)
        .order_by(VoiceGenerationJob.created_at.desc())
    ).all()
    return [
        {"id": r.id, "job_id": r.job_id, "kind": r.kind, "status": r.status,
         "progress": r.progress, "error": r.error, "lines": len(r.line_ids or []),
         "created_at": r.created_at.isoformat()}
        for r in rows
    ]


# ----------------------------------------------------------------------
# Takes, approval and assembly
# ----------------------------------------------------------------------
def _take(session: Session, take_id: str) -> VoiceTake:
    row = session.get(VoiceTake, take_id)
    if row is None:
        raise NotFoundError("voice take not found")
    return row


def approve_take(session: Session, take_id: str, confirm: bool = False) -> VoiceTake:
    take = _take(session, take_id)
    line = session.get(DialogueAudioLine, take.line_id)
    if line is None:
        raise NotFoundError("dialogue line not found")
    previously = session.exec(
        select(VoiceTake).where(
            VoiceTake.line_id == line.id, VoiceTake.approval == ApprovalState.APPROVED.value
        )
    ).all()
    if previously and not confirm:
        raise ConflictError("this line already has an approved take; pass confirm=true to replace it")
    for other in previously:
        other.approval = ApprovalState.REJECTED.value
        other.selected = False
        session.add(other)
    take.approval = ApprovalState.APPROVED.value
    take.selected = True
    session.add(take)
    line.status = ApprovalState.APPROVED.value
    line.duration = take.duration
    session.add(line)
    session.flush()
    _rebuild_audio_layout(session, take.project_id)
    return take


def reject_take(session: Session, take_id: str) -> VoiceTake:
    take = _take(session, take_id)
    if take.selected:
        raise ConflictError("deselect this take before rejecting it")
    take.approval = ApprovalState.REJECTED.value
    session.add(take)
    session.flush()
    _rebuild_audio_layout(session, take.project_id)
    return take


def _rebuild_audio_layout(session: Session, project_id: str) -> None:
    """Project the approved takes onto the measured timeline used by subtitles."""
    old = session.exec(
        select(AudioAsset).where(AudioAsset.project_id == project_id)
    ).all()
    for row in old:
        if (row.metadata_json or {}).get("source") == "voice_studio":
            session.delete(row)
    session.flush()
    lines = session.exec(
        select(DialogueAudioLine).where(DialogueAudioLine.project_id == project_id)
        .order_by(DialogueAudioLine.scene_id, DialogueAudioLine.id)
    ).all()
    takes = {t.line_id: t for t in approved_takes(session, project_id)}
    cursor = 0.0
    for line in lines:
        take = takes.get(line.id)
        if take is None:
            continue
        start = round(cursor + 0.2, 3)
        session.add(AudioAsset(
            project_id=project_id, scene_id=line.scene_id, shot_id=line.shot_id,
            kind="narration" if line.character.strip().lower() == "narrator" else "dialogue",
            speaker=line.character, line_index=1, text_bn=line.text_original,
            file_path=take.file_path, provider="voice_studio",
            voice=take.profile_id, duration=take.duration, start_time=start,
            metadata_json={"source": "voice_studio", "take_id": take.id, "line_id": line.id},
        ))
        cursor = round(start + take.duration + max(0.0, float(line.pause_after or 0.0)), 3)
    session.flush()
    _write_complete_voice_track(session, project_id, lines, takes)


def _write_complete_voice_track(
    session: Session,
    project_id: str,
    lines: list[DialogueAudioLine],
    takes: dict[str, VoiceTake],
) -> None:
    """Write the exact file the FFmpeg timeline expects (48 kHz, in order)."""
    pieces: list[Path] = []
    paths = ProjectPaths(project_id).ensure()
    for line in lines:
        take = takes.get(line.id)
        if take is None:
            continue
        take_path = within(PROJECTS_DIR / take.file_path, PROJECTS_DIR)
        if take_path.exists():
            pieces.append(_as_48k(take_path))
        gap = max(0.0, float(line.pause_after or 0.0))
        if gap:
            pieces.append(write_silence(paths.audio / f"layout_gap_{line.id}.wav", gap))
    target = paths.audio_final / "complete_voice_track.wav"
    if pieces:
        try:
            concat_wavs(pieces, target)
        except MediaError as exc:  # never destroy a previously good track
            log.warning("voice layout track not rebuilt: %s", exc)
        finally:
            _cleanup_48k(pieces)
            for p in pieces:
                if p.name.startswith("layout_gap_"):
                    p.unlink(missing_ok=True)
    elif target.exists():
        target.unlink(missing_ok=True)


def reprocess_take(
    session: Session, take_id: str, *, preset: str = "", overrides: dict | None = None
) -> VoiceTake:
    """Create a new take by applying real DSP to an existing take (A/B comparison)."""
    source = _take(session, take_id)
    src_path = within(PROJECTS_DIR / source.file_path, PROJECTS_DIR)
    if not src_path.exists():
        raise ValidationError("source take is missing")
    params = preset_settings(preset or "normal_narrator", overrides or {})
    parent = src_path.parent
    next_no = max([t.take for t in session.exec(
        select(VoiceTake).where(VoiceTake.line_id == source.line_id)
    ).all()] + [0]) + 1
    dest = parent / f"take_{next_no:03d}.wav"
    apply_effects(src_path, dest, **params)
    take = VoiceTake(
        project_id=source.project_id, line_id=source.line_id, take=next_no,
        file_path=ProjectPaths(source.project_id).rel(dest),
        duration=round(wav_duration(dest), 3), sample_rate=sample_rate(dest),
        profile_id=source.profile_id, provider="post_process", model="ffmpeg",
        params_json={**source.params_json, **params, "derived_from": source.id},
        approval=ApprovalState.DRAFT.value, selected=False,
    )
    session.add(take)
    session.flush()
    return take


def list_takes(session: Session, project_id: str, line_id: str = "") -> list[dict]:
    query = select(VoiceTake).where(VoiceTake.project_id == project_id)
    if line_id:
        query = query.where(VoiceTake.line_id == line_id)
    return [
        {"id": t.id, "line_id": t.line_id, "take": t.take, "path": t.file_path,
         "duration": t.duration, "sample_rate": t.sample_rate, "approval": t.approval,
         "selected": t.selected, "params": t.params_json, "profile_id": t.profile_id}
        for t in session.exec(query.order_by(VoiceTake.line_id, VoiceTake.take)).all()
    ]


def approved_takes(session: Session, project_id: str) -> list[VoiceTake]:
    return session.exec(
        select(VoiceTake).where(
            VoiceTake.project_id == project_id,
            VoiceTake.approval == ApprovalState.APPROVED.value,
        )
    ).all()


def _as_48k(path: Path) -> Path:
    """The existing timeline/subtitle stack uses 48 kHz; resample studio takes."""
    if sample_rate(path) == 48000:
        return path
    dest = path.with_name(f"_48k_{path.stem}.wav")
    apply_effects(path, dest, target_rate=48000)
    return dest


def _cleanup_48k(pieces: list[Path]) -> None:
    for p in pieces:
        if p.name.startswith("_48k_"):
            p.unlink(missing_ok=True)


def assemble_scene(session: Session, project_id: str, scene_id: str) -> dict:
    """Concat approved takes in line order with the configured pauses."""
    lines = session.exec(
        select(DialogueAudioLine).where(
            DialogueAudioLine.project_id == project_id, DialogueAudioLine.scene_id == scene_id
        )
    ).all()
    takes = {t.line_id: t for t in approved_takes(session, project_id)}
    pieces: list[Path] = []
    total = 0.0
    for line in sorted(lines, key=lambda l: l.id):
        take = takes.get(line.id)
        if take is None:
            continue
        path = within(PROJECTS_DIR / take.file_path, PROJECTS_DIR)
        if not path.exists():
            continue
        pieces.append(path)
        total += take.duration
        gap = max(0.0, float(line.pause_after or 0.0))
        if gap:
            gap_path = write_silence(path.parent / f"gap_{line.id}.wav", gap)
            pieces.append(gap_path)
            total += gap
    if not pieces:
        raise ValidationError(f"scene {scene_id} has no approved audio")
    paths = ProjectPaths(project_id).ensure()
    out = paths.root / "audio" / "scenes" / f"{scene_id}_mix.wav"
    out.parent.mkdir(parents=True, exist_ok=True)
    prepared = [_as_48k(p) for p in pieces]
    try:
        concat_wavs(prepared, out)
    finally:
        _cleanup_48k(prepared)
        for p in pieces:
            if p.name.startswith("gap_"):
                p.unlink(missing_ok=True)
    _register_mix(session, project_id, out, f"scene:{scene_id}")
    return {"scene_id": scene_id, "path": str(out), "duration": round(wav_duration(out), 3)}


def assemble_project(session: Session, project_id: str) -> dict:
    scenes = session.exec(
        select(DialogueAudioLine.scene_id).where(DialogueAudioLine.project_id == project_id)
        .distinct()
    ).all()
    pieces: list[Path] = []
    for row in scenes:
        scene_id = row if isinstance(row, str) else row[0]
        mix = ProjectPaths(project_id).root / "audio" / "scenes" / f"{scene_id}_mix.wav"
        if not mix.exists():
            try:
                assemble_scene(session, project_id, scene_id)
            except ValidationError:
                continue
        if mix.exists():
            pieces.append(mix)
    if not pieces:
        raise ValidationError("no approved dialogue audio to assemble")
    paths = ProjectPaths(project_id).ensure()
    out = paths.audio_final / "final_mix.wav"
    prepared = [_as_48k(p) for p in pieces]
    try:
        concat_wavs(prepared, out)
    finally:
        _cleanup_48k(prepared)
    _register_mix(session, project_id, out, "project")
    return {"path": str(out), "duration": round(wav_duration(out), 3), "scenes": len(pieces)}


def _register_mix(session: Session, project_id: str, path: Path, scope: str) -> None:
    session.add(AudioAsset(
        project_id=project_id, kind="mix", file_path=ProjectPaths(project_id).rel(path),
        duration=round(wav_duration(path), 3), provider="voice_studio",
        metadata_json={"scope": scope, "source": "voice_studio"},
    ))
    session.flush()


def sync_subtitles(session: Session, project_id: str) -> dict:
    """Rebuild subtitles from the *measured* voice-studio audio layout."""
    project = session.get(Project, project_id)
    if project is None:
        raise NotFoundError("project not found")
    from ..engines.subtitle_engine import SubtitleEngine
    row = SubtitleEngine(session).generate(project)
    return {"id": row.id, "segments": len(row.segments_json or []),
            "note": "segment boundaries use measured line durations; word-level alignment is not available"}


def stats(session: Session, project_id: str) -> dict:
    profiles = session.exec(
        select(VoiceProfile).where(VoiceProfile.project_id == project_id)
    ).all()
    lines = session.exec(
        select(DialogueAudioLine).where(DialogueAudioLine.project_id == project_id)
    ).all()
    takes = session.exec(select(VoiceTake).where(VoiceTake.project_id == project_id)).all()
    jobs = session.exec(
        select(VoiceGenerationJob).where(VoiceGenerationJob.project_id == project_id)
        .order_by(VoiceGenerationJob.created_at.desc())
    ).all()
    root = ProjectPaths(project_id).root
    storage = sum(p.stat().st_size for p in root.rglob("*") if p.is_file()) if root.exists() else 0
    return {
        "profiles": len(profiles),
        "lines": len(lines),
        "approved_lines": sum(1 for l in lines if l.status == ApprovalState.APPROVED.value),
        "takes": len(takes),
        "generated_duration": round(sum(t.duration for t in takes), 2),
        "storage_bytes": storage,
        "active_provider": settings.tts_provider,
        "recent_jobs": [
            {"kind": j.kind, "status": j.status, "progress": j.progress,
             "error": j.error, "created_at": j.created_at.isoformat()}
            for j in jobs[:8]
        ],
    }


def export_audio(session: Session, project_id: str) -> dict:
    """Export narration/dialogue/final mix WAVs with real measured durations."""
    paths = ProjectPaths(project_id).ensure()
    out = {}
    for kind, name in (("narration", "narration.wav"), ("dialogue", "dialogue.wav"), ("mix", "final_mix.wav")):
        rows = session.exec(
            select(AudioAsset).where(AudioAsset.project_id == project_id, AudioAsset.kind == kind)
        ).all()
        files = [within(PROJECTS_DIR / r.file_path, PROJECTS_DIR) for r in rows]
        files = [f for f in files if f.exists()]
        if not files:
            continue
        dest = paths.audio_final / name
        prepared = [_as_48k(f) for f in files]
        try:
            concat_wavs(prepared, dest)
        finally:
            _cleanup_48k(prepared)
        out[kind] = {"path": str(dest), "duration": round(wav_duration(dest), 3)}
    return out
