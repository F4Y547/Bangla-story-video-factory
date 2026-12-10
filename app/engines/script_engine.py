"""Script engine: approved story -> scenes -> shots.

A scene is never a single monolithic block. Each scene is decomposed into shots
that carry their own camera, action, narration slice and dialogue, because the
video generator works shot by shot and the editor needs shot-level timing.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Optional

from sqlmodel import Session, select

from ..models import ApprovalState, Project, Scene, Script, Shot, Story, utcnow
from ..providers.llm.base import LLMError, get_llm
from ..schemas import (
    Camera,
    CharacterDoc,
    DialogueLine,
    EnvironmentDoc,
    SceneDoc,
    ScriptDoc,
    ShotDoc,
)
from . import character_engine

log = logging.getLogger(__name__)

LIGHTING_BY_TIME = {
    "dawn": "pale blue dawn haze with the first warm gold on the horizon",
    "morning": "soft golden morning sunlight, long gentle shadows",
    "noon": "high bright noon sun, crisp short shadows",
    "afternoon": "warm angled afternoon light, dusty air",
    "evening": "warm amber evening light with early lantern glow",
    "sunset": "golden hour rim light, orange and rose sky",
    "night": "cool blue moonlight with small warm lantern pools",
}

ANIMATION_BY_MOVE = {
    "static": "subtle natural motion only: breathing, blinking, cloth movement, leaves swaying",
    "slow_dolly_in": "slow push in with gentle parallax, subject holds eye line",
    "dolly_out": "slow pull back revealing the environment",
    "pan_left": "smooth horizontal pan left with steady horizon",
    "pan_right": "smooth horizontal pan right with steady horizon",
    "tilt_up": "slow upward tilt revealing height and scale",
    "tilt_down": "slow downward tilt settling on the subject",
    "tracking": "steady tracking move following the subject's motion",
    "handheld": "subtle handheld energy, small natural drift",
    "crane_up": "gentle crane rise revealing the wider scene",
    "orbit": "slow orbit around the subject, background rotating",
}

_SHOT_PLAN = {
    1: [("establishing", "slow_dolly_in")],
    2: [("wide", "slow_dolly_in"), ("medium", "static")],
    3: [("establishing", "slow_dolly_in"), ("medium", "tracking"), ("close_up", "static")],
    4: [("establishing", "slow_dolly_in"), ("wide", "tracking"), ("medium_close", "static"), ("close_up", "slow_dolly_in")],
}

MIN_SHOT_SECONDS = 3.0
PADDING_SECONDS = 0.9
CHARS_PER_SECOND = 13.0


def split_sentences(text: str) -> list[str]:
    parts = [p.strip() for p in re.split(r"(?<=[।!?])\s+", text.strip()) if p.strip()]
    return parts or ([text.strip()] if text.strip() else [])


def _chunk(items: list[str], n: int) -> list[list[str]]:
    """Split sentences into n chunks balanced by character weight."""
    if n <= 1 or not items:
        return [items] if items else [[]]
    n = min(n, len(items))
    total = sum(len(i) for i in items)
    target = total / n
    chunks: list[list[str]] = [[] for _ in range(n)]
    idx, acc = 0, 0
    for item in items:
        if idx < n - 1 and acc >= target * (idx + 1):
            idx += 1
        chunks[idx].append(item)
        acc += len(item)
    return [c for c in chunks if c] or [[]]


def speech_seconds(text: str) -> float:
    return len(text.strip()) / CHARS_PER_SECOND


class ScriptEngine:
    def __init__(self, session: Session):
        self.session = session

    # ------------------------------------------------------------------
    def generate(self, project: Project, story: Story) -> Script:
        doc, provider, model = self._produce(project, story)
        script = Script(
            project_id=project.id,
            story_id=story.id,
            version=self._next_version(project.id),
            content_json=doc.model_dump(mode="json"),
            provider=provider,
            model=model,
            approval=ApprovalState.PENDING.value,
        )
        self.session.add(script)
        self.session.flush()
        self._persist_scenes(project.id, script, doc)

        project.current_stage = "script"
        project.updated_at = utcnow()
        self.session.add(project)
        self.session.flush()
        return script

    # ------------------------------------------------------------------
    def _produce(self, project: Project, story: Story) -> tuple[ScriptDoc, str, str]:
        outline = story.scene_outline or []
        has_narration = any(e.get("narration_bn") for e in outline)

        if not has_narration:
            llm = get_llm()
            if llm is not None:
                try:
                    payload = llm.generate_json(
                        "You are a Bengali animation scriptwriter. Expand the story into a "
                        "shot-level production script. Output strict JSON only.",
                        f"Story:\n{story.body_bn}\n\nProduce scenes with shots, Bangla narration "
                        f"and dialogue, and English action/visual descriptions.",
                        "{'title': str, 'logline': str, 'scenes': [{'scene_id': 'SCENE_001', "
                        "'title': str, 'location': 'ENV_...', 'time_of_day': 'morning', "
                        "'visual_description': str, 'shots': [{'shot_id': 'SCENE_001_SHOT_001', "
                        "'duration_seconds': 5, 'action': str, 'narration_bn': str, "
                        "'dialogue': [{'speaker': 'CHAR_HERO', 'text_bn': str}], "
                        "'camera': {'shot': 'wide', 'movement': 'static'}}]}]}",
                    )
                    payload.setdefault("title", story.title)
                    payload.setdefault("genre", story.genre)
                    payload.setdefault(
                        "characters",
                        [CharacterDoc.model_validate(c) for c in story.characters_json],
                    )
                    doc = ScriptDoc.model_validate(payload)
                    if doc.scenes:
                        return doc, llm.name, llm.model
                except (LLMError, ValueError, TypeError) as exc:
                    log.warning("LLM script generation failed (%s), using outline expansion", exc)

        doc = self._expand_outline(story)
        return doc, "outline_expander", "deterministic-v1"

    # ------------------------------------------------------------------
    def _expand_outline(self, story: Story) -> ScriptDoc:
        chars = [CharacterDoc.model_validate(c) for c in story.characters_json]
        envs = character_engine.default_environments()
        known_envs = {e.env_key for e in envs}

        scenes: list[SceneDoc] = []
        for i, entry in enumerate(story.scene_outline, start=1):
            scenes.append(self._scene_from_entry(i, entry, chars, known_envs))

        voice_map = {}
        for c in chars:
            voice = (c.voice_profile or {}).get("voice", "male")
            voice_map[c.char_key] = voice

        return ScriptDoc(
            title=story.title,
            logline=story.synopsis,
            genre=story.genre,
            total_duration=0.0,
            scenes=scenes,
            characters=chars,
            environments=envs,
            voice_map=voice_map,
            provider="outline_expander",
            model="deterministic-v1",
        )

    def _scene_from_entry(
        self, index: int, entry: dict[str, Any], chars: list[CharacterDoc], known_envs: set[str]
    ) -> SceneDoc:
        scene_id = f"SCENE_{index:03d}"
        env_key = entry.get("env") or "ENV_VILLAGE_ROAD"
        if env_key not in known_envs:
            env_key = "ENV_VILLAGE_ROAD"
        time_of_day = entry.get("time") or "morning"
        roles = entry.get("roles") or []
        char_keys = [f"CHAR_{r}" for r in roles]
        known = {c.char_key for c in chars}
        char_keys = [k for k in char_keys if k in known] or [chars[0].char_key]

        narration = (entry.get("narration_bn") or "").strip()
        dialogue: list[DialogueLine] = []
        for item in entry.get("dialogue", []):
            speaker = str(item.get("speaker") or "").upper()
            if speaker and not speaker.startswith("CHAR_"):
                speaker = f"CHAR_{speaker}"  # tolerate role-style speaker names
            if item.get("text_bn") and speaker in known:
                dialogue.append(
                    DialogueLine(
                        speaker=speaker,
                        text_bn=item["text_bn"],
                        emotion=item.get("emotion", "neutral"),
                    )
                )

        shot_count = int(entry.get("shot_count") or 3)
        plan = _SHOT_PLAN.get(shot_count, _SHOT_PLAN[3])
        planned_total = float(entry.get("seconds") or 0)
        per_shot_floor = planned_total / len(plan) if planned_total else 0.0
        sentences = split_sentences(narration)
        chunks = _chunk(sentences, len(plan))

        shots: list[ShotDoc] = []
        for s_i, (shot_size, movement) in enumerate(plan, start=1):
            chunk_text = " ".join(chunks[s_i - 1]) if s_i - 1 < len(chunks) else ""
            # Distribute dialogue: first line on shot 2 when there are 2+ shots.
            shot_dialogue = self._dialogue_slice(dialogue, s_i, len(plan))
            spoken = speech_seconds(chunk_text) + sum(speech_seconds(d.text_bn) for d in shot_dialogue)
            seconds = round(max(MIN_SHOT_SECONDS, per_shot_floor, spoken + PADDING_SECONDS), 2)
            if s_i == 1 and entry.get("camera"):
                cam = Camera(
                    shot=entry["camera"].get("shot", shot_size),
                    movement=entry["camera"].get("movement", movement),
                )
            else:
                cam = Camera(shot=shot_size, movement=movement)

            # Every speaker in this shot must be present in the shot's character
            # list, otherwise the prompt engine omits them while still printing
            # their dialogue. Keep scene order stable and add only missing roles.
            shot_chars = list(char_keys) if s_i < len(plan) else list(char_keys[:1])
            for line in shot_dialogue:
                if line.speaker not in shot_chars:
                    shot_chars.append(line.speaker)
            shots.append(
                ShotDoc(
                    shot_id=f"{scene_id}_SHOT_{s_i:03d}",
                    scene_id=scene_id,
                    order=s_i,
                    duration_seconds=seconds,
                    action=self._shot_action(entry, s_i, len(plan)),
                    visual_description=entry.get("visual", ""),
                    characters=shot_chars,
                    environment=env_key,
                    camera=cam,
                    lighting=LIGHTING_BY_TIME.get(time_of_day, LIGHTING_BY_TIME["morning"]),
                    animation=ANIMATION_BY_MOVE.get(cam.movement, ANIMATION_BY_MOVE["static"]),
                    narration_bn=chunk_text,
                    dialogue=shot_dialogue,
                    sound_effects=list(entry.get("sfx", [])),
                    transition="cut",
                )
            )

        # Scene-level transitions
        shots[-1].transition = "cross_dissolve"
        if index == 1:
            shots[0].transition = "fade_in"

        return SceneDoc(
            scene_id=scene_id,
            order=index,
            title=entry.get("title") or f"দৃশ্য {index}",
            location=env_key,
            time_of_day=time_of_day,
            characters=char_keys,
            visual_description=entry.get("visual", ""),
            background_atmosphere=entry.get("visual", ""),
            expressions="natural expressive faces matching the emotional beat",
            body_language="relaxed South Asian village body language, grounded gestures",
            camera=Camera(shot=plan[0][0], movement=plan[0][1]),
            narration_bn=narration,
            dialogue=dialogue,
            sound_effects=list(entry.get("sfx", [])),
            transition="cut",
            shots=shots,
        )

    @staticmethod
    def _dialogue_slice(dialogue: list[DialogueLine], shot_index: int, total_shots: int) -> list[DialogueLine]:
        if not dialogue:
            return []
        if total_shots == 1:
            return dialogue
        per = max(1, round(len(dialogue) / max(1, total_shots - 1)))
        start = (shot_index - 2) * per
        if shot_index == 1:
            return []
        return dialogue[start : start + per]

    @staticmethod
    def _shot_action(entry: dict[str, Any], shot_index: int, total_shots: int) -> str:
        base = entry.get("action") or "Characters act out the scene."
        if total_shots == 1:
            return base
        if shot_index == 1:
            return f"Establish the space. {base}"
        if shot_index == total_shots:
            return f"Reaction and emotional landing. {base}"
        return base

    # ------------------------------------------------------------------
    def _next_version(self, project_id: str) -> int:
        return len(self.session.exec(select(Script).where(Script.project_id == project_id)).all()) + 1

    def _dedupe_by_key(
        self, project_id: str, model, key_field: str, assets: list, asset_field: str, referenced: set[str]
    ) -> None:
        """Collapse duplicate rows sharing a logical key.

        The survivor is the row a clip already points at, so imported takes are
        never orphaned by a script regeneration.
        """
        rows = self.session.exec(select(model).where(model.project_id == project_id)).all()
        groups: dict[str, list] = {}
        for row in rows:
            groups.setdefault(getattr(row, key_field), []).append(row)

        for group in groups.values():
            if len(group) < 2:
                continue
            survivor = next((r for r in group if r.id in referenced), group[0])
            for row in group:
                if row.id == survivor.id:
                    continue
                if asset_field:
                    for asset in assets:
                        if getattr(asset, asset_field, None) == row.id:
                            setattr(asset, asset_field, survivor.id)
                            self.session.add(asset)
                self.session.delete(row)
        self.session.flush()

    def _persist_scenes(self, project_id: str, script: Script, doc: ScriptDoc) -> None:
        """Upsert scenes and shots by their stable keys.

        Regenerating a script must not create a second set of shots: imported
        clips reference shot rows by id, so we update in place and only remove
        rows that no longer exist in the new script (and are not referenced by a
        clip).
        """
        from ..models import VideoAsset

        assets = self.session.exec(
            select(VideoAsset).where(VideoAsset.project_id == project_id)
        ).all()
        referenced = {a.shot_id for a in assets if a.shot_id}

        # Heal any historical duplicates before upserting: one row per key, and
        # every clip is re-pointed at the surviving row so nothing is orphaned.
        self._dedupe_by_key(project_id, Shot, "shot_key", assets, "shot_id", referenced)
        self._dedupe_by_key(project_id, Scene, "scene_key", [], "", referenced)

        existing_scenes = {
            s.scene_key: s
            for s in self.session.exec(select(Scene).where(Scene.project_id == project_id)).all()
        }
        existing_shots = {
            s.shot_key: s
            for s in self.session.exec(select(Shot).where(Shot.project_id == project_id)).all()
        }

        keep_scene_keys: set[str] = set()
        keep_shot_keys: set[str] = set()

        for scene in doc.scenes:
            row = existing_scenes.get(scene.scene_id) or Scene(
                project_id=project_id, script_id=script.id, scene_key=scene.scene_id
            )
            row.script_id = script.id
            row.order_index = scene.order
            row.title = scene.title
            row.duration_seconds = scene.duration_seconds
            row.location = scene.location
            row.time_of_day = scene.time_of_day
            row.data_json = scene.model_dump(mode="json")
            self.session.add(row)
            self.session.flush()
            keep_scene_keys.add(scene.scene_id)

            for shot in scene.shots:
                shot_row = existing_shots.get(shot.shot_id) or Shot(
                    project_id=project_id, scene_id=row.id, shot_key=shot.shot_id
                )
                shot_row.scene_id = row.id
                shot_row.order_index = shot.order
                shot_row.duration_seconds = shot.duration_seconds
                shot_row.camera_shot = shot.camera.shot
                shot_row.camera_movement = shot.camera.movement
                shot_row.action = shot.action
                shot_row.data_json = shot.model_dump(mode="json")
                self.session.add(shot_row)
                keep_shot_keys.add(shot.shot_id)

        # Remove rows dropped from the script, unless a clip still points at them.
        for key, shot_row in existing_shots.items():
            if key not in keep_shot_keys and shot_row.id not in referenced:
                self.session.delete(shot_row)
        for key, scene_row in existing_scenes.items():
            if key not in keep_scene_keys:
                remaining = self.session.exec(
                    select(Shot).where(Shot.scene_id == scene_row.id)
                ).all()
                if not any(s.id in referenced for s in remaining):
                    for shot in remaining:
                        self.session.delete(shot)
                    self.session.delete(scene_row)
        self.session.flush()


def latest_script(session: Session, project_id: str) -> Optional[Script]:
    return session.exec(
        select(Script).where(Script.project_id == project_id).order_by(Script.version.desc())
    ).first()


def approved_script(session: Session, project_id: str) -> Optional[Script]:
    return session.exec(
        select(Script)
        .where(Script.project_id == project_id, Script.approval == ApprovalState.APPROVED.value)
        .order_by(Script.version.desc())
    ).first()


def load_script_doc(script: Script) -> ScriptDoc:
    return ScriptDoc.model_validate(script.content_json)


def shots_in_order(session: Session, project_id: str) -> list[Shot]:
    return list(
        self_sorted(session.exec(select(Shot).where(Shot.project_id == project_id)).all())
    )


def self_sorted(shots: list[Shot]) -> list[Shot]:
    return sorted(shots, key=lambda s: (s.shot_key.split("_SHOT_")[0], s.order_index))
