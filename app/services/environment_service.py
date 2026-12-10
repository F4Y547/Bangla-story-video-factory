"""Reusable environment/location management with reference production."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from sqlmodel import Session, select

from ..engines.character_engine import environment_reference_prompt
from ..models import ApprovalState, Environment, Project
from ..paths import ProjectPaths, resolve
from .errors import ConflictError, NotFoundError, ValidationError

log = logging.getLogger(__name__)

ENV_FIELDS = ("name", "name_bn", "description", "architecture", "palette", "continuity_notes")


def _env(session: Session, env_id: str) -> Environment:
    env = session.get(Environment, env_id)
    if env is None:
        raise NotFoundError("environment not found")
    return env


def list_environments(session: Session, project_id: str) -> list[dict]:
    rows = session.exec(
        select(Environment).where(Environment.project_id == project_id).order_by(Environment.env_key)
    ).all()
    return [
        {
            "id": e.id, "env_key": e.env_key, "name": e.name, "name_bn": e.name_bn,
            "description": e.description, "architecture": e.architecture,
            "lighting_presets": e.lighting_presets or [], "props": e.props or [],
            "palette": e.palette, "continuity_notes": e.continuity_notes,
            "approval": e.approval, "version": e.version,
            "references": [
                {"path": p, "exists": resolve(p).exists()} for p in (e.reference_paths or [])
            ],
        }
        for e in rows
    ]


def create_environment(session: Session, project: Project, name: str, name_bn: str = "") -> Environment:
    if not name.strip():
        raise ValidationError("environment name is required")
    base = "".join(ch.upper() if ch.isalnum() else "_" for ch in name)[:24].strip("_") or "ENV"
    key = f"ENV_{base}"
    if session.exec(select(Environment).where(Environment.project_id == project.id, Environment.env_key == key)).first():
        raise ConflictError(f"environment key {key} already exists")
    env = Environment(project_id=project.id, env_key=key, name=name.strip(), name_bn=name_bn.strip())
    session.add(env)
    session.flush()
    return env


def update_environment(session: Session, env_id: str, changes: dict) -> Environment:
    env = _env(session, env_id)
    for key in ENV_FIELDS:
        if key in changes and changes[key] is not None:
            setattr(env, key, str(changes[key]))
    for key in ("lighting_presets", "props"):
        if key in changes and isinstance(changes[key], list):
            setattr(env, key, [str(x) for x in changes[key]])
    if "approval" in changes:
        value = str(changes["approval"]).upper()
        if value not in {s.value for s in ApprovalState}:
            raise ValidationError(f"invalid approval state: {value}")
        env.approval = value
    session.add(env)
    session.flush()
    return env


def delete_environment(session: Session, env_id: str, confirm: bool = False) -> dict:
    if not confirm:
        raise ValidationError("deleting an environment requires confirm=true")
    env = _env(session, env_id)
    session.delete(env)
    session.flush()
    return {"deleted": env.env_key}


def reference_prompt(session: Session, env_id: str) -> str:
    return environment_reference_prompt(_env(session, env_id))


def attach_reference(session: Session, env_id: str, file_path: Path) -> Environment:
    env = _env(session, env_id)
    src = Path(file_path)
    if not src.exists():
        raise ValidationError("reference image does not exist")
    if src.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
        raise ValidationError("reference image must be PNG, JPEG or WEBP")
    dest_dir = ProjectPaths(env.project_id).environment_dir(env.env_key) / "references"
    dest = dest_dir / f"reference_{len(env.reference_paths or []) + 1}{src.suffix.lower()}"
    if src.resolve() != dest.resolve():
        dest.write_bytes(src.read_bytes())
    paths = list(env.reference_paths or [])
    paths.append(ProjectPaths(env.project_id).rel(dest))
    env.reference_paths = paths
    session.add(env)
    session.flush()
    return env


def remove_reference(session: Session, env_id: str, rel_path: str) -> Environment:
    env = _env(session, env_id)
    paths = list(env.reference_paths or [])
    if rel_path not in paths:
        raise NotFoundError("reference image is not attached to this environment")
    env.reference_paths = [p for p in paths if p != rel_path]
    session.add(env)
    session.flush()
    path = resolve(rel_path)
    try:
        path.resolve().relative_to(ProjectPaths(env.project_id).root.resolve())
        path.unlink(missing_ok=True)
    except (ValueError, OSError):
        log.warning("kept environment reference outside project root: %s", path)
    return env
