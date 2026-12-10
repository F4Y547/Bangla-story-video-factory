"""Music/SFX library and clip take management."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Optional

from sqlmodel import Session, select

from ..config import MUSIC_DIR, ROOT, SFX_DIR
from ..editor.clip_manager import ClipImportError, ClipManager
from ..models import ApprovalState, AudioAsset, Project, VideoAsset
from ..paths import resolve
from .errors import NotFoundError, ValidationError

log = logging.getLogger(__name__)

AUDIO_SUFFIXES = {".mp3", ".wav", ".ogg", ".m4a", ".flac", ".aac"}
MAX_LIBRARY_BYTES = 60 * 1024 * 1024
LICENSE_MANIFEST = "licenses.json"


def _folder(kind: str) -> Path:
    if kind == "music":
        return MUSIC_DIR
    if kind == "sfx":
        return SFX_DIR
    raise ValidationError("kind must be 'music' or 'sfx'")


def _manifest(folder: Path) -> dict:
    path = folder / LICENSE_MANIFEST
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def _safe_name(name: str) -> str:
    cleaned = Path(name).name
    if not cleaned or cleaned in {".", ".."} or any(c in cleaned for c in "/\\"):
        raise ValidationError("invalid audio file name")
    return cleaned


def list_library(kind: str, search: str = "") -> list[dict]:
    folder = _folder(kind)
    licenses = _manifest(folder)
    items = []
    for file in sorted(folder.iterdir()):
        if not file.is_file() or file.suffix.lower() not in AUDIO_SUFFIXES:
            continue
        if search and search.lower() not in file.name.lower():
            continue
        info = licenses.get(file.name, {})
        items.append({
            "name": file.name,
            "kind": kind,
            "size_bytes": file.stat().st_size,
            "license": info.get("license", "unknown"),
            "licensing_verified": bool(info.get("verified", False)),
            "warning": "" if info.get("verified") else "Licensing unverified — confirm you may use this audio before publishing.",
        })
    return items


def upload_library(kind: str, name: str, data: bytes) -> dict:
    folder = _folder(kind)
    safe = _safe_name(name)
    if Path(safe).suffix.lower() not in AUDIO_SUFFIXES:
        raise ValidationError(f"unsupported audio format; allowed: {', '.join(sorted(AUDIO_SUFFIXES))}")
    if len(data) > MAX_LIBRARY_BYTES:
        raise ValidationError("audio file exceeds the 60 MB library limit")
    if len(data) < 128:
        raise ValidationError("audio file is empty or truncated")
    (folder / safe).write_bytes(data)
    return {"name": safe, "kind": kind, "warning": "Licensing unverified — set a verified licence before publishing."}


def rename_library(kind: str, old: str, new: str) -> dict:
    folder = _folder(kind)
    src = folder / _safe_name(old)
    dst = folder / _safe_name(new)
    if not src.exists():
        raise NotFoundError("audio asset not found")
    if Path(dst.name).suffix.lower() not in AUDIO_SUFFIXES:
        raise ValidationError("renamed file must keep a supported audio extension")
    if dst.exists():
        raise ValidationError("target name already exists")
    src.rename(dst)
    licenses = _manifest(folder)
    if old in licenses:
        licenses[new] = licenses.pop(old)
        (folder / LICENSE_MANIFEST).write_text(json.dumps(licenses, indent=2), encoding="utf-8")
    return {"name": dst.name}


def delete_library(kind: str, name: str, confirm: bool = False) -> dict:
    if not confirm:
        raise ValidationError("deleting an audio asset requires confirm=true")
    folder = _folder(kind)
    path = folder / _safe_name(name)
    if not path.exists():
        raise NotFoundError("audio asset not found")
    path.unlink()
    return {"deleted": name}


def set_license(kind: str, name: str, license_name: str, verified: bool) -> dict:
    folder = _folder(kind)
    safe = _safe_name(name)
    if not (folder / safe).exists():
        raise NotFoundError("audio asset not found")
    if not license_name.strip():
        raise ValidationError("licence name is required")
    manifest = _manifest(folder)
    manifest[safe] = {"license": license_name.strip(), "verified": bool(verified)}
    (folder / LICENSE_MANIFEST).write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"name": safe, "license": license_name.strip(), "verified": bool(verified)}


def assign(
    session: Session,
    project_id: str,
    kind: str,
    rel_path: str,
    scene_id: str = "",
    shot_id: str = "",
    volume: float = 0.35,
    start: float = 0.0,
    end: float = 0.0,
    fade_in: float = 0.0,
    fade_out: float = 0.0,
    loop: bool = False,
) -> AudioAsset:
    if kind not in {"music", "sfx"}:
        raise ValidationError("kind must be 'music' or 'sfx'")
    folder = _folder(kind).resolve()
    src = resolve(rel_path) if str(rel_path).startswith("assets/") else folder / _safe_name(rel_path)
    if not src.exists():
        raise ValidationError("audio file does not exist")
    try:
        src.resolve().relative_to(folder)
    except ValueError as exc:
        raise ValidationError("audio file must come from the music or SFX library") from exc
    asset = AudioAsset(
        project_id=project_id, scene_id=scene_id, shot_id=shot_id, kind=kind,
        file_path=rel(rel_path),
        metadata_json={
            "volume": max(0.0, min(1.0, float(volume))),
            "start": max(0.0, float(start)),
            "end": max(0.0, float(end)),
            "fade_in": max(0.0, float(fade_in)),
            "fade_out": max(0.0, float(fade_out)),
            "loop": bool(loop),
        },
    )
    session.add(asset)
    session.flush()
    return asset


def rel(path: str) -> str:
    """Library paths are stored relative to the assets directory."""
    p = Path(path)
    try:
        return "assets/" + p.resolve().relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        return p.as_posix()


def list_assignments(session: Session, project_id: str) -> list[dict]:
    rows = session.exec(
        select(AudioAsset).where(AudioAsset.kind.in_(["music", "sfx"]), AudioAsset.project_id == project_id)
    ).all()
    return [
        {
            "id": r.id, "kind": r.kind, "path": r.file_path, "exists": resolve(r.file_path).exists(),
            "scene_id": r.scene_id, "shot_id": r.shot_id, **(r.metadata_json or {}),
        }
        for r in rows
    ]


def unassign(session: Session, project_id: str, asset_id: str) -> dict:
    asset = session.get(AudioAsset, asset_id)
    if asset is None or asset.project_id != project_id:
        raise NotFoundError("assignment not found")
    session.delete(asset)
    session.flush()
    return {"deleted": asset_id}


# ----------------------------------------------------------------------
# Clip takes
# ----------------------------------------------------------------------
def list_takes(session: Session, project_id: str) -> list[dict]:
    rows = session.exec(
        select(VideoAsset).where(VideoAsset.project_id == project_id).order_by(VideoAsset.shot_key, VideoAsset.take)
    ).all()
    return [
        {
            "id": a.id, "shot_key": a.shot_key, "take": a.take, "selected": a.selected,
            "approval": a.approval, "status": a.status, "path": a.file_path,
            "exists": resolve(a.file_path).exists(), "duration": a.duration,
            "width": a.width, "height": a.height, "fps": a.fps,
        }
        for a in rows
    ]


def _asset(session: Session, project_id: str, asset_id: str) -> VideoAsset:
    asset = session.get(VideoAsset, asset_id)
    if asset is None or asset.project_id != project_id:
        raise NotFoundError("clip not found in this project")
    return asset


def select_take(session: Session, project_id: str, asset_id: str) -> VideoAsset:
    try:
        return ClipManager(session).select_take(_asset(session, project_id, asset_id))
    except ClipImportError as exc:
        raise ValidationError(str(exc)) from exc


def approve_take(session: Session, project_id: str, asset_id: str) -> VideoAsset:
    asset = _asset(session, project_id, asset_id)
    asset.approval = ApprovalState.APPROVED.value
    session.add(asset)
    session.flush()
    return asset


def reject_take(session: Session, project_id: str, asset_id: str) -> VideoAsset:
    asset = _asset(session, project_id, asset_id)
    if asset.selected:
        raise ValidationError("deselect this take before rejecting it")
    asset.approval = ApprovalState.REJECTED.value
    session.add(asset)
    session.flush()
    return asset


def delete_take(session: Session, project_id: str, asset_id: str, confirm: bool = False) -> dict:
    if not confirm:
        raise ValidationError("deleting a clip take requires confirm=true")
    asset = _asset(session, project_id, asset_id)
    if asset.approval == ApprovalState.APPROVED.value:
        raise ValidationError("approved takes cannot be deleted; reject it first")
    session.delete(asset)
    session.flush()
    return {"deleted": asset_id}
