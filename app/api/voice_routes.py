"""REST API for the Bangla Cartoon Voice Studio.

All business logic lives in ``voice_studio_service``; these handlers only validate
requests, map service errors and return files. Inference is always queued.
"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlmodel import Session

from ..config import PROJECTS_DIR, settings
from ..audio import apply_effects
from ..db import get_session
from ..editor.media import wav_duration
from ..models import DialogueAudioLine, VoiceProfile
from ..paths import PathSafetyError, ProjectPaths, resolve, within
from ..pipeline.job_manager import get_job_manager
from ..providers.tts.base import TTSError, TTSSpec, configured_tts_or_error
from ..services import ConflictError, NotFoundError, ServiceError, ValidationError, voice_studio_service as vs

router = APIRouter(prefix="/api/voice-studio", tags=["voice-studio"])


@contextmanager
def _db() -> Iterator[Session]:
    with get_session() as s:
        yield s


def _fail(exc: ServiceError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


def _media(path: str) -> FileResponse:
    try:
        p = within(PROJECTS_DIR / path, PROJECTS_DIR)
    except PathSafetyError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not p.exists() or not p.is_file():
        raise HTTPException(404, "audio file not found")
    return FileResponse(str(p), media_type="audio/wav", filename=p.name)


# ----------------------------------------------------------------------
# Schemas
# ----------------------------------------------------------------------
class ProfileCreate(BaseModel):
    project_id: str = ""
    name: str
    character_name: str = ""
    description: str = ""
    voice_identity: str = ""
    gender_presentation: str = ""
    age_style: str = ""
    language: str = "bn"
    notes: str = ""
    preset: str = "normal_narrator"
    speed: float = 1.0
    pitch_semitones: float = 0.0
    volume: float = 1.0
    effects_json: dict = Field(default_factory=dict)


class ProfileUpdate(BaseModel):
    name: str | None = None
    character_name: str | None = None
    description: str | None = None
    voice_identity: str | None = None
    gender_presentation: str | None = None
    age_style: str | None = None
    language: str | None = None
    notes: str | None = None
    preset: str | None = None
    speed: float | None = None
    pitch_semitones: float | None = None
    volume: float | None = None
    effects_json: dict | None = None
    is_active: bool | None = None


class LineUpdate(BaseModel):
    profile_id: str | None = None
    character: str | None = None


class GenerateRequest(BaseModel):
    line_ids: list[str] = Field(default_factory=list)
    generate_all_missing: bool = False
    force: bool = False
    preset: str = ""
    overrides: dict = Field(default_factory=dict)


class TestRequest(BaseModel):
    project_id: str
    profile_id: str
    text: str = "একদিন এক গ্রামে এক অদ্ভুত ঘটনা ঘটল।"


# ----------------------------------------------------------------------
# Providers / model / hardware
# ----------------------------------------------------------------------
@router.get("/providers")
def list_providers() -> dict:
    return vs.providers()


@router.get("/hardware")
def get_hardware() -> dict:
    return vs.hardware()


@router.get("/model/status")
def get_model_status() -> dict:
    return vs.model_status()


@router.post("/model/load")
def load_model() -> dict:
    try:
        return vs.load_model()
    except TTSError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/model/unload")
def unload_model() -> dict:
    return vs.unload_model()


@router.post("/model/test")
def test_model(body: TestRequest) -> dict:
    """Queue a short real Bengali inference test; never run it in the request thread."""
    with _db() as s:
        try:
            profile = s.get(VoiceProfile, body.profile_id)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(400, str(exc)) from exc
        if profile is None:
            raise HTTPException(404, "voice profile not found")
        ref = profile.reference_path
        transcript = profile.reference_transcript
        project_id = body.project_id

    def job_fn(progress):
        provider = configured_tts_or_error()
        paths = ProjectPaths(project_id).ensure()
        raw = paths.audio / "model_test_raw.wav"
        out = paths.audio / "model_test.wav"
        spec = TTSSpec(
            text=body.text, out_path=raw, reference_audio=str(resolve(ref)),
            reference_text=transcript, metadata={"reference_audio": str(resolve(ref)), "reference_text": transcript},
        )
        provider.synthesize_many([spec], progress=lambda n, total: progress(n / max(1, total) * 100, "generating"))
        apply_effects(raw, out, normalize=True)
        raw.unlink(missing_ok=True)
        return {"path": str(out), "duration": round(wav_duration(out), 3)}

    job = get_job_manager().submit(project_id, "voice_test", job_fn, kind="voice_test")
    return {"job_id": job.id, "status": job.status}


# ----------------------------------------------------------------------
# Voice profiles
# ----------------------------------------------------------------------
@router.get("/projects/{project_id}/profiles")
def list_profiles(project_id: str) -> dict:
    with _db() as s:
        return {"items": vs.list_profiles(s, project_id)}


@router.post("/projects/{project_id}/profiles")
def create_profile(project_id: str, body: ProfileCreate) -> dict:
    with _db() as s:
        try:
            payload = body.model_dump()
            payload.pop("project_id", None)
            profile = vs.create_profile(s, project_id, **payload)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return {"id": profile.id, "name": profile.name}


@router.patch("/profiles/{profile_id}")
def update_profile(profile_id: str, body: ProfileUpdate) -> dict:
    with _db() as s:
        try:
            profile = vs.update_profile(s, profile_id, body.model_dump(exclude_none=True))
        except ServiceError as exc:
            raise _fail(exc) from exc
        return {"id": profile.id, "preset": profile.preset, "is_active": profile.is_active}


@router.delete("/profiles/{profile_id}")
def delete_profile(profile_id: str, confirm: bool = False) -> dict:
    with _db() as s:
        try:
            return vs.delete_profile(s, profile_id, confirm)
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.post("/profiles/{profile_id}/reference")
async def upload_reference(
    profile_id: str, transcript: str = Form(...), file: UploadFile = File(...)
) -> dict:
    import tempfile
    if not file.filename or Path(file.filename).suffix.lower() not in vs.AUDIO_SUFFIXES:
        raise HTTPException(400, "reference audio must be WAV, MP3, FLAC, OGG or M4A")
    data = await file.read()
    if len(data) > vs.MAX_REFERENCE_BYTES:
        raise HTTPException(400, "reference audio exceeds 50 MB")
    with tempfile.NamedTemporaryFile(suffix=Path(file.filename).suffix.lower(), delete=False) as tmp:
        tmp.write(data)
        path = Path(tmp.name)
    try:
        with _db() as s:
            try:
                profile = vs.upload_reference(s, profile_id, path, transcript)
            except ServiceError as exc:
                raise _fail(exc) from exc
            return {"reference_path": profile.reference_path, "duration": profile.reference_duration}
    finally:
        path.unlink(missing_ok=True)


# ----------------------------------------------------------------------
# Dialogue lines
# ----------------------------------------------------------------------
@router.post("/projects/{project_id}/lines/extract")
def extract_lines(project_id: str, use_approved: bool = True) -> dict:
    with _db() as s:
        try:
            return vs.extract_dialogue(s, project_id, use_approved)
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.get("/projects/{project_id}/lines")
def list_lines(project_id: str, scene_id: str = "", status: str = "") -> dict:
    with _db() as s:
        return {"items": vs.list_lines(s, project_id, scene_id, status)}


@router.patch("/lines/{line_id}")
def update_line(line_id: str, body: LineUpdate) -> dict:
    with _db() as s:
        try:
            if body.profile_id:
                vs.assign_profile(s, line_id, body.profile_id)
            if body.character:
                vs.correct_speaker(s, line_id, body.character)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return {"id": line_id, "updated": True}


@router.post("/lines/{line_id}/generate")
def generate_line(line_id: str) -> dict:
    with _db() as s:
        line = s.get(DialogueAudioLine, line_id)
        project_id = line.project_id if line else ""
    if not project_id:
        raise HTTPException(404, "dialogue line not found")
    with _db() as s:
        try:
            return vs.queue_generation(s, project_id, [line_id], kind="single")
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.post("/projects/{project_id}/generate-batch")
def generate_batch(project_id: str, body: GenerateRequest) -> dict:
    with _db() as s:
        line_ids = list(body.line_ids)
        if body.generate_all_missing:
            rows = vs.list_lines(s, project_id, status="PENDING") + vs.list_lines(s, project_id, status="FAILED")
            line_ids = [r["id"] for r in rows]
        try:
            return vs.queue_generation(s, project_id, line_ids, force=body.force)
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.get("/projects/{project_id}/jobs")
def list_jobs(project_id: str) -> dict:
    with _db() as s:
        return {"items": vs.voice_jobs(s, project_id)}


@router.get("/projects/{project_id}/takes")
def list_takes(project_id: str, line_id: str = "") -> dict:
    with _db() as s:
        return {"items": vs.list_takes(s, project_id, line_id)}


@router.post("/takes/{take_id}/approve")
def approve_take(take_id: str, confirm: bool = False) -> dict:
    with _db() as s:
        try:
            take = vs.approve_take(s, take_id, confirm)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return {"id": take.id, "approval": take.approval, "selected": take.selected}


@router.post("/takes/{take_id}/reject")
def reject_take(take_id: str) -> dict:
    with _db() as s:
        try:
            take = vs.reject_take(s, take_id)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return {"id": take.id, "approval": take.approval}


@router.get("/takes/{take_id}/audio")
def download_take(take_id: str) -> FileResponse:
    with _db() as s:
        try:
            take = vs._take(s, take_id)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _media(take.file_path)


@router.get("/projects/{project_id}/audio/{kind}")
def download_project_audio(project_id: str, kind: str) -> FileResponse:
    paths = ProjectPaths(project_id)
    rel = paths.rel(paths.audio_final / f"{kind}.wav")
    return _media(rel)


# ----------------------------------------------------------------------
# Assembly, sync and stats
# ----------------------------------------------------------------------
@router.post("/projects/{project_id}/assemble/scene/{scene_id}")
def assemble_scene(project_id: str, scene_id: str) -> dict:
    with _db() as s:
        try:
            return vs.assemble_scene(s, project_id, scene_id)
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.post("/projects/{project_id}/assemble/project")
def assemble_project(project_id: str) -> dict:
    with _db() as s:
        try:
            return vs.assemble_project(s, project_id)
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.post("/projects/{project_id}/subtitles/sync")
def sync_subtitles(project_id: str) -> dict:
    with _db() as s:
        try:
            return vs.sync_subtitles(s, project_id)
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.get("/projects/{project_id}/export")
def export_audio(project_id: str) -> dict:
    with _db() as s:
        return vs.export_audio(s, project_id)


@router.get("/projects/{project_id}/stats")
def stats(project_id: str) -> dict:
    with _db() as s:
        return vs.stats(s, project_id)
