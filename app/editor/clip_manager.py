"""Clip import, validation and shot matching.

Flow clips arrive as downloaded files. The importer maps each file to a shot by
its filename convention (SCENE_001_SHOT_002_take1.mp4) and falls back to manual
assignment. Every imported file is probed before it is accepted, so a broken or
audio-only file can never enter the timeline.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
from pathlib import Path
from typing import Optional

from sqlmodel import Session, select

from ..editor.media import MediaError, MediaInfo, probe
from ..models import ApprovalState, Project, Shot, VideoAsset, utcnow
from ..paths import ProjectPaths

log = logging.getLogger(__name__)

ALLOWED_SUFFIXES = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}
MAX_FILE_BYTES = 500 * 1024 * 1024  # 500 MB per clip
MIN_FPS, MAX_FPS = 12.0, 120.0
SHOT_PATTERN = re.compile(r"(SCENE_\d{3}_SHOT_\d{3})", re.IGNORECASE)
TAKE_PATTERN = re.compile(r"(?:take|v|_t)[_\-]?(\d{1,3})", re.IGNORECASE)


class ClipImportError(RuntimeError):
    pass


def guess_shot_key(filename: str) -> Optional[str]:
    match = SHOT_PATTERN.search(filename)
    return match.group(1).upper() if match else None


def guess_take(filename: str) -> int:
    match = TAKE_PATTERN.search(Path(filename).stem)
    if match:
        try:
            return max(1, int(match.group(1)))
        except ValueError:
            return 1
    return 1


def validate_file(path: Path) -> MediaInfo:
    if path.suffix.lower() not in ALLOWED_SUFFIXES:
        raise ClipImportError(f"{path.name}: unsupported container {path.suffix}")
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ClipImportError(f"{path.name}: file larger than {MAX_FILE_BYTES // (1024*1024)} MB")
    if path.stat().st_size < 4096:
        raise ClipImportError(f"{path.name}: file is empty or truncated")
    try:
        info = probe(path)
    except MediaError as exc:
        raise ClipImportError(f"{path.name}: {exc}") from exc
    if not info.has_video:
        raise ClipImportError(f"{path.name}: no video stream")
    if info.duration < 0.4:
        raise ClipImportError(f"{path.name}: duration {info.duration:.2f}s is too short")
    if info.width < 320 or info.height < 240:
        raise ClipImportError(f"{path.name}: resolution {info.width}x{info.height} is too low")
    if info.fps and not (MIN_FPS <= info.fps <= MAX_FPS):
        raise ClipImportError(f"{path.name}: unexpected frame rate {info.fps:.2f} fps")
    from .media import verify_decodable
    if not verify_decodable(path):
        raise ClipImportError(f"{path.name}: video stream failed decode check")
    return info


class ClipManager:
    def __init__(self, session: Session):
        self.session = session

    # ------------------------------------------------------------------
    def import_clip(
        self,
        project: Project,
        source_file: Path,
        shot_key: Optional[str] = None,
        source: str = "flow_import",
        take: Optional[int] = None,
        copy: bool = True,
    ) -> VideoAsset:
        source_file = Path(source_file)
        if not source_file.exists():
            raise ClipImportError(f"file not found: {source_file}")

        info = validate_file(source_file)
        key = (shot_key or guess_shot_key(source_file.name) or "").upper()
        if not key:
            raise ClipImportError(
                f"{source_file.name}: cannot determine the shot. Rename it to include "
                f"SCENE_001_SHOT_001 or assign it manually."
            )
        shot = self.session.exec(
            select(Shot).where(Shot.project_id == project.id, Shot.shot_key == key)
        ).first()
        if shot is None:
            raise ClipImportError(f"{key}: no such shot in this project")

        paths = ProjectPaths(project.id).ensure()
        scene_key = key.split("_SHOT_")[0]
        target_dir = paths.shot_dir(scene_key, key)

        existing = self.session.exec(
            select(VideoAsset).where(VideoAsset.project_id == project.id, VideoAsset.shot_key == key)
        ).all()
        requested_take = take or guess_take(source_file.name)
        if any(a.take == requested_take for a in existing):
            if take is None:
                # Filename hint collides: create a fresh take rather than overwrite.
                requested_take = max([a.take for a in existing] + [0]) + 1
            else:
                raise ClipImportError(
                    f"{key}: take {requested_take} already exists; choose another take number"
                )
        take_no = requested_take
        dest = target_dir / f"take_{take_no:03d}{source_file.suffix.lower()}"
        if copy:
            if source_file.resolve() != dest.resolve():
                shutil.copy2(source_file, dest)
        else:
            dest = source_file

        asset = VideoAsset(
            project_id=project.id,
            scene_id=shot.scene_id,
            shot_id=shot.id,
            shot_key=key,
            take=take_no,
            file_path=paths.rel(dest),
            source=source,
            provider="google_flow" if source == "flow_import" else source,
            duration=round(info.duration, 3),
            width=info.width,
            height=info.height,
            fps=info.fps,
            has_audio=info.has_audio,
            status="VALIDATED",
            approval=ApprovalState.PENDING.value,
            selected=False,
            metadata_json={
                "original_name": source_file.name,
                "vcodec": info.vcodec,
                "acodec": info.acodec,
                "size_bytes": info.size_bytes,
                "imported_at": utcnow().isoformat(),
            },
        )
        self.session.add(asset)
        self.session.flush()

        meta_path = target_dir / "generation_metadata.json"
        meta = []
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                meta = []
        meta.append(
            {
                "take": take_no,
                "file": dest.name,
                "source": source,
                "duration": asset.duration,
                "resolution": f"{info.width}x{info.height}",
                "fps": info.fps,
                "has_audio": info.has_audio,
                "original_name": source_file.name,
            }
        )
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

        # First take becomes the selected take automatically.
        if len(existing) == 0:
            self.select_take(asset)
        return asset

    def import_folder(self, project: Project, folder: Path, source: str = "flow_import") -> dict:
        folder = Path(folder)
        if not folder.is_dir():
            raise ClipImportError(f"not a folder: {folder}")
        imported, failed = [], []
        for file in sorted(folder.iterdir()):
            if not file.is_file() or file.suffix.lower() not in ALLOWED_SUFFIXES:
                continue
            try:
                asset = self.import_clip(project, file, source=source)
                imported.append(asset.shot_key)
            except ClipImportError as exc:
                failed.append(str(exc))
        return {"imported": imported, "failed": failed}

    def select_take(self, asset: VideoAsset) -> VideoAsset:
        if asset.approval == ApprovalState.REJECTED.value:
            raise ClipImportError("rejected takes cannot be selected; approve it first")
        others = self.session.exec(
            select(VideoAsset).where(
                VideoAsset.project_id == asset.project_id,
                VideoAsset.shot_key == asset.shot_key,
            )
        ).all()
        for other in others:
            other.selected = other.id == asset.id
            self.session.add(other)
        asset.approval = ApprovalState.APPROVED.value
        self.session.add(asset)
        self.session.flush()
        return asset

    def approved_clip(self, project_id: str, shot_key: str) -> Optional[VideoAsset]:
        return self.session.exec(
            select(VideoAsset)
            .where(
                VideoAsset.project_id == project_id,
                VideoAsset.shot_key == shot_key,
                VideoAsset.selected == True,  # noqa: E712
            )
            .order_by(VideoAsset.take.desc())
        ).first()

    def clip_coverage(self, project: Project) -> dict:
        shots = self.session.exec(
            select(Shot).where(Shot.project_id == project.id).order_by(Shot.shot_key)
        ).all()
        have, missing = [], []
        for shot in shots:
            if self.approved_clip(project.id, shot.shot_key):
                have.append(shot.shot_key)
            else:
                missing.append(shot.shot_key)
        return {"total": len(shots), "have": len(have), "missing": missing}
