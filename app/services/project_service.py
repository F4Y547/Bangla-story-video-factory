"""Project library: CRUD, search, duplicate, archive, backup and restore."""
from __future__ import annotations

import json
import logging
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlmodel import Session, select

from ..config import PROJECTS_DIR, STORAGE_DIR
from ..models import Project, utcnow
from ..paths import ProjectPaths, slugify
from .errors import ConflictError, NotFoundError, ValidationError

log = logging.getLogger(__name__)

BACKUP_DIR = STORAGE_DIR / "backups"
VALID_SORT = {"created_at", "updated_at", "title", "status"}


def _orm_models() -> dict[str, type]:
    """table name -> SQLModel class, from the single models module."""
    from sqlmodel import SQLModel
    from .. import models as all_models
    return {
        obj.__tablename__: obj
        for obj in vars(all_models).values()
        if isinstance(obj, type) and issubclass(obj, SQLModel)
        and getattr(obj, "__tablename__", None)
    }


def _project(session: Session, project_id: str) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise NotFoundError("project not found")
    return project


def _safe_root(project_id: str) -> Path:
    """Reject any id that could escape the projects directory."""
    if not project_id or not all(c.isalnum() or c in "-_" for c in project_id):
        raise ValidationError("invalid project id")
    root = (PROJECTS_DIR / project_id).resolve()
    try:
        root.relative_to(PROJECTS_DIR.resolve())
    except ValueError as exc:
        raise ValidationError("project path escapes the projects directory") from exc
    return root


def create(
    session: Session,
    title: str = "",
    idea: str = "",
    genre: str = "folk_comedy",
    target_minutes: int = 4,
    export_profile: str = "youtube_1080p",
    num_characters: int = 3,
    description: str = "",
    **extra: object,
) -> Project:
    if not (1 <= target_minutes <= 15):
        raise ValidationError("target_minutes must be between 1 and 15")
    if not (2 <= num_characters <= 8):
        raise ValidationError("num_characters must be between 2 and 8")
    project = Project(
        title=(title or "").strip(),
        slug=slugify(title or idea or "project"),
        idea=(idea or "").strip(),
        description=(description or "").strip(),
        genre=genre,
        target_minutes=target_minutes,
        export_profile=export_profile,
        settings_json={"num_characters": num_characters, **extra},
    )
    session.add(project)
    session.flush()
    ProjectPaths(project.id).ensure()
    return project


def get(session: Session, project_id: str) -> Project:
    return _project(session, project_id)


def list_projects(
    session: Session,
    search: str = "",
    status: str = "",
    sort: str = "updated_at",
    descending: bool = True,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    if sort not in VALID_SORT:
        raise ValidationError(f"sort must be one of {', '.join(sorted(VALID_SORT))}")
    query = select(Project)
    if search:
        pattern = f"%{search.strip()}%"
        query = query.where(
            (Project.title.ilike(pattern)) | (Project.idea.ilike(pattern)) | (Project.slug.ilike(pattern))
        )
    if status:
        query = query.where(Project.status == status)
    column = getattr(Project, sort)
    query = query.order_by(column.desc() if descending else column.asc())
    total = len(session.exec(query).all())
    rows = session.exec(query.offset(max(0, offset)).limit(min(200, max(1, limit)))).all()
    return {"total": total, "items": [_summary(p) for p in rows]}


def _summary(project: Project) -> dict:
    return {
        "id": project.id, "title": project.title, "slug": project.slug,
        "status": project.status, "stage": project.current_stage,
        "genre": project.genre, "created_at": project.created_at.isoformat(),
        "updated_at": project.updated_at.isoformat(),
    }


def update(session: Session, project_id: str, changes: dict) -> Project:
    project = _project(session, project_id)
    for key in ("title", "idea", "description", "genre", "language", "audience",
                "export_profile", "status", "current_stage"):
        if key in changes and changes[key] is not None:
            setattr(project, key, str(changes[key]))
    if "target_minutes" in changes:
        value = int(changes["target_minutes"])
        if not 1 <= value <= 15:
            raise ValidationError("target_minutes must be between 1 and 15")
        project.target_minutes = value
    if "title" in changes:
        project.slug = slugify(str(changes["title"] or project.idea or "project"))
    settings = dict(project.settings_json or {})
    settings.update({k: v for k, v in changes.items() if k not in {"title", "idea", "description"}})
    project.settings_json = settings
    project.updated_at = utcnow()
    session.add(project)
    session.flush()
    return project


def rename(session: Session, project_id: str, title: str) -> Project:
    if not title.strip():
        raise ValidationError("project title cannot be empty")
    return update(session, project_id, {"title": title.strip()})


def archive(session: Session, project_id: str) -> Project:
    return update(session, project_id, {"status": "ARCHIVED"})


def unarchive(session: Session, project_id: str) -> Project:
    return update(session, project_id, {"status": "PENDING"})


# Tables related to a project; order matters only for readability.
# Reverse dependency order: children before parents, so foreign keys stay valid.
_CHILD_TABLES = (
    "character_assets", "storyboard_panels", "prompts", "generation_jobs",
    "video_assets", "audio_assets", "subtitles", "timelines", "render_jobs",
    "quality_reports", "pipeline_checkpoints", "shots", "scenes", "characters",
    "environments", "scripts", "stories",
)


def delete(session: Session, project_id: str, confirm: bool = False, delete_files: bool = True) -> dict:
    if not confirm:
        raise ValidationError("deleting a project requires confirm=true")
    project = _project(session, project_id)
    # Use SQLModel metadata to avoid importing every model here.
    from sqlmodel import SQLModel
    for table in _CHILD_TABLES:
        model = SQLModel.metadata.tables[table]
        session.execute(model.delete().where(model.c.project_id == project_id))
    session.delete(project)
    session.flush()
    root = _safe_root(project_id)
    if delete_files and root.exists():
        shutil.rmtree(root)
    return {"deleted": project_id}


def duplicate(session: Session, project_id: str, title: str = "") -> Project:
    source = _project(session, project_id)
    clone = create(
        session,
        title=title or f"{source.title} (copy)",
        idea=source.idea, genre=source.genre,
        target_minutes=source.target_minutes,
        export_profile=source.export_profile,
        num_characters=int((source.settings_json or {}).get("num_characters", 3)),
        description=source.description,
    )
    src_root = _safe_root(source.id)
    dst_root = _safe_root(clone.id)
    if src_root.exists():
        shutil.copytree(src_root, dst_root, dirs_exist_ok=True)
    clone.description = f"Duplicated from {source.id}"
    session.add(clone)
    session.flush()
    return clone


def backup(session: Session, project_id: str) -> Path:
    project = _project(session, project_id)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    documents: dict[str, list[dict]] = {}
    for model in _orm_models().values():
        if not hasattr(model, "project_id"):
            continue
        rows = session.exec(select(model).where(model.project_id == project_id)).all()
        documents[model.__tablename__] = [r.model_dump(mode="json") for r in rows]
    manifest = {
        "format": "bsvf-project-backup-v1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "project": project.model_dump(mode="json"),
        "documents": documents,
    }
    stamp = utcnow().strftime("%Y%m%d-%H%M%S")
    dest = BACKUP_DIR / f"{project_id}-{stamp}.zip"
    root = _safe_root(project_id)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("project.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        if root.exists():
            for file in root.rglob("*"):
                if file.is_file():
                    zf.write(file, "files/" + file.relative_to(root).as_posix())
    return dest


def restore(session: Session, backup_path: Path, title: str = "") -> Project:
    src = Path(backup_path)
    if not src.exists() or src.suffix.lower() != ".zip":
        raise ValidationError("backup must be an existing .zip file")
    try:
        src.resolve().relative_to(BACKUP_DIR.resolve())
    except ValueError as exc:
        raise ValidationError("backup must be inside the configured backups directory") from exc
    with zipfile.ZipFile(src) as zf:
        try:
            manifest = json.loads(zf.read("project.json"))
        except (KeyError, json.JSONDecodeError) as exc:
            raise ValidationError("backup is missing a valid project.json") from exc
        if manifest.get("format") != "bsvf-project-backup-v1":
            raise ValidationError("unsupported backup format")
        data = manifest.get("project", {})
        clone = create(
            session,
            title=title or f"{data.get('title', 'Restored')} (restored)",
            idea=data.get("idea", ""), genre=data.get("genre", "folk_comedy"),
            target_minutes=int(data.get("target_minutes", 4)),
            export_profile=data.get("export_profile", "youtube_1080p"),
        )
        orm_registry = _orm_models()
        id_map: dict[str, str] = {}
        documents = manifest.get("documents", {})
        # Restore rows in dependency order using the model table registry.
        for table in (
            "stories", "scripts", "characters", "environments", "scenes", "shots",
            "character_assets", "storyboard_panels", "prompts", "generation_jobs",
            "video_assets", "audio_assets", "subtitles", "timelines", "render_jobs",
            "quality_reports", "pipeline_checkpoints",
        ):
            orm = orm_registry.get(table)
            if orm is None or table not in documents:
                continue
            for raw in documents[table]:
                old_id = raw.get("id")
                payload = dict(raw)
                payload.pop("id", None)
                payload["project_id"] = clone.id
                for field, value in list(payload.items()):
                    if field.endswith("_id") and value and value != clone.id and value in id_map:
                        payload[field] = id_map[value]
                row = orm.model_validate(payload)
                session.add(row)
                session.flush()
                if old_id:
                    id_map[old_id] = row.id
        dst_root = _safe_root(clone.id)
        for name in zf.namelist():
            if not name.startswith("files/") or name.endswith("/"):
                continue
            relative = Path(name[len("files/"):])
            if ".." in relative.parts or relative.is_absolute():
                continue
            target = dst_root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(name))
    clone.description = f"Restored from {src.name}"
    session.add(clone)
    session.flush()
    return clone


def list_backups() -> list[dict]:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    return [
        {"name": p.name, "size_bytes": p.stat().st_size,
         "created_at": datetime.fromtimestamp(p.stat().st_ctime, timezone.utc).isoformat()}
        for p in sorted(BACKUP_DIR.glob("*.zip"), reverse=True)
    ]
