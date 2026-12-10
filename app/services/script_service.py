"""Script, scene and shot editing — shared by UI and REST API.

All identifiers stay stable across reordering: a scene keeps its ``SCENE_XXX``
key and a shot keeps its ``SCENE_XXX_SHOT_XXX`` key; only ``order`` changes.
Regenerating one scene or shot never touches its siblings, so approved assets
for other shots survive.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Optional

from pydantic import ValidationError as PydanticValidationError
from sqlmodel import Session, select

from ..engines import script_engine
from ..models import ApprovalState, Project, Scene, Script, Shot, utcnow
from ..schemas import DialogueLine, SceneDoc, ScriptDoc, ShotDoc
from .errors import ConflictError, NotFoundError, ValidationError

log = logging.getLogger(__name__)


def get(session: Session, script_id: str) -> Script:
    script = session.get(Script, script_id)
    if script is None:
        raise NotFoundError("script not found")
    return script


def latest(session: Session, project_id: str) -> Optional[Script]:
    return script_engine.latest_script(session, project_id)


def load_doc(script: Script) -> ScriptDoc:
    try:
        return ScriptDoc.model_validate(script.content_json)
    except PydanticValidationError as exc:
        raise ValidationError(f"stored script is invalid: {exc}") from exc


def save_doc(session: Session, project_id: str, script: Script, doc: ScriptDoc) -> None:
    """Write the document and synchronise the queryable Scene/Shot rows."""
    try:
        doc.model_validate(doc.model_dump())
    except PydanticValidationError as exc:
        raise ValidationError(str(exc)) from exc
    script.content_json = doc.model_dump(mode="json")
    session.add(script)

    scene_rows = {
        r.scene_key: r
        for r in session.exec(select(Scene).where(Scene.project_id == project_id)).all()
    }
    wanted_scenes = {s.scene_id for s in doc.scenes}
    for key, row in scene_rows.items():
        if key not in wanted_scenes:
            _delete_scot_rows(session, project_id, key, None)
            session.delete(row)

    for scene in doc.scenes:
        row = scene_rows.get(scene.scene_id) or Scene(
            project_id=project_id, script_id=script.id, scene_key=scene.scene_id
        )
        row.order_index = scene.order
        row.title = scene.title
        row.duration_seconds = scene.duration_seconds
        row.location = scene.location
        row.time_of_day = str(scene.time_of_day)
        row.data_json = scene.model_dump(mode="json")
        session.add(row)
        session.flush()

        shot_rows = {
            r.shot_key: r
            for r in session.exec(select(Shot).where(Shot.project_id == project_id, Shot.scene_id == row.id)).all()
        }
        wanted_shots = {s.shot_id for s in scene.shots}
        for key, srow in shot_rows.items():
            if key not in wanted_shots:
                _delete_scot_rows(session, project_id, scene.scene_id, key)
                session.delete(srow)
        for shot in scene.shots:
            srow = shot_rows.get(shot.shot_id) or Shot(
                project_id=project_id, scene_id=row.id, shot_key=shot.shot_id
            )
            srow.order_index = shot.order
            srow.duration_seconds = shot.duration_seconds
            srow.camera_shot = str(shot.camera.shot)
            srow.camera_movement = str(shot.camera.movement)
            srow.action = shot.action
            srow.data_json = shot.model_dump(mode="json")
            session.add(srow)
    session.flush()


def _delete_scot_rows(session: Session, project_id: str, scene_key: Optional[str], shot_key: Optional[str]) -> None:
    """Remove downstream rows for a deleted scene/shot (keeps DB integrity)."""
    from ..models import Prompt, StoryboardPanel, VideoAsset

    shot_rows = session.exec(select(Shot).where(Shot.project_id == project_id)).all()
    if shot_key:
        ids = {r.id for r in shot_rows if r.shot_key == shot_key}
    elif scene_key:
        ids = {r.id for r in shot_rows if r.shot_key.startswith(scene_key + "_SHOT_")}
    else:
        ids = set()
    if not ids:
        return
    for model in (Prompt, StoryboardPanel, VideoAsset):
        for row in session.exec(select(model).where(model.project_id == project_id)).all():
            if getattr(row, "shot_id", "") in ids:
                session.delete(row)


def approve(session: Session, script_id: str) -> Script:
    script = get(session, script_id)
    script.approval = ApprovalState.APPROVED.value
    script.approved_at = utcnow()
    session.add(script)
    session.flush()
    return script


def reject(session: Session, script_id: str) -> Script:
    script = get(session, script_id)
    script.approval = ApprovalState.REJECTED.value
    session.add(script)
    session.flush()
    return script


def _canonical_scene(session: Session, project_id: str, value: str) -> str:
    """Accept either a database row id or a stable SCENE_XXX key."""
    row = session.get(Scene, value)
    return row.scene_key if row is not None and row.project_id == project_id else value


def _canonical_shot(session: Session, project_id: str, value: str) -> str:
    """Accept either a database row id or a stable SCENE_XXX_SHOT_XXX key."""
    row = session.get(Shot, value)
    return row.shot_key if row is not None and row.project_id == project_id else value


def _scene(doc: ScriptDoc, scene_id: str) -> SceneDoc:
    result = next((s for s in doc.scenes if s.scene_id == scene_id), None)
    if result is None:
        raise NotFoundError(f"scene {scene_id} not found")
    return result


def _shot(scene: SceneDoc, shot_id: str) -> ShotDoc:
    result = next((s for s in scene.shots if s.shot_id == shot_id), None)
    if result is None:
        raise NotFoundError(f"shot {shot_id} not found")
    return result


def update_scene(session: Session, script_id: str, scene_id: str, changes: dict) -> dict:
    """Edit scalar scene fields; ``expected_version`` guards stale writes."""
    script = get(session, script_id)
    if "expected_version" in changes and changes["expected_version"] != script.version:
        raise ConflictError("script was revised while editing; reload before saving")
    scene_id = _canonical_scene(session, script.project_id, scene_id)
    doc = load_doc(script)
    scene = _scene(doc, scene_id)
    for key in ("title", "location", "time_of_day", "visual_description",
                "background_atmosphere", "expressions", "body_language", "narration_bn", "transition"):
        if key in changes and changes[key] is not None:
            setattr(scene, key, str(changes[key]))
    if "sound_effects" in changes:
        scene.sound_effects = [str(x) for x in (changes["sound_effects"] or [])]
    if "characters" in changes:
        scene.characters = [str(x) for x in (changes["characters"] or [])]
    doc.total_duration = round(sum(s.recompute_duration() for s in doc.scenes), 2)
    save_doc(session, script.project_id, script, doc)
    return scene.model_dump(mode="json")


def update_shot(session: Session, script_id: str, shot_id: str, changes: dict) -> dict:
    script = get(session, script_id)
    if "expected_version" in changes and changes["expected_version"] != script.version:
        raise ConflictError("script was revised while editing; reload before saving")
    shot_id = _canonical_shot(session, script.project_id, shot_id)
    doc = load_doc(script)
    scene = next((s for s in doc.scenes if any(sh.shot_id == shot_id for sh in s.shots)), None)
    if scene is None:
        raise NotFoundError(f"shot {shot_id} not found")
    shot = _shot(scene, shot_id)
    for key in ("action", "visual_description", "lighting", "animation", "narration_bn", "transition"):
        if key in changes and changes[key] is not None:
            setattr(shot, key, str(changes[key]))
    if "duration_seconds" in changes:
        try:
            shot.duration_seconds = float(changes["duration_seconds"])
        except (TypeError, ValueError) as exc:
            raise ValidationError("duration_seconds must be a number") from exc
    if "camera" in changes and isinstance(changes["camera"], dict):
        for key, value in changes["camera"].items():
            if hasattr(shot.camera, key) and value is not None:
                setattr(shot.camera, key, value)
    if "characters" in changes:
        shot.characters = [str(x) for x in (changes["characters"] or [])]
    if "dialogue" in changes:
        shot.dialogue = [DialogueLine.model_validate(x) for x in (changes["dialogue"] or [])]
    if "sound_effects" in changes:
        shot.sound_effects = [str(x) for x in (changes["sound_effects"] or [])]
    scene.recompute_duration()
    doc.total_duration = round(sum(s.recompute_duration() for s in doc.scenes), 2)
    save_doc(session, script.project_id, script, doc)
    return shot.model_dump(mode="json")


def add_scene(session: Session, script_id: str, after_scene_id: Optional[str] = None) -> dict:
    script = get(session, script_id)
    doc = load_doc(script)
    number = max([int(s.scene_id.split("_")[-1]) for s in doc.scenes] + [0]) + 1
    scene_id = f"SCENE_{number:03d}"
    scene = SceneDoc(scene_id=scene_id, order=len(doc.scenes) + 1, title=f"নতুন দৃশ্য {number}")
    insert_at = len(doc.scenes)
    if after_scene_id:
        after_scene_id = _canonical_scene(session, script.project_id, after_scene_id)
        idx = next((i for i, s in enumerate(doc.scenes) if s.scene_id == after_scene_id), None)
        if idx is not None:
            insert_at = idx + 1
    doc.scenes.insert(insert_at, scene)
    _renumber(doc)
    save_doc(session, script.project_id, script, doc)
    return scene.model_dump(mode="json")


def delete_scene(session: Session, script_id: str, scene_id: str, confirm: bool = False) -> dict:
    if not confirm:
        raise ValidationError("deleting a scene requires confirm=true")
    script = get(session, script_id)
    doc = load_doc(script)
    if len(doc.scenes) <= 1:
        raise ValidationError("a script must keep at least one scene")
    scene_id = _canonical_scene(session, script.project_id, scene_id)
    scene = _scene(doc, scene_id)
    doc.scenes.remove(scene)
    _renumber(doc)
    save_doc(session, script.project_id, script, doc)
    return {"deleted": scene_id, "scenes": len(doc.scenes)}


def duplicate_scene(session: Session, script_id: str, scene_id: str) -> dict:
    script = get(session, script_id)
    scene_id = _canonical_scene(session, script.project_id, scene_id)
    doc = load_doc(script)
    source = _scene(doc, scene_id)
    number = max([int(s.scene_id.split("_")[-1]) for s in doc.scenes] + [0]) + 1
    new_id = f"SCENE_{number:03d}"
    clone = source.model_copy(deep=True)
    clone.scene_id = new_id
    for i, shot in enumerate(clone.shots, start=1):
        shot.shot_id = f"{new_id}_SHOT_{i:03d}"
        shot.scene_id = new_id
        shot.order = i
    clone.order = len(doc.scenes) + 1
    doc.scenes.append(clone)
    _renumber(doc)
    save_doc(session, script.project_id, script, doc)
    return clone.model_dump(mode="json")


def add_shot(session: Session, script_id: str, scene_id: str) -> dict:
    script = get(session, script_id)
    scene_id = _canonical_scene(session, script.project_id, scene_id)
    doc = load_doc(script)
    scene = _scene(doc, scene_id)
    number = max([int(s.shot_id.split("_")[-1]) for s in scene.shots] + [0]) + 1
    shot = ShotDoc(shot_id=f"{scene_id}_SHOT_{number:03d}", scene_id=scene_id,
                   order=len(scene.shots) + 1, action="describe the action for this shot")
    scene.shots.append(shot)
    scene.recompute_duration()
    doc.total_duration = round(sum(s.recompute_duration() for s in doc.scenes), 2)
    save_doc(session, script.project_id, script, doc)
    return shot.model_dump(mode="json")


def delete_shot(session: Session, script_id: str, shot_id: str, confirm: bool = False) -> dict:
    if not confirm:
        raise ValidationError("deleting a shot requires confirm=true")
    script = get(session, script_id)
    doc = load_doc(script)
    scene = next((s for s in doc.scenes if any(sh.shot_id == shot_id for sh in s.shots)), None)
    if scene is None:
        raise NotFoundError(f"shot {shot_id} not found")
    if len(scene.shots) <= 1:
        raise ValidationError("a scene must keep at least one shot")
    shot = _shot(scene, shot_id)
    scene.shots.remove(shot)
    for i, sh in enumerate(scene.shots, start=1):
        sh.order = i
    scene.recompute_duration()
    doc.total_duration = round(sum(s.recompute_duration() for s in doc.scenes), 2)
    save_doc(session, script.project_id, script, doc)
    return {"deleted": shot_id, "shots": len(scene.shots)}


def duplicate_shot(session: Session, script_id: str, shot_id: str) -> dict:
    script = get(session, script_id)
    shot_id = _canonical_shot(session, script.project_id, shot_id)
    doc = load_doc(script)
    scene = next((s for s in doc.scenes if any(sh.shot_id == shot_id for sh in s.shots)), None)
    if scene is None:
        raise NotFoundError(f"shot {shot_id} not found")
    source = _shot(scene, shot_id)
    number = max([int(s.shot_id.split("_")[-1]) for s in scene.shots] + [0]) + 1
    clone = source.model_copy(deep=True)
    clone.shot_id = f"{scene.scene_id}_SHOT_{number:03d}"
    clone.order = len(scene.shots) + 1
    scene.shots.append(clone)
    scene.recompute_duration()
    doc.total_duration = round(sum(s.recompute_duration() for s in doc.scenes), 2)
    save_doc(session, script.project_id, script, doc)
    return clone.model_dump(mode="json")


def reorder_scenes(session: Session, script_id: str, ordered_ids: list[str]) -> dict:
    script = get(session, script_id)
    doc = load_doc(script)
    if set(ordered_ids) != {s.scene_id for s in doc.scenes}:
        raise ValidationError("ordered_ids must contain every scene exactly once")
    by_id = {s.scene_id: s for s in doc.scenes}
    for order, sid in enumerate(ordered_ids, start=1):
        by_id[sid].order = order
    doc.scenes = [by_id[sid] for sid in ordered_ids]
    save_doc(session, script.project_id, script, doc)
    return {"scenes": ordered_ids}


def reorder_shots(session: Session, script_id: str, scene_id: str, ordered_ids: list[str]) -> dict:
    script = get(session, script_id)
    scene_id = _canonical_scene(session, script.project_id, scene_id)
    ordered_ids = [_canonical_shot(session, script.project_id, x) for x in ordered_ids]
    doc = load_doc(script)
    scene = _scene(doc, scene_id)
    if set(ordered_ids) != {s.shot_id for s in scene.shots}:
        raise ValidationError("ordered_ids must contain every shot in the scene exactly once")
    by_id = {s.shot_id: s for s in scene.shots}
    for order, sid in enumerate(ordered_ids, start=1):
        by_id[sid].order = order
    scene.shots = [by_id[sid] for sid in ordered_ids]
    save_doc(session, script.project_id, script, doc)
    return {"scene": scene_id, "shots": ordered_ids}


def split_shot(session: Session, script_id: str, shot_id: str) -> dict:
    script = get(session, script_id)
    shot_id = _canonical_shot(session, script.project_id, shot_id)
    doc = load_doc(script)
    scene = next((s for s in doc.scenes if any(sh.shot_id == shot_id for sh in s.shots)), None)
    if scene is None:
        raise NotFoundError(f"shot {shot_id} not found")
    shot = _shot(scene, shot_id)
    sentences = script_engine.split_sentences(shot.narration_bn)
    if len(sentences) < 2:
        raise ValidationError("shot needs at least two narration sentences to split")
    half = len(sentences) // 2
    first, second = sentences[:half], sentences[half:]
    seconds = round(max(3.0, shot.duration_seconds / 2), 2)
    new_number = max([int(s.shot_id.split("_")[-1]) for s in scene.shots] + [0]) + 1
    new_shot = shot.model_copy(deep=True)
    new_shot.shot_id = f"{scene.scene_id}_SHOT_{new_number:03d}"
    new_shot.order = shot.order + 1
    new_shot.narration_bn = " ".join(second)
    new_shot.dialogue = []
    new_shot.duration_seconds = seconds
    shot.narration_bn = " ".join(first)
    shot.duration_seconds = seconds
    idx = scene.shots.index(shot)
    scene.shots.insert(idx + 1, new_shot)
    for i, sh in enumerate(scene.shots, start=1):
        sh.order = i
    scene.recompute_duration()
    doc.total_duration = round(sum(s.recompute_duration() for s in doc.scenes), 2)
    save_doc(session, script.project_id, script, doc)
    return {"original": shot.shot_id, "created": new_shot.shot_id}


def merge_shots(session: Session, script_id: str, shot_id: str, with_shot_id: str) -> dict:
    script = get(session, script_id)
    shot_id = _canonical_shot(session, script.project_id, shot_id)
    with_shot_id = _canonical_shot(session, script.project_id, with_shot_id)
    doc = load_doc(script)
    scene = next((s for s in doc.scenes if any(sh.shot_id == shot_id for sh in s.shots)), None)
    if scene is None:
        raise NotFoundError(f"shot {shot_id} not found")
    first, second = _shot(scene, shot_id), _shot(scene, with_shot_id)
    if first is second:
        raise ValidationError("choose two different shots")
    if abs(first.order - second.order) != 1:
        raise ValidationError("only adjacent shots in the same scene can be merged")
    earlier, later = sorted((first, second), key=lambda s: s.order)
    earlier.narration_bn = " ".join(x for x in (earlier.narration_bn, later.narration_bn) if x).strip()
    earlier.dialogue = earlier.dialogue + later.dialogue
    earlier.sound_effects = list(dict.fromkeys(earlier.sound_effects + later.sound_effects))
    earlier.duration_seconds = round(earlier.duration_seconds + later.duration_seconds, 2)
    scene.shots.remove(later)
    for i, sh in enumerate(scene.shots, start=1):
        sh.order = i
    scene.recompute_duration()
    doc.total_duration = round(sum(s.recompute_duration() for s in doc.scenes), 2)
    save_doc(session, script.project_id, script, doc)
    return {"kept": earlier.shot_id, "removed": later.shot_id}


def regenerate_scene(session: Session, script_id: str, scene_id: str) -> dict:
    """Regenerate one scene from the approved story outline; siblings untouched."""
    script = get(session, script_id)
    project = session.get(Project, script.project_id)
    if project is None:
        raise NotFoundError("project not found")
    from ..engines import story_engine
    story = story_engine.latest_approved_story(session, project.id) or story_engine.latest_story(session, project.id)
    if story is None:
        raise ValidationError("no story available to regenerate this scene")
    scene_id = _canonical_scene(session, project.id, scene_id)
    doc = load_doc(script)
    target = _scene(doc, scene_id)
    idx = doc.scenes.index(target)
    outline = story.scene_outline or []
    if idx >= len(outline):
        raise ValidationError("story outline has no entry for this scene")
    from ..schemas import CharacterDoc
    chars = [CharacterDoc.model_validate(c) for c in story.characters_json]
    envs = script_engine.character_engine.default_environments()
    rebuilt = script_engine.ScriptEngine(session)._scene_from_entry(
        idx + 1, outline[idx], chars, {e.env_key for e in envs}
    )
    rebuilt.order = target.order
    doc.scenes[idx] = rebuilt
    doc.total_duration = round(sum(s.recompute_duration() for s in doc.scenes), 2)
    save_doc(session, script.project_id, script, doc)
    return rebuilt.model_dump(mode="json")


def regenerate_shot(session: Session, script_id: str, shot_id: str) -> dict:
    """Re-derive one shot's camera/animation/action from its scene context."""
    script = get(session, script_id)
    shot_id = _canonical_shot(session, script.project_id, shot_id)
    doc = load_doc(script)
    scene = next((s for s in doc.scenes if any(sh.shot_id == shot_id for sh in s.shots)), None)
    if scene is None:
        raise NotFoundError(f"shot {shot_id} not found")
    shot = _shot(scene, shot_id)
    plan = script_engine._SHOT_PLAN.get(len(scene.shots), script_engine._SHOT_PLAN[3])
    shot_size, movement = plan[min(shot.order - 1, len(plan) - 1)]
    shot.camera.shot = shot_size
    shot.camera.movement = movement
    shot.animation = script_engine.ANIMATION_BY_MOVE.get(movement, shot.animation)
    shot.lighting = script_engine.LIGHTING_BY_TIME.get(str(scene.time_of_day), shot.lighting)
    entry = scene.model_dump(mode="json")
    entry["action"] = entry.get("visual_description") or "Characters act out the scene."
    shot.action = script_engine.ScriptEngine(session)._shot_action(entry, shot.order, len(scene.shots))
    scene.recompute_duration()
    doc.total_duration = round(sum(s.recompute_duration() for s in doc.scenes), 2)
    save_doc(session, script.project_id, script, doc)
    return shot.model_dump(mode="json")


def _renumber(doc: ScriptDoc) -> None:
    for i, scene in enumerate(doc.scenes, start=1):
        scene.order = i
    doc.total_duration = round(sum(s.recompute_duration() for s in doc.scenes), 2)
