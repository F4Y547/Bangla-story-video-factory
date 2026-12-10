"""SQLModel persistence layer.

Every entity listed in PRD section 8 is represented here. Structured production
data (scenes, shots, prompts) is stored as validated JSON documents so the
database is the source of truth rather than AI prose.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional

from sqlalchemy import Column, JSON, Text
from sqlmodel import Field, SQLModel


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class JobStatus(str, Enum):
    PENDING = "PENDING"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    WAITING_FOR_APPROVAL = "WAITING_FOR_APPROVAL"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    NEEDS_REGENERATION = "NEEDS_REGENERATION"


class ApprovalState(str, Enum):
    DRAFT = "DRAFT"
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


# --------------------------------------------------------------------------
# Project and creative documents
# --------------------------------------------------------------------------
class Project(SQLModel, table=True):
    __tablename__ = "projects"

    id: str = Field(default_factory=new_id, primary_key=True)
    title: str
    slug: str = Field(index=True)
    idea: str = ""
    description: str = ""
    genre: str = "folk_comedy"
    language: str = "bn"
    audience: str = "family"
    target_minutes: int = 4
    status: str = JobStatus.PENDING.value
    current_stage: str = "story"
    export_profile: str = "youtube_1080p"
    budget_usd: float = 0.0
    settings_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class Story(SQLModel, table=True):
    __tablename__ = "stories"

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True, foreign_key="projects.id")
    version: int = 1
    title: str = ""
    synopsis: str = ""
    body_bn: str = Field(default="", sa_column=Column(Text))
    opening_hook: str = Field(default="", sa_column=Column(Text))
    main_conflict: str = ""
    climax: str = Field(default="", sa_column=Column(Text))
    ending: str = Field(default="", sa_column=Column(Text))
    moral: str = ""
    youtube_description: str = Field(default="", sa_column=Column(Text))
    scene_outline: list[dict] = Field(default_factory=list, sa_column=Column(JSON))
    characters_json: list[dict] = Field(default_factory=list, sa_column=Column(JSON))
    genre: str = "folk_comedy"
    provider: str = "offline"
    model: str = ""
    approval: str = ApprovalState.DRAFT.value
    approved_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=utcnow)


class Script(SQLModel, table=True):
    __tablename__ = "scripts"

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True, foreign_key="projects.id")
    story_id: str = Field(index=True, foreign_key="stories.id")
    version: int = 1
    content_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    provider: str = "offline"
    model: str = ""
    approval: str = ApprovalState.DRAFT.value
    approved_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=utcnow)


class Scene(SQLModel, table=True):
    __tablename__ = "scenes"

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True, foreign_key="projects.id")
    script_id: str = Field(index=True, foreign_key="scripts.id")
    scene_key: str = Field(index=True)  # SCENE_001
    order_index: int = 0
    title: str = ""
    duration_seconds: float = 0.0
    location: str = ""
    time_of_day: str = ""
    data_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))


class Shot(SQLModel, table=True):
    __tablename__ = "shots"

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True, foreign_key="projects.id")
    scene_id: str = Field(index=True, foreign_key="scenes.id")
    shot_key: str = Field(index=True)  # SCENE_001_SHOT_001
    order_index: int = 0
    duration_seconds: float = 0.0
    camera_shot: str = "wide"
    camera_movement: str = "static"
    action: str = ""
    data_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))


class Character(SQLModel, table=True):
    __tablename__ = "characters"

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True, foreign_key="projects.id")
    char_key: str = Field(index=True)  # CHAR_GOPAL
    name: str = ""
    name_bn: str = ""
    age_appearance: str = ""
    height: str = ""
    body_type: str = ""
    face: str = ""
    hair: str = ""
    skin_tone: str = ""
    palette: str = ""
    outfit: str = ""
    accessories: str = ""
    personality: str = ""
    voice_profile: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    negative: str = ""
    version: int = 1
    approval: str = ApprovalState.DRAFT.value
    locked: bool = False


class CharacterAsset(SQLModel, table=True):
    __tablename__ = "character_assets"

    id: str = Field(default_factory=new_id, primary_key=True)
    character_id: str = Field(index=True, foreign_key="characters.id")
    project_id: str = Field(index=True)
    asset_type: str = "front"  # front|side|full_body|back|expression|outfit|pose
    file_path: str = ""
    version: int = 1
    approval: str = ApprovalState.DRAFT.value
    source: str = "flow"  # flow | upload | generated
    created_at: datetime = Field(default_factory=utcnow)


class Environment(SQLModel, table=True):
    __tablename__ = "environments"

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True, foreign_key="projects.id")
    env_key: str = Field(index=True)
    name: str = ""
    name_bn: str = ""
    description: str = ""
    architecture: str = ""
    lighting_presets: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    props: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    palette: str = ""
    continuity_notes: str = ""
    reference_paths: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    version: int = 1
    approval: str = ApprovalState.DRAFT.value


class StoryboardPanel(SQLModel, table=True):
    __tablename__ = "storyboard_panels"

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True, foreign_key="projects.id")
    shot_id: str = Field(index=True, foreign_key="shots.id")
    shot_key: str = ""
    panel_order: int = 0
    composition: str = ""
    characters_present: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    camera_angle: str = ""
    camera_movement: str = ""
    action: str = ""
    duration_seconds: float = 0.0
    lighting: str = ""
    image_prompt: str = Field(default="", sa_column=Column(Text))
    image_path: str = ""
    approval: str = ApprovalState.DRAFT.value
    version: int = 1


class Prompt(SQLModel, table=True):
    __tablename__ = "prompts"

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True, foreign_key="projects.id")
    shot_id: str = Field(index=True, foreign_key="shots.id")
    shot_key: str = ""
    model_target: str = "flow"  # flow | veo
    version: int = 1
    positive: str = Field(default="", sa_column=Column(Text))
    negative: str = Field(default="", sa_column=Column(Text))
    start_frame: str = Field(default="", sa_column=Column(Text))
    end_frame: str = Field(default="", sa_column=Column(Text))
    reference_ids: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    validation_notes: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    approval: str = ApprovalState.DRAFT.value
    created_at: datetime = Field(default_factory=utcnow)


# --------------------------------------------------------------------------
# Generation, assets, editing
# --------------------------------------------------------------------------
class GenerationJob(SQLModel, table=True):
    __tablename__ = "generation_jobs"

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True)
    shot_id: str = Field(default="", index=True)
    shot_key: str = ""
    kind: str = "video"  # video | image | voice | render | stage
    stage: str = ""
    provider: str = "flow_assisted"
    model: str = ""
    operation_id: str = ""
    idempotency_key: str = Field(default="", index=True)
    request_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    response_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    status: str = JobStatus.PENDING.value
    progress: float = 0.0
    message: str = ""
    attempts: int = 0
    error: str = ""
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class VideoAsset(SQLModel, table=True):
    __tablename__ = "video_assets"

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True)
    scene_id: str = ""
    shot_id: str = Field(default="", index=True)
    shot_key: str = ""
    take: int = 1
    file_path: str = ""
    source: str = "flow_import"  # flow_import | veo_api | fixture
    provider: str = "google_flow"
    model: str = ""
    prompt_version: int = 0
    reference_ids: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    duration: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    has_audio: bool = False
    status: str = "IMPORTED"
    approval: str = ApprovalState.DRAFT.value
    selected: bool = False
    metadata_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utcnow)


class AudioAsset(SQLModel, table=True):
    __tablename__ = "audio_assets"

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True)
    scene_id: str = ""
    shot_id: str = ""
    kind: str = "narration"  # narration | dialogue | music | sfx | mix
    speaker: str = ""
    line_index: int = 0
    text_bn: str = Field(default="", sa_column=Column(Text))
    file_path: str = ""
    provider: str = "edge"
    voice: str = ""
    duration: float = 0.0
    start_time: float = 0.0
    metadata_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utcnow)


class Subtitle(SQLModel, table=True):
    __tablename__ = "subtitles"

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True)
    language: str = "bn"
    segments_json: list[dict] = Field(default_factory=list, sa_column=Column(JSON))
    srt_path: str = ""
    ass_path: str = ""
    created_at: datetime = Field(default_factory=utcnow)


class Timeline(SQLModel, table=True):
    __tablename__ = "timelines"

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True)
    version: int = 1
    duration: float = 0.0
    tracks_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    clips_json: list[dict] = Field(default_factory=list, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utcnow)


class RenderJob(SQLModel, table=True):
    __tablename__ = "render_jobs"

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True)
    timeline_id: str = ""
    export_profile: str = "youtube_1080p"
    status: str = JobStatus.PENDING.value
    progress: float = 0.0
    output_path: str = ""
    log_path: str = ""
    error: str = ""
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class QualityReport(SQLModel, table=True):
    __tablename__ = "quality_reports"

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True)
    render_job_id: str = ""
    passed: list[dict] = Field(default_factory=list, sa_column=Column(JSON))
    failed: list[dict] = Field(default_factory=list, sa_column=Column(JSON))
    warnings: list[dict] = Field(default_factory=list, sa_column=Column(JSON))
    needs_review: bool = False
    production_ready: bool = False
    created_at: datetime = Field(default_factory=utcnow)


class ProviderSettings(SQLModel, table=True):
    __tablename__ = "provider_settings"

    id: str = Field(default_factory=new_id, primary_key=True)
    provider: str = Field(index=True, unique=True)
    enabled: bool = True
    config_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    # NOTE: never store secrets here. Only non-secret settings + env var names.
    secret_env_vars: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    updated_at: datetime = Field(default_factory=utcnow)


class VoiceProfile(SQLModel, table=True):
    """Reusable voice identity. project_id == '' means available to all projects."""
    __tablename__ = "voice_profiles"

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(default="", index=True)
    name: str = ""
    character_name: str = ""
    description: str = ""
    voice_identity: str = ""
    gender_presentation: str = ""
    age_style: str = ""
    language: str = "bn"
    notes: str = ""
    provider: str = "indicf5"
    reference_path: str = ""          # relative to PROJECTS_DIR
    reference_transcript: str = ""
    reference_duration: float = 0.0
    speed: float = 1.0
    pitch_semitones: float = 0.0
    volume: float = 1.0
    preset: str = "normal_narrator"
    effects_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    is_active: bool = True
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class DialogueAudioLine(SQLModel, table=True):
    """One extracted dialogue/narration line with original and prepared text."""
    __tablename__ = "dialogue_audio_lines"

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True)
    scene_id: str = Field(index=True)
    shot_id: str = ""
    line_key: str = Field(index=True)   # e.g. SCENE_001_SHOT_001_N_1
    character: str = ""
    text_original: str = Field(default="", sa_column=Column(Text))
    text_prepared: str = Field(default="", sa_column=Column(Text))
    delivery: str = ""
    pause_after: float = 0.0
    profile_id: str = ""
    status: str = "PENDING"
    error: str = ""
    started_at: float = 0.0
    duration: float = 0.0
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class VoiceTake(SQLModel, table=True):
    """Generated take for one dialogue line (multiple takes, approval tracked)."""
    __tablename__ = "voice_takes"

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True)
    line_id: str = Field(index=True, foreign_key="dialogue_audio_lines.id")
    take: int = 1
    file_path: str = ""
    duration: float = 0.0
    sample_rate: int = 24000
    profile_id: str = ""
    provider: str = "indicf5"
    model: str = ""
    params_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    approval: str = ApprovalState.DRAFT.value
    selected: bool = False
    created_at: datetime = Field(default_factory=utcnow)


class VoiceGenerationJob(SQLModel, table=True):
    """Persisted record alongside the general GenerationJob queue row."""
    __tablename__ = "voice_generation_jobs"

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True)
    job_id: str = Field(default="", index=True)       # GenerationJob.id
    kind: str = "single"                   # single | batch | scene | preview
    line_ids: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    status: str = JobStatus.QUEUED.value
    progress: float = 0.0
    error: str = ""
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class PipelineCheckpoint(SQLModel, table=True):
    __tablename__ = "pipeline_checkpoints"

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True)
    stage: str = ""
    status: str = JobStatus.PENDING.value
    payload_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    error: str = ""
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
