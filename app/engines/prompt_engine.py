"""Prompt engineering for Google Flow (assisted) and Veo (API).

One prompt per shot, never one prompt for the whole story. Prompts are built from
validated production data, versioned, and validated before they are handed to a
human operator or an API.
"""
from __future__ import annotations

from typing import Optional

from sqlmodel import Session, select

from ..config import NEGATIVE_BASE, VISUAL_STYLE
from ..models import ApprovalState, Character, CharacterAsset, Project, Prompt, Script
from ..schemas import CharacterDoc, EnvironmentDoc, ScriptDoc, ShotDoc

MAX_FLOW_PROMPT_CHARS = 1800
MAX_VEO_PROMPT_CHARS = 1000


def _char_block(char: CharacterDoc, has_ref: bool) -> str:
    ref_line = (
        "Use the attached approved character reference image. Match face, hairstyle, "
        "body proportions, clothing and accessories exactly."
        if has_ref
        else "No approved reference image exists yet - generate a reference first, then reuse it."
    )
    return (
        f"- {char.name} ({char.name_bn}) as {char.role}\n"
        f"  {ref_line}\n"
        f"  identity: {char.age_appearance}, {char.height}, {char.body_type}; "
        f"face {char.face}; hair {char.hair}; skin {char.skin_tone}; "
        f"outfit {char.outfit}; accessories {char.accessories}"
    )


def build_positive(
    shot: ShotDoc,
    chars: list[CharacterDoc],
    env: Optional[EnvironmentDoc],
    ref_available: dict[str, bool],
    target: str = "flow",
) -> str:
    char_lines = "\n".join(_char_block(c, ref_available.get(c.char_key, False)) for c in chars) or "- none in frame"
    env_line = (
        f"{env.name} ({env.name_bn}) - {env.description} Architecture: {env.architecture}. "
        f"Key props: {', '.join(env.props)}. Palette: {env.palette}. Continuity: {env.continuity_notes}"
        if env
        else "Traditional rural Bengali village environment."
    )
    dialogue_line = ""
    if shot.dialogue:
        spoken = "; ".join(f"{d.speaker} says: {d.text_bn}" for d in shot.dialogue)
        dialogue_line = (
            f"\n\nLIP SYNC / DIALOGUE:\n{spoken}\n"
            f"Characters speak with natural lip movement and matching facial emotion. "
            f"Do not render any text on screen."
        )

    body = f"""SCENE ID: {shot.shot_id}

VISUAL STYLE:
{VISUAL_STYLE}.

CHARACTER:
{char_lines}

ENVIRONMENT:
{env_line}

ACTION:
{shot.action}
{shot.visual_description}

CAMERA:
{shot.camera.describe()}

LIGHTING:
{shot.lighting}

ANIMATION:
{shot.animation}

CONTINUITY:
Maintain exactly the same character identity and the same environment as the approved references.
Same time of day, same costumes, same props in the same positions as the previous shot.{dialogue_line}

DURATION:
{shot.duration_seconds:.1f} seconds of screen time, single continuous take."""

    if target == "veo":
        # Veo prompts perform best when compact and action-focused.
        body = (
            f"{VISUAL_STYLE}. {shot.action} Characters: "
            + ", ".join(f"{c.name} ({c.outfit})" for c in chars)
            + f". Location: {env.name if env else 'Bengali village'}, {shot.lighting}. "
            f"Camera: {shot.camera.describe()}. {shot.animation}. "
            f"Maintain the same character identity and environment as the reference images."
        )
    return body


def build_negative(chars: list[CharacterDoc], target: str = "flow") -> str:
    extra = " ".join(c.negative for c in chars if c.negative)
    base = f"{NEGATIVE_BASE}. {extra}".strip()
    if target == "veo":
        return base[:500]
    return base


def build_start_frame(shot: ShotDoc, chars: list[CharacterDoc], env: Optional[EnvironmentDoc]) -> str:
    return (
        f"FIRST FRAME of {shot.shot_id}. {VISUAL_STYLE}. "
        f"Composition: {shot.camera.describe()}. "
        f"Characters present: {', '.join(c.name for c in chars) or 'none'}. "
        f"Environment: {env.name if env else 'Bengali village'}. "
        f"Lighting: {shot.lighting}. Action at frame one: {shot.action} "
        f"Still image, no motion blur, no text."
    )


def build_end_frame(shot: ShotDoc, chars: list[CharacterDoc], env: Optional[EnvironmentDoc]) -> str:
    return (
        f"LAST FRAME of {shot.shot_id}, the moment the shot ends. {VISUAL_STYLE}. "
        f"Same camera position as the first frame ({shot.camera.describe()}). "
        f"Characters present: {', '.join(c.name for c in chars) or 'none'} in their final pose. "
        f"Environment: {env.name if env else 'Bengali village'}. Lighting: {shot.lighting}. "
        f"Still image, no motion blur, no text."
    )


def validate_prompt(text: str, target: str, refs_missing: list[str]) -> list[str]:
    notes: list[str] = []
    limit = MAX_VEO_PROMPT_CHARS if target == "veo" else MAX_FLOW_PROMPT_CHARS
    if len(text) > limit:
        notes.append(f"prompt is {len(text)} chars, above the recommended {limit} for {target}")
    if "AVOID" not in text and target == "flow":
        notes.append("negative constraints are stored separately - paste them into the AVOID field")
    for key in refs_missing:
        notes.append(f"no approved reference image for {key}")
    if "\n\n" not in text and target == "flow":
        notes.append("prompt is not sectioned - Flow responds better to labelled blocks")
    return notes


class PromptEngine:
    def __init__(self, session: Session):
        self.session = session

    def generate_for_script(self, project: Project, script: Script, target: str = "flow") -> list[Prompt]:
        doc = ScriptDoc.model_validate(script.content_json)
        ref_map = self._reference_map(project.id)
        created: list[Prompt] = []
        for shot in doc.all_shots():
            chars = [c for c in doc.characters if c.char_key in shot.characters]
            env = doc.environment(shot.environment)
            ref_available = {c.char_key: ref_map.get(c.char_key, False) for c in chars}
            missing = [k for k, v in ref_available.items() if not v]

            positive = build_positive(shot, chars, env, ref_available, target)
            negative = build_negative(chars, target)
            version = self._next_version(project.id, shot.shot_id, target)
            notes = validate_prompt(positive, target, missing)

            prompt = Prompt(
                project_id=project.id,
                shot_id=self._shot_row_id(project.id, shot.shot_id),
                shot_key=shot.shot_id,
                model_target=target,
                version=version,
                positive=positive,
                negative=negative,
                start_frame=build_start_frame(shot, chars, env),
                end_frame=build_end_frame(shot, chars, env),
                reference_ids=[],
                validation_notes=notes,
                approval=ApprovalState.PENDING.value,
            )
            self.session.add(prompt)
            created.append(prompt)
        self.session.flush()
        return created

    # ------------------------------------------------------------------
    def _reference_map(self, project_id: str) -> dict[str, bool]:
        chars = self.session.exec(select(Character).where(Character.project_id == project_id)).all()
        out: dict[str, bool] = {}
        for c in chars:
            count = len(
                self.session.exec(
                    select(CharacterAsset).where(CharacterAsset.character_id == c.id)
                ).all()
            )
            out[c.char_key] = count > 0
        return out

    def _shot_row_id(self, project_id: str, shot_key: str) -> str:
        from ..models import Shot

        row = self.session.exec(
            select(Shot).where(Shot.project_id == project_id, Shot.shot_key == shot_key)
        ).first()
        return row.id if row else ""

    def _next_version(self, project_id: str, shot_key: str, target: str) -> int:
        rows = self.session.exec(
            select(Prompt).where(
                Prompt.project_id == project_id,
                Prompt.shot_key == shot_key,
                Prompt.model_target == target,
            )
        ).all()
        return len(rows) + 1


def prompts_for_project(session: Session, project_id: str, target: str = "flow") -> list[Prompt]:
    """Latest prompt version per shot, in shot order."""
    rows = session.exec(
        select(Prompt).where(Prompt.project_id == project_id, Prompt.model_target == target)
    ).all()
    latest: dict[str, Prompt] = {}
    for p in rows:
        cur = latest.get(p.shot_key)
        if cur is None or p.version > cur.version:
            latest[p.shot_key] = p
    return [latest[k] for k in sorted(latest)]
