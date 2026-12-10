"""Validated production data structures.

Everything the pipeline passes between stages is a Pydantic model, serialised to
JSON and persisted. Free-form AI prose is never the source of truth for
production.
"""
from __future__ import annotations

import re
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

ShotSize = Literal[
    "establishing", "wide", "medium", "medium_close", "close_up",
    "extreme_close_up", "over_shoulder", "pov", "two_shot", "insert",
]
CameraMove = Literal[
    "static", "slow_dolly_in", "dolly_out", "pan_left", "pan_right",
    "tilt_up", "tilt_down", "tracking", "handheld", "crane_up", "orbit",
]
Transition = Literal["cut", "fade_in", "fade_out", "cross_dissolve", "dip_to_black", "wipe"]
TimeOfDay = Literal["morning", "noon", "afternoon", "evening", "sunset", "night", "dawn"]

_ID_RE = re.compile(r"^[A-Z0-9_]+$")


class Camera(BaseModel):
    shot: ShotSize = "wide"
    movement: CameraMove = "static"
    angle: str = "eye_level"
    lens: str = "35mm"

    def describe(self) -> str:
        shot_words = {
            "establishing": "establishing wide shot", "wide": "wide shot",
            "medium": "medium shot", "medium_close": "medium close-up",
            "close_up": "close-up", "extreme_close_up": "extreme close-up",
            "over_shoulder": "over-the-shoulder shot", "pov": "point-of-view shot",
            "two_shot": "two-shot", "insert": "insert shot",
        }
        move_words = {
            "static": "locked-off camera", "slow_dolly_in": "slow cinematic dolly in",
            "dolly_out": "slow dolly out", "pan_left": "smooth pan left",
            "pan_right": "smooth pan right", "tilt_up": "slow tilt up",
            "tilt_down": "slow tilt down", "tracking": "steady tracking move",
            "handheld": "subtle handheld movement", "crane_up": "gentle crane up",
            "orbit": "slow orbit around the subject",
        }
        return f"{shot_words.get(self.shot, self.shot)}, {move_words.get(self.movement, self.movement)}, {self.angle} angle, {self.lens} lens"


class DialogueLine(BaseModel):
    speaker: str
    text_bn: str
    emotion: str = "neutral"
    start_offset: float = 0.0  # seconds from shot start, filled by timing pass

    @field_validator("text_bn")
    @classmethod
    def _non_empty(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("dialogue text cannot be empty")
        return v


class ShotDoc(BaseModel):
    shot_id: str
    scene_id: str = ""
    order: int = 0
    duration_seconds: float = Field(default=5.0, ge=1.0, le=30.0)
    action: str
    visual_description: str = ""
    characters: list[str] = Field(default_factory=list)
    environment: str = ""
    camera: Camera = Field(default_factory=Camera)
    lighting: str = "soft natural daylight"
    animation: str = "natural character motion with subtle environmental movement"
    narration_bn: str = ""
    dialogue: list[DialogueLine] = Field(default_factory=list)
    sound_effects: list[str] = Field(default_factory=list)
    transition: Transition = "cut"

    @field_validator("shot_id")
    @classmethod
    def _valid_shot_id(cls, v: str) -> str:
        if not re.match(r"^SCENE_\d{3}_SHOT_\d{3}$", v):
            raise ValueError(f"invalid shot id: {v}")
        return v

    @property
    def scene_key(self) -> str:
        return "_".join(self.shot_id.split("_")[:2])

    def speech_seconds(self) -> float:
        """Rough estimate: Bengali narration runs ~13 characters per second."""
        chars = len(self.narration_bn) + sum(len(d.text_bn) for d in self.dialogue)
        return chars / 13.0


class SceneDoc(BaseModel):
    scene_id: str
    order: int = 0
    title: str
    duration_seconds: float = Field(default=12.0, ge=2.0, le=120.0)
    location: str = ""
    time_of_day: TimeOfDay = "morning"
    characters: list[str] = Field(default_factory=list)
    visual_description: str = ""
    background_atmosphere: str = ""
    expressions: str = ""
    body_language: str = ""
    camera: Camera = Field(default_factory=Camera)
    narration_bn: str = ""
    dialogue: list[DialogueLine] = Field(default_factory=list)
    sound_effects: list[str] = Field(default_factory=list)
    transition: Transition = "cut"
    shots: list[ShotDoc] = Field(default_factory=list)

    @field_validator("scene_id")
    @classmethod
    def _valid_scene_id(cls, v: str) -> str:
        if not re.match(r"^SCENE_\d{3}$", v):
            raise ValueError(f"invalid scene id: {v}")
        return v

    @model_validator(mode="after")
    def _wire_shots(self) -> "SceneDoc":
        for i, shot in enumerate(self.shots, start=1):
            shot.scene_id = self.scene_id
            if not shot.shot_id.startswith(self.scene_id):
                raise ValueError(f"shot {shot.shot_id} does not belong to {self.scene_id}")
            if shot.order == 0:
                shot.order = i
            if not shot.environment:
                shot.environment = self.location
        return self

    def recompute_duration(self) -> float:
        total = sum(s.duration_seconds for s in self.shots)
        if total > 0:
            self.duration_seconds = round(total, 2)
        return self.duration_seconds


class CharacterDoc(BaseModel):
    char_key: str
    name: str
    name_bn: str = ""
    age_appearance: str = "mid twenties"
    height: str = "average height"
    body_type: str = "slim, athletic build"
    face: str = "round friendly face, expressive dark eyes"
    hair: str = "short black hair"
    skin_tone: str = "warm medium brown"
    palette: str = "earthy village tones"
    outfit: str = "simple cotton kurta and dhoti"
    accessories: str = "cloth shoulder bag"
    personality: str = ""
    voice_profile: dict = Field(default_factory=dict)
    negative: str = ""
    role: str = "protagonist"

    @field_validator("char_key")
    @classmethod
    def _valid_key(cls, v: str) -> str:
        if not _ID_RE.match(v):
            raise ValueError(f"invalid character key: {v}")
        return v


class EnvironmentDoc(BaseModel):
    env_key: str
    name: str
    name_bn: str = ""
    description: str = ""
    architecture: str = ""
    lighting_presets: list[str] = Field(default_factory=list)
    props: list[str] = Field(default_factory=list)
    palette: str = "warm mud brown, terracotta, deep green"
    continuity_notes: str = ""

    @field_validator("env_key")
    @classmethod
    def _valid_key(cls, v: str) -> str:
        if not _ID_RE.match(v):
            raise ValueError(f"invalid environment key: {v}")
        return v


class StoryDoc(BaseModel):
    title: str
    synopsis: str
    body_bn: str
    opening_hook: str = ""
    main_conflict: str = ""
    climax: str = ""
    ending: str = ""
    moral: str = ""
    youtube_description: str = ""
    genre: str = "folk_comedy"
    characters: list[CharacterDoc] = Field(default_factory=list)
    scene_outline: list[dict] = Field(default_factory=list)
    provider: str = "offline"
    model: str = ""


class ScriptDoc(BaseModel):
    title: str
    logline: str = ""
    genre: str = "folk_comedy"
    language: str = "bn"
    total_duration: float = 0.0
    scenes: list[SceneDoc] = Field(default_factory=list)
    characters: list[CharacterDoc] = Field(default_factory=list)
    environments: list[EnvironmentDoc] = Field(default_factory=list)
    voice_map: dict[str, str] = Field(default_factory=dict)
    provider: str = "offline"
    model: str = ""

    @model_validator(mode="after")
    def _check_ids(self) -> "ScriptDoc":
        scene_ids = [s.scene_id for s in self.scenes]
        if len(set(scene_ids)) != len(scene_ids):
            raise ValueError("duplicate scene ids in script")
        for i, scene in enumerate(self.scenes, start=1):
            if scene.order == 0:
                scene.order = i
        known = {c.char_key for c in self.characters}
        for scene in self.scenes:
            for shot in scene.shots:
                unknown = [c for c in shot.characters if c not in known]
                if unknown:
                    raise ValueError(f"{shot.shot_id} references unknown characters: {unknown}")
        self.total_duration = round(sum(s.recompute_duration() for s in self.scenes), 2)
        return self

    def all_shots(self) -> list[ShotDoc]:
        return [shot for scene in self.scenes for shot in scene.shots]

    def character(self, key: str) -> Optional[CharacterDoc]:
        return next((c for c in self.characters if c.char_key == key), None)

    def environment(self, key: str) -> Optional[EnvironmentDoc]:
        return next((e for e in self.environments if e.env_key == key), None)


class StoryRequest(BaseModel):
    idea: str = ""
    existing_story: str = ""
    mode: Literal["idea", "existing", "ai_assisted"] = "idea"
    genre: str = "folk_comedy"
    target_minutes: int = 4
    humor_level: Literal["low", "medium", "high"] = "medium"
    emotional_intensity: Literal["low", "medium", "high"] = "medium"
    num_characters: int = Field(default=3, ge=2, le=8)
    complexity: Literal["simple", "standard", "intricate"] = "standard"
    ending_type: Literal["happy", "bittersweet", "twist", "moral"] = "twist"
    moral: str = ""
    narrative_style: str = "third_person_storyteller"
    cultural_setting: str = "rural_bengal"
    language: Literal["bn", "en", "bilingual"] = "bn"
    age_suitability: str = "family"
    title_hint: str = ""
    visual_style: str = ""
