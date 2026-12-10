"""Character consistency and environment design.

Generates the reference-sheet prompt package that a human (or an image model)
uses inside Google Flow to create character references, and stores the resulting
approved references so later shots can reuse them.
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable

from sqlmodel import Session, select

from ..config import VISUAL_STYLE
from ..models import ApprovalState, Character, CharacterAsset, Environment
from ..paths import ProjectPaths
from ..schemas import EnvironmentDoc
from . import offline_brain

REFERENCE_TYPES = ("front", "side", "full_body", "back", "expression", "outfit", "pose")

_REFERENCE_CAMERA = {
    "front": "front-facing portrait, eye level, symmetrical framing, neutral expression",
    "side": "pure side profile view, eye level, neutral expression",
    "full_body": "full body standing pose, front view, arms relaxed, feet visible, head to toe",
    "back": "back view, full body, same outfit, hair visible",
    "expression": "expression sheet with six heads: neutral, happy, surprised, worried, angry, laughing",
    "outfit": "costume reference sheet showing the outfit laid flat with fabric detail and accessories",
    "pose": "pose sheet with four full-body poses: walking, pointing, sitting, arms crossed",
}


def default_environments(village: str = "গ্রাম") -> list[EnvironmentDoc]:
    out: list[EnvironmentDoc] = []
    for raw in offline_brain._build_environments(village):
        out.append(
            EnvironmentDoc(
                env_key=raw["env_key"],
                name=raw["name"],
                name_bn=raw["name_bn"],
                description=raw["description"],
                architecture=raw["architecture"],
                lighting_presets=raw.get("lighting", []),
                props=raw.get("props", []),
                palette=raw.get("palette", ""),
                continuity_notes=raw.get("continuity", ""),
            )
        )
    return out


def character_reference_prompt(char: Character, asset_type: str) -> str:
    """A Flow-ready prompt that produces a consistent character reference sheet."""
    camera = _REFERENCE_CAMERA.get(asset_type, _REFERENCE_CAMERA["front"])
    return (
        f"CHARACTER REFERENCE SHEET - {char.name} ({char.name_bn})\n"
        f"{camera}\n\n"
        f"STYLE: {VISUAL_STYLE}. Clean neutral studio background, soft even lighting, "
        f"no scene, no props, no text.\n\n"
        f"IDENTITY (must match exactly):\n"
        f"- age appearance: {char.age_appearance}\n"
        f"- height and build: {char.height}, {char.body_type}\n"
        f"- face: {char.face}\n"
        f"- hair: {char.hair}\n"
        f"- skin tone: {char.skin_tone}\n"
        f"- outfit: {char.outfit}\n"
        f"- accessories: {char.accessories}\n"
        f"- colour palette: {char.palette}\n\n"
        f"AVOID: {char.negative or 'design drift, different outfit, modern clothing, text, watermark'}, "
        f"multiple characters, cropped limbs, extra fingers"
    )


def environment_reference_prompt(env: Environment) -> str:
    return (
        f"ENVIRONMENT REFERENCE - {env.name} ({env.name_bn})\n"
        f"Wide establishing view, no characters, no text.\n\n"
        f"STYLE: {VISUAL_STYLE}.\n\n"
        f"ARCHITECTURE AND GEOGRAPHY: {env.architecture}\n"
        f"DESCRIPTION: {env.description}\n"
        f"KEY PROPS: {', '.join(env.props)}\n"
        f"COLOUR PALETTE: {env.palette}\n"
        f"CONTINUITY: {env.continuity_notes}\n\n"
        f"AVOID: modern buildings, vehicles, power lines, western architecture, text, watermark"
    )


def attach_reference(
    session: Session,
    project_id: str,
    char_key: str,
    asset_type: str,
    file_path: Path,
    source: str = "flow",
) -> CharacterAsset:
    """Register an approved reference image for a character."""
    char = session.exec(
        select(Character).where(Character.project_id == project_id, Character.char_key == char_key)
    ).first()
    if char is None:
        raise ValueError(f"unknown character {char_key}")
    paths = ProjectPaths(project_id).ensure()
    dest = paths.character_dir(char_key) / f"{asset_type}{file_path.suffix.lower()}"
    if file_path.resolve() != dest.resolve():
        dest.write_bytes(file_path.read_bytes())

    version = len(
        session.exec(
            select(CharacterAsset).where(
                CharacterAsset.character_id == char.id, CharacterAsset.asset_type == asset_type
            )
        ).all()
    ) + 1
    asset = CharacterAsset(
        character_id=char.id,
        project_id=project_id,
        asset_type=asset_type,
        file_path=paths.rel(dest),
        version=version,
        approval=ApprovalState.APPROVED.value,
        source=source,
    )
    session.add(asset)
    session.flush()
    return asset


def reference_index(session: Session, project_id: str) -> dict[str, list[CharacterAsset]]:
    """char_key -> approved assets, newest first."""
    chars = session.exec(select(Character).where(Character.project_id == project_id)).all()
    out: dict[str, list[CharacterAsset]] = {}
    for char in chars:
        assets = session.exec(
            select(CharacterAsset)
            .where(CharacterAsset.character_id == char.id)
            .order_by(CharacterAsset.version.desc())
        ).all()
        out[char.char_key] = list(assets)
    return out


def characters_for_prompt(session: Session, project_id: str, keys: Iterable[str]) -> list[Character]:
    rows = session.exec(select(Character).where(Character.project_id == project_id)).all()
    by_key = {r.char_key: r for r in rows}
    return [by_key[k] for k in keys if k in by_key]
