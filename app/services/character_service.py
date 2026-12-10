"""Character identity, reference production and consistency reporting."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from sqlmodel import Session, select

from ..engines import character_engine
from ..models import (
    ApprovalState, Character, CharacterAsset, Environment, Project, Shot, VideoAsset,
)
from ..paths import ProjectPaths, resolve
from .errors import ConflictError, NotFoundError, ValidationError

log = logging.getLogger(__name__)

CHAR_FIELDS = (
    "name", "name_bn", "age_appearance", "height", "body_type", "face", "hair",
    "skin_tone", "palette", "outfit", "accessories", "personality", "negative",
)


def _char(session: Session, char_id: str) -> Character:
    char = session.get(Character, char_id)
    if char is None:
        raise NotFoundError("character not found")
    return char


def list_characters(session: Session, project_id: str) -> list[dict]:
    chars = session.exec(
        select(Character).where(Character.project_id == project_id).order_by(Character.char_key)
    ).all()
    assets = session.exec(
        select(CharacterAsset).where(CharacterAsset.project_id == project_id)
    ).all()
    by_char: dict[str, list[CharacterAsset]] = {}
    for a in assets:
        by_char.setdefault(a.character_id, []).append(a)
    return [
        {
            "id": c.id, "char_key": c.char_key, "name": c.name, "name_bn": c.name_bn,
            "role": (c.voice_profile or {}).get("role", "protagonist"),
            "approval": c.approval, "locked": c.locked, "version": c.version,
            "fields": {k: getattr(c, k) for k in CHAR_FIELDS},
            "voice_profile": c.voice_profile or {},
            "references": [
                {
                    "id": a.id, "type": a.asset_type, "version": a.version,
                    "approval": a.approval, "path": a.file_path, "source": a.source,
                    "exists": resolve(a.file_path).exists(),
                }
                for a in sorted(by_char.get(c.id, []), key=lambda x: (x.asset_type, -x.version))
            ],
        }
        for c in chars
    ]


def create_character(session: Session, project: Project, name: str, name_bn: str = "") -> Character:
    if not name.strip():
        raise ValidationError("character name is required")
    base = "".join(ch.upper() if ch.isalnum() else "_" for ch in name)[:24].strip("_") or "CHAR"
    key = f"CHAR_{base}"
    if session.exec(select(Character).where(Character.project_id == project.id, Character.char_key == key)).first():
        raise ConflictError(f"character key {key} already exists")
    char = Character(project_id=project.id, char_key=key, name=name.strip(), name_bn=name_bn.strip())
    session.add(char)
    session.flush()
    return char


def update_character(session: Session, char_id: str, changes: dict) -> Character:
    char = _char(session, char_id)
    if char.locked and any(k in changes for k in CHAR_FIELDS):
        raise ConflictError("character identity is locked; unlock it before editing appearance")
    for key in CHAR_FIELDS:
        if key in changes and changes[key] is not None:
            setattr(char, key, str(changes[key]))
    if "role" in changes:
        profile = dict(char.voice_profile or {})
        profile["role"] = str(changes["role"])
        char.voice_profile = profile
    if "voice_profile" in changes and isinstance(changes["voice_profile"], dict):
        char.voice_profile = {**(char.voice_profile or {}), **changes["voice_profile"]}
    if "approval" in changes:
        value = str(changes["approval"]).upper()
        if value not in {s.value for s in ApprovalState}:
            raise ValidationError(f"invalid approval state: {value}")
        char.approval = value
    if "locked" in changes:
        char.locked = bool(changes["locked"])
    session.add(char)
    session.flush()
    return char


def assign_voice(session: Session, char_id: str, voice: str, role: str = "") -> Character:
    char = _char(session, char_id)
    profile = dict(char.voice_profile or {})
    profile["voice"] = voice
    if role:
        profile["role"] = role
    char.voice_profile = profile
    session.add(char)
    session.flush()
    return char


def delete_character(session: Session, char_id: str, confirm: bool = False) -> dict:
    if not confirm:
        raise ValidationError("deleting a character requires confirm=true")
    char = _char(session, char_id)
    if char.locked:
        raise ConflictError("character is locked; unlock it before deleting")
    for asset in session.exec(
        select(CharacterAsset).where(CharacterAsset.character_id == char.id)
    ).all():
        session.delete(asset)
    session.delete(char)
    session.flush()
    return {"deleted": char.char_key}


def reference_prompts(session: Session, char_id: str) -> dict[str, str]:
    char = _char(session, char_id)
    return {t: character_engine.character_reference_prompt(char, t) for t in character_engine.REFERENCE_TYPES}


def attach_reference(
    session: Session, char_id: str, asset_type: str, file_path: Path, source: str = "upload"
) -> CharacterAsset:
    if asset_type not in character_engine.REFERENCE_TYPES:
        raise ValidationError(
            f"unknown reference type {asset_type}; expected one of {', '.join(character_engine.REFERENCE_TYPES)}"
        )
    char = _char(session, char_id)
    if char.locked:
        raise ConflictError("character identity is locked; unlock it before replacing references")
    if not Path(file_path).exists():
        raise ValidationError("reference file does not exist")
    return character_engine.attach_reference(session, char.project_id, char.char_key, asset_type, Path(file_path), source)


def set_reference_approval(session: Session, asset_id: str, approval: str) -> CharacterAsset:
    asset = session.get(CharacterAsset, asset_id)
    if asset is None:
        raise NotFoundError("reference asset not found")
    value = approval.upper()
    if value not in {s.value for s in ApprovalState}:
        raise ValidationError(f"invalid approval state: {approval}")
    asset.approval = value
    session.add(asset)
    session.flush()
    return asset


def delete_reference(session: Session, asset_id: str, confirm: bool = False) -> dict:
    if not confirm:
        raise ValidationError("deleting a reference requires confirm=true")
    asset = session.get(CharacterAsset, asset_id)
    if asset is None:
        raise NotFoundError("reference asset not found")
    path = resolve(asset.file_path)
    session.delete(asset)
    session.flush()
    # Only remove files inside this project's directory.
    try:
        path.resolve().relative_to(ProjectPaths(asset.project_id).root.resolve())
        path.unlink(missing_ok=True)
    except (ValueError, OSError):
        log.warning("kept reference file outside project root: %s", path)
    return {"deleted": asset_id}


def consistency_report(session: Session, project_id: str) -> dict:
    """Real, transparent checklist: which references exist for each shot/character.

    This never claims frames will be identical; it only reports what is present.
    """
    chars = session.exec(select(Character).where(Character.project_id == project_id)).all()
    assets = session.exec(select(CharacterAsset).where(CharacterAsset.project_id == project_id)).all()
    approved: dict[str, set[str]] = {}
    for a in assets:
        if a.approval == ApprovalState.APPROVED.value and resolve(a.file_path).exists():
            approved.setdefault(a.character_id, set()).add(a.asset_type)
    essential = {"front", "side", "full_body", "expression"}
    char_status = []
    for c in chars:
        have = approved.get(c.id, set())
        missing = sorted(essential - have)
        char_status.append({
            "char_key": c.char_key, "name_bn": c.name_bn or c.name,
            "approved": sorted(have), "missing_essential": missing,
            "ready": not missing,
        })
    shots = session.exec(select(Shot).where(Shot.project_id == project_id).order_by(Shot.shot_key)).all()
    by_key = {c.char_key: c for c in chars}
    shot_status = []
    for shot in shots:
        keys = (shot.data_json or {}).get("characters") or []
        missing = []
        for key in keys:
            char = by_key.get(key)
            if char and not approved.get(char.id, set()) & essential:
                missing.append(key)
        shot_status.append({"shot_key": shot.shot_key, "missing_references": missing})
    return {
        "characters": char_status,
        "shots": shot_status,
        "shots_without_references": sum(1 for s in shot_status if s["missing_references"]),
        "warning": "References improve continuity but do not guarantee frame-identical characters.",
    }
