"""Management REST endpoints backed by the shared service layer.

UI handlers call the same functions, so validation and persistence cannot drift
between the two front ends. Every path that touches a project is checked for
existence, and destructive operations require an explicit ``confirm`` flag.
"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlmodel import Session

from ..db import get_session
from ..models import Project
from ..services import (
    ConflictError, NotFoundError, ServiceError, ValidationError,
    asset_service, character_service, environment_service, export_service,
    project_service, script_service, story_service, subtitle_service, system_service,
)

router = APIRouter(prefix="/api", tags=["management"])


@contextmanager
def _db() -> Iterator[Session]:
    with get_session() as session:
        yield session


def _fail(exc: ServiceError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


def _ok(**kwargs: object) -> dict:
    return kwargs


# ----------------------------------------------------------------------
# Request models (validated at the trust boundary)
# ----------------------------------------------------------------------
class ProjectUpdate(BaseModel):
    title: str | None = None
    idea: str | None = None
    description: str | None = None
    genre: str | None = None
    target_minutes: int | None = Field(default=None, ge=1, le=15)
    export_profile: str | None = None
    title_en: str | None = None


class StoryEdit(BaseModel):
    title: str | None = None
    synopsis: str | None = None
    body_bn: str | None = None
    moral: str | None = None
    youtube_description: str | None = None
    opening_hook: str | None = None
    main_conflict: str | None = None
    climax: str | None = None
    ending: str | None = None
    expected_version: int | None = None


class RewriteRequest(BaseModel):
    index: int = Field(ge=0)
    instruction: str = ""


class SceneEdit(BaseModel):
    title: str | None = None
    location: str | None = None
    time_of_day: str | None = None
    visual_description: str | None = None
    narration_bn: str | None = None
    sound_effects: list[str] | None = None
    characters: list[str] | None = None
    expected_version: int | None = None


class ShotEdit(BaseModel):
    action: str | None = None
    visual_description: str | None = None
    duration_seconds: float | None = Field(default=None, gt=0, le=60)
    narration_bn: str | None = None
    lighting: str | None = None
    animation: str | None = None
    camera: dict | None = None
    characters: list[str] | None = None
    dialogue: list[dict] | None = None
    sound_effects: list[str] | None = None
    expected_version: int | None = None


class OrderRequest(BaseModel):
    ordered_ids: list[str]


class MergeRequest(BaseModel):
    with_shot_id: str


class CharacterEdit(BaseModel):
    name: str | None = None
    name_bn: str | None = None
    age_appearance: str | None = None
    height: str | None = None
    body_type: str | None = None
    face: str | None = None
    hair: str | None = None
    skin_tone: str | None = None
    palette: str | None = None
    outfit: str | None = None
    accessories: str | None = None
    personality: str | None = None
    negative: str | None = None
    role: str | None = None
    voice_profile: dict | None = None
    approval: str | None = None
    locked: bool | None = None


class VoiceRequest(BaseModel):
    voice: str = Field(min_length=1)
    role: str = ""


class EnvironmentEdit(BaseModel):
    name: str | None = None
    name_bn: str | None = None
    description: str | None = None
    architecture: str | None = None
    palette: str | None = None
    continuity_notes: str | None = None
    lighting_presets: list[str] | None = None
    props: list[str] | None = None
    approval: str | None = None


class LicenseRequest(BaseModel):
    kind: str = "music"
    name: str
    license: str = Field(min_length=1)
    verified: bool = False


class AudioAssign(BaseModel):
    kind: str
    path: str
    scene_id: str = ""
    shot_id: str = ""
    volume: float = 0.35
    start: float = 0.0
    end: float = 0.0
    fade_in: float = 0.0
    fade_out: float = 0.0
    loop: bool = False


class SubtitleStyle(BaseModel):
    font: str | None = None
    font_size: int | None = None
    primary_colour: str | None = None
    outline_colour: str | None = None
    back_colour: str | None = None
    outline: int | None = None
    shadow: int | None = None
    alignment: int | None = None
    margin_v: int | None = None
    max_chars: int | None = None
    max_lines: int | None = None
    speaker_labels: bool | None = None


class TimingAdjust(BaseModel):
    offset: float = 0.0
    scale: float = 1.0


class SegmentEdit(BaseModel):
    start: float | None = None
    end: float | None = None
    text: str | None = None


# ----------------------------------------------------------------------
# Projects
# ----------------------------------------------------------------------
@router.patch("/projects/{project_id}")
def update_project(project_id: str, body: ProjectUpdate) -> dict:
    with _db() as s:
        try:
            project = project_service.update(s, project_id, body.model_dump(exclude_none=True))
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(project=project.model_dump(mode="json"))


@router.delete("/projects/{project_id}")
def delete_project(project_id: str, confirm: bool = False) -> dict:
    with _db() as s:
        try:
            return project_service.delete(s, project_id, confirm=confirm)
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.post("/projects/{project_id}/duplicate")
def duplicate_project(project_id: str, title: str = "") -> dict:
    with _db() as s:
        try:
            p = project_service.duplicate(s, project_id, title)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(id=p.id, title=p.title)


@router.post("/projects/{project_id}/archive")
def archive_project(project_id: str) -> dict:
    with _db() as s:
        try:
            return _ok(status=project_service.archive(s, project_id).status)
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.post("/projects/{project_id}/unarchive")
def unarchive_project(project_id: str) -> dict:
    with _db() as s:
        try:
            return _ok(status=project_service.unarchive(s, project_id).status)
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.post("/projects/{project_id}/backup")
def backup_project(project_id: str) -> dict:
    with _db() as s:
        try:
            return _ok(path=str(project_service.backup(s, project_id)))
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.get("/backups")
def list_backups() -> dict:
    return {"items": project_service.list_backups()}


@router.post("/backups/restore")
def restore_backup(filename: str, title: str = "") -> dict:
    with _db() as s:
        try:
            p = project_service.restore(s, Path(filename), title)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(id=p.id, title=p.title)


# ----------------------------------------------------------------------
# Stories
# ----------------------------------------------------------------------
@router.patch("/stories/{story_id}")
def edit_story(story_id: str, body: StoryEdit) -> dict:
    with _db() as s:
        try:
            story = story_service.edit(s, story_id, body.model_dump(exclude_none=True))
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(id=story.id, version=story.version, approval=story.approval)


@router.get("/stories/{story_id}/versions")
def story_versions(story_id: str, project_id: str) -> dict:
    with _db() as s:
        try:
            story_service.get(s, story_id)
            return {"items": story_service.list_versions(s, project_id)}
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.post("/stories/{story_id}/restore")
def restore_story(story_id: str) -> dict:
    with _db() as s:
        try:
            story = story_service.restore_version(s, story_id)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(id=story.id, version=story.version)


@router.post("/stories/{story_id}/reject")
def reject_story(story_id: str, reason: str = "") -> dict:
    with _db() as s:
        try:
            return _ok(approval=story_service.reject(s, story_id, reason).approval)
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.post("/stories/{story_id}/regenerate")
def regenerate_story(story_id: str) -> dict:
    with _db() as s:
        try:
            source = story_service.get(s, story_id)
            project = s.get(Project, source.project_id)
            if project is None:
                raise NotFoundError("project not found")
            from ..schemas import StoryRequest
            req = StoryRequest(
                idea=project.idea, genre=source.genre or project.genre,
                target_minutes=project.target_minutes, moral=source.moral,
            )
            story = story_service.regenerate(s, project, req)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(id=story.id, version=story.version)


@router.post("/stories/{story_id}/rewrite")
def rewrite_story(story_id: str, body: RewriteRequest) -> dict:
    with _db() as s:
        try:
            story = story_service.rewrite_paragraph(s, story_id, body.index, body.instruction)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(id=story.id, version=story.version, paragraphs=len(story.body_bn.split("\n\n")))


@router.post("/stories/{story_id}/expand")
def expand_story(story_id: str) -> dict:
    with _db() as s:
        try:
            story = story_service.expand(s, story_id)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(id=story.id, version=story.version, body_length=len(story.body_bn))


@router.post("/stories/{story_id}/shorten")
def shorten_story(story_id: str) -> dict:
    with _db() as s:
        try:
            story = story_service.shorten(s, story_id)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(id=story.id, version=story.version, body_length=len(story.body_bn))


@router.post("/stories/{story_id}/improve-dialogue")
def improve_story_dialogue(story_id: str) -> dict:
    with _db() as s:
        try:
            story = story_service.improve_dialogue(s, story_id)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(id=story.id, version=story.version)


# ----------------------------------------------------------------------
# Scripts / scenes / shots
# ----------------------------------------------------------------------
@router.patch("/scripts/{script_id}/scenes/{scene_id}")
def edit_scene(script_id: str, scene_id: str, body: SceneEdit) -> dict:
    with _db() as s:
        try:
            return _ok(scene=script_service.update_scene(s, script_id, scene_id, body.model_dump(exclude_none=True)))
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.patch("/scripts/{script_id}/shots/{shot_id}")
def edit_shot(script_id: str, shot_id: str, body: ShotEdit) -> dict:
    with _db() as s:
        try:
            return _ok(shot=script_service.update_shot(s, script_id, shot_id, body.model_dump(exclude_none=True)))
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.post("/scripts/{script_id}/scenes")
def add_scene(script_id: str, after_scene_id: str = "") -> dict:
    with _db() as s:
        try:
            return _ok(scene=script_service.add_scene(s, script_id, after_scene_id or None))
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.delete("/scripts/{script_id}/scenes/{scene_id}")
def delete_scene(script_id: str, scene_id: str, confirm: bool = False) -> dict:
    with _db() as s:
        try:
            return script_service.delete_scene(s, script_id, scene_id, confirm)
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.post("/scripts/{script_id}/scenes/{scene_id}/duplicate")
def duplicate_scene(script_id: str, scene_id: str) -> dict:
    with _db() as s:
        try:
            return _ok(scene=script_service.duplicate_scene(s, script_id, scene_id))
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.post("/scripts/{script_id}/scenes/{scene_id}/shots")
def add_shot(script_id: str, scene_id: str) -> dict:
    with _db() as s:
        try:
            return _ok(shot=script_service.add_shot(s, script_id, scene_id))
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.delete("/scripts/{script_id}/shots/{shot_id}")
def delete_shot(script_id: str, shot_id: str, confirm: bool = False) -> dict:
    with _db() as s:
        try:
            return script_service.delete_shot(s, script_id, shot_id, confirm)
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.post("/scripts/{script_id}/shots/{shot_id}/duplicate")
def duplicate_shot(script_id: str, shot_id: str) -> dict:
    with _db() as s:
        try:
            return _ok(shot=script_service.duplicate_shot(s, script_id, shot_id))
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.post("/scripts/{script_id}/scenes/reorder")
def reorder_scenes(script_id: str, body: OrderRequest) -> dict:
    with _db() as s:
        try:
            return script_service.reorder_scenes(s, script_id, body.ordered_ids)
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.post("/scripts/{script_id}/shots/reorder")
def reorder_shots(script_id: str, scene_id: str, body: OrderRequest) -> dict:
    with _db() as s:
        try:
            return script_service.reorder_shots(s, script_id, scene_id, body.ordered_ids)
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.post("/scripts/{script_id}/shots/{shot_id}/split")
def split_shot(script_id: str, shot_id: str) -> dict:
    with _db() as s:
        try:
            return script_service.split_shot(s, script_id, shot_id)
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.post("/scripts/{script_id}/shots/{shot_id}/merge")
def merge_shots(script_id: str, shot_id: str, body: MergeRequest) -> dict:
    with _db() as s:
        try:
            return script_service.merge_shots(s, script_id, shot_id, body.with_shot_id)
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.post("/scripts/{script_id}/scenes/{scene_id}/regenerate")
def regenerate_scene(script_id: str, scene_id: str) -> dict:
    with _db() as s:
        try:
            return _ok(scene=script_service.regenerate_scene(s, script_id, scene_id))
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.post("/scripts/{script_id}/shots/{shot_id}/regenerate")
def regenerate_shot(script_id: str, shot_id: str) -> dict:
    with _db() as s:
        try:
            return _ok(shot=script_service.regenerate_shot(s, script_id, shot_id))
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.post("/scripts/{script_id}/reject")
def reject_script(script_id: str) -> dict:
    with _db() as s:
        try:
            return _ok(approval=script_service.reject(s, script_id).approval)
        except ServiceError as exc:
            raise _fail(exc) from exc


# ----------------------------------------------------------------------
# Characters and environments
# ----------------------------------------------------------------------
@router.get("/projects/{project_id}/characters")
def characters(project_id: str) -> dict:
    with _db() as s:
        return {"items": character_service.list_characters(s, project_id)}


@router.post("/projects/{project_id}/characters")
def create_character(project_id: str, name: str, name_bn: str = "") -> dict:
    with _db() as s:
        try:
            project = s.get(Project, project_id)
            if project is None:
                raise NotFoundError("project not found")
            char = character_service.create_character(s, project, name, name_bn)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(id=char.id, char_key=char.char_key)


@router.patch("/characters/{char_id}")
def edit_character(char_id: str, body: CharacterEdit) -> dict:
    with _db() as s:
        try:
            char = character_service.update_character(s, char_id, body.model_dump(exclude_none=True))
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(id=char.id, locked=char.locked, approval=char.approval)


@router.delete("/characters/{char_id}")
def delete_character(char_id: str, confirm: bool = False) -> dict:
    with _db() as s:
        try:
            return character_service.delete_character(s, char_id, confirm)
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.post("/characters/{char_id}/voice")
def assign_character_voice(char_id: str, body: VoiceRequest) -> dict:
    with _db() as s:
        try:
            char = character_service.assign_voice(s, char_id, body.voice, body.role)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(voice_profile=char.voice_profile)


@router.get("/characters/{char_id}/reference-prompts")
def character_prompts(char_id: str) -> dict:
    with _db() as s:
        try:
            return {"prompts": character_service.reference_prompts(s, char_id)}
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.post("/characters/{char_id}/references")
async def attach_character_reference(
    char_id: str, asset_type: str = Form(...), file: UploadFile = File(...)
) -> dict:
    import tempfile
    if not file.filename:
        raise HTTPException(400, "no filename")
    suffix = Path(file.filename).suffix.lower()
    if suffix not in {".png", ".jpg", ".jpeg", ".webp"}:
        raise HTTPException(400, "reference image must be PNG, JPEG or WEBP")
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(await file.read())
        tmp_path = Path(tmp.name)
    try:
        with _db() as s:
            try:
                asset = character_service.attach_reference(s, char_id, asset_type, tmp_path)
            except ServiceError as exc:
                raise _fail(exc) from exc
            return _ok(id=asset.id, type=asset.asset_type, path=asset.file_path)
    finally:
        tmp_path.unlink(missing_ok=True)


@router.patch("/references/{asset_id}/approval")
def reference_approval(asset_id: str, approval: str) -> dict:
    with _db() as s:
        try:
            asset = character_service.set_reference_approval(s, asset_id, approval)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(id=asset.id, approval=asset.approval)


@router.delete("/references/{asset_id}")
def delete_reference(asset_id: str, confirm: bool = False) -> dict:
    with _db() as s:
        try:
            return character_service.delete_reference(s, asset_id, confirm)
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.get("/projects/{project_id}/character-consistency")
def consistency(project_id: str) -> dict:
    with _db() as s:
        return character_service.consistency_report(s, project_id)


@router.get("/projects/{project_id}/environments")
def environments(project_id: str) -> dict:
    with _db() as s:
        return {"items": environment_service.list_environments(s, project_id)}


@router.post("/projects/{project_id}/environments")
def create_environment(project_id: str, name: str, name_bn: str = "") -> dict:
    with _db() as s:
        try:
            project = s.get(Project, project_id)
            if project is None:
                raise NotFoundError("project not found")
            env = environment_service.create_environment(s, project, name, name_bn)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(id=env.id, env_key=env.env_key)


@router.patch("/environments/{env_id}")
def edit_environment(env_id: str, body: EnvironmentEdit) -> dict:
    with _db() as s:
        try:
            env = environment_service.update_environment(s, env_id, body.model_dump(exclude_none=True))
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(id=env.id, env_key=env.env_key)


@router.delete("/environments/{env_id}")
def delete_environment(env_id: str, confirm: bool = False) -> dict:
    with _db() as s:
        try:
            return environment_service.delete_environment(s, env_id, confirm)
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.get("/environments/{env_id}/reference-prompt")
def environment_prompt(env_id: str) -> dict:
    with _db() as s:
        try:
            return {"prompt": environment_service.reference_prompt(s, env_id)}
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.post("/environments/{env_id}/references")
async def attach_environment_reference(env_id: str, file: UploadFile = File(...)) -> dict:
    import tempfile
    if not file.filename or Path(file.filename).suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
        raise HTTPException(400, "reference image must be PNG, JPEG or WEBP")
    with tempfile.NamedTemporaryFile(suffix=Path(file.filename).suffix.lower(), delete=False) as tmp:
        tmp.write(await file.read())
        tmp_path = Path(tmp.name)
    try:
        with _db() as s:
            try:
                env = environment_service.attach_reference(s, env_id, tmp_path)
            except ServiceError as exc:
                raise _fail(exc) from exc
            return _ok(reference_paths=env.reference_paths)
    finally:
        tmp_path.unlink(missing_ok=True)


@router.delete("/environments/{env_id}/references")
def remove_environment_reference(env_id: str, path: str) -> dict:
    with _db() as s:
        try:
            env = environment_service.remove_reference(s, env_id, path)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(reference_paths=env.reference_paths)


# ----------------------------------------------------------------------
# Audio / SFX library and takes
# ----------------------------------------------------------------------
@router.get("/audio-library")
def audio_library(kind: str, search: str = "") -> dict:
    try:
        return {"items": asset_service.list_library(kind, search)}
    except ServiceError as exc:
        raise _fail(exc) from exc


@router.post("/audio-library")
async def upload_audio(kind: str, name: str, file: UploadFile = File(...)) -> dict:
    try:
        return asset_service.upload_library(kind, name or file.filename or "audio.wav", await file.read())
    except ServiceError as exc:
        raise _fail(exc) from exc


@router.patch("/audio-library/{kind}/{name}")
def rename_audio(kind: str, name: str, new_name: str) -> dict:
    try:
        return asset_service.rename_library(kind, name, new_name)
    except ServiceError as exc:
        raise _fail(exc) from exc


@router.delete("/audio-library/{kind}/{name}")
def delete_audio(kind: str, name: str, confirm: bool = False) -> dict:
    try:
        return asset_service.delete_library(kind, name, confirm)
    except ServiceError as exc:
        raise _fail(exc) from exc


@router.post("/audio-library/license")
def set_audio_license(body: LicenseRequest) -> dict:
    try:
        return asset_service.set_license(body.kind, body.name, body.license, body.verified)
    except ServiceError as exc:
        raise _fail(exc) from exc


@router.get("/projects/{project_id}/audio-assignments")
def audio_assignments(project_id: str) -> dict:
    with _db() as s:
        return {"items": asset_service.list_assignments(s, project_id)}


@router.post("/projects/{project_id}/audio-assignments")
def assign_audio(project_id: str, body: AudioAssign) -> dict:
    with _db() as s:
        try:
            asset = asset_service.assign(
                s, project_id, body.kind, body.path, body.scene_id, body.shot_id,
                body.volume, body.start, body.end, body.fade_in, body.fade_out, body.loop,
            )
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(id=asset.id)


@router.delete("/projects/{project_id}/audio-assignments/{asset_id}")
def unassign_audio(project_id: str, asset_id: str) -> dict:
    with _db() as s:
        try:
            return asset_service.unassign(s, project_id, asset_id)
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.get("/projects/{project_id}/takes")
def takes(project_id: str) -> dict:
    with _db() as s:
        return {"items": asset_service.list_takes(s, project_id)}


@router.post("/projects/{project_id}/takes/{asset_id}/select")
def select_take(project_id: str, asset_id: str) -> dict:
    with _db() as s:
        try:
            asset = asset_service.select_take(s, project_id, asset_id)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(id=asset.id, selected=True, approval=asset.approval)


@router.post("/projects/{project_id}/takes/{asset_id}/approve")
def approve_take(project_id: str, asset_id: str) -> dict:
    with _db() as s:
        try:
            asset = asset_service.approve_take(s, project_id, asset_id)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(id=asset.id, approval=asset.approval)


@router.post("/projects/{project_id}/takes/{asset_id}/reject")
def reject_take(project_id: str, asset_id: str) -> dict:
    with _db() as s:
        try:
            asset = asset_service.reject_take(s, project_id, asset_id)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(id=asset.id, approval=asset.approval)


@router.delete("/projects/{project_id}/takes/{asset_id}")
def delete_take(project_id: str, asset_id: str, confirm: bool = False) -> dict:
    with _db() as s:
        try:
            return asset_service.delete_take(s, project_id, asset_id, confirm)
        except ServiceError as exc:
            raise _fail(exc) from exc


# ----------------------------------------------------------------------
# Subtitles
# ----------------------------------------------------------------------
@router.get("/projects/{project_id}/subtitles")
def get_subtitles(project_id: str) -> dict:
    with _db() as s:
        try:
            return {"segments": subtitle_service.segments(s, project_id),
                    "style": subtitle_service.get_style(s, project_id)}
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.patch("/projects/{project_id}/subtitles/style")
def set_subtitle_style(project_id: str, body: SubtitleStyle) -> dict:
    with _db() as s:
        try:
            style = subtitle_service.set_style(s, project_id, body.model_dump(exclude_none=True))
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(style=style)


@router.post("/projects/{project_id}/subtitles/adjust")
def adjust_subtitles(project_id: str, body: TimingAdjust) -> dict:
    with _db() as s:
        try:
            row = subtitle_service.adjust_timing(s, project_id, body.offset, body.scale)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(id=row.id, segments=len(row.segments_json or []))


@router.patch("/projects/{project_id}/subtitles/segments/{index}")
def edit_subtitle(project_id: str, index: int, body: SegmentEdit) -> dict:
    with _db() as s:
        try:
            row = subtitle_service.edit_segment(
                s, project_id, index, body.start, body.end, body.text
            )
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(id=row.id, segments=len(row.segments_json or []))


@router.post("/projects/{project_id}/subtitles/regenerate")
def regenerate_subtitles(project_id: str) -> dict:
    with _db() as s:
        try:
            row = subtitle_service.regenerate(s, project_id)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(id=row.id, segments=len(row.segments_json or []))


@router.get("/projects/{project_id}/subtitles/export")
def subtitle_export(project_id: str) -> dict:
    with _db() as s:
        try:
            return subtitle_service.export_paths(s, project_id)
        except ServiceError as exc:
            raise _fail(exc) from exc


# ----------------------------------------------------------------------
# Voice preferences and optional Veo adapter
# ----------------------------------------------------------------------
class VoiceSettings(BaseModel):
    narrator_voice: str | None = None
    narrator_rate: str | None = None


class VeoStart(BaseModel):
    shot_key: str
    prompt: str
    model: str = "veo-3.1-generate-preview"
    duration_seconds: int = 8
    aspect_ratio: str = "16:9"
    resolution: str = "1080p"
    negative_prompt: str = ""


@router.post("/projects/{project_id}/voice-settings")
def set_voice_settings(project_id: str, body: VoiceSettings) -> dict:
    with _db() as s:
        try:
            project = s.get(Project, project_id)
            if project is None:
                raise NotFoundError("project not found")
            prefs = dict(project.settings_json or {})
            changes = body.model_dump(exclude_none=True)
            for key, value in changes.items():
                if not str(value).strip():
                    raise ValidationError(f"{key} cannot be empty")
                prefs[key] = value
            project.settings_json = prefs
            s.add(project)
            s.flush()
            return _ok(**changes)
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.get("/video-provider/status")
def video_provider_status() -> dict:
    from ..services import veo_service
    return veo_service.status()


@router.post("/projects/{project_id}/veo/start")
def start_veo(project_id: str, body: VeoStart) -> dict:
    from ..providers.veo.base import VideoRequest
    from ..services import veo_service
    with _db() as s:
        try:
            req = VideoRequest(
                prompt=body.prompt, model=body.model,
                duration_seconds=body.duration_seconds,
                aspect_ratio=body.aspect_ratio, resolution=body.resolution,
                negative_prompt=body.negative_prompt,
            )
            row = veo_service.start(s, project_id, body.shot_key, req)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(job_id=row.id, status=row.status, operation_id=row.operation_id)


@router.post("/veo/jobs/{job_id}/poll")
def poll_veo(job_id: str) -> dict:
    from ..services import veo_service
    with _db() as s:
        try:
            row = veo_service.poll(s, job_id)
        except ServiceError as exc:
            raise _fail(exc) from exc
        return _ok(status=row.status, progress=row.progress, response=row.response_json)


# ----------------------------------------------------------------------
# Export / system
# ----------------------------------------------------------------------
@router.post("/projects/{project_id}/export-package")
def export_package(project_id: str) -> dict:
    with _db() as s:
        try:
            project = s.get(Project, project_id)
            if project is None:
                raise NotFoundError("project not found")
            return export_service.build(s, project)
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.get("/projects/{project_id}/production-report")
def production_report(project_id: str) -> dict:
    with _db() as s:
        try:
            project = s.get(Project, project_id)
            if project is None:
                raise NotFoundError("project not found")
            return export_service.production_report(s, project)
        except ServiceError as exc:
            raise _fail(exc) from exc


@router.get("/system/health")
def system_health() -> dict:
    with _db() as s:
        return system_service.health(s)
