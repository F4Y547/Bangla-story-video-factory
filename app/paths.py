"""Filesystem layout for a production project.

Mirrors the asset structure described in PRD Module 07 while adding folders for
voice, subtitles, QC and Flow packages.
"""
from __future__ import annotations

import re
from pathlib import Path

from .config import ASSETS_DIR, PROJECTS_DIR, ROOT


def slugify(text: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9\u0980-\u09FF]+", "-", text.strip()).strip("-")
    return (cleaned or "project").lower()[:60]


class ProjectPaths:
    def __init__(self, project_id: str):
        self.root = PROJECTS_DIR / project_id
        self.project_json = self.root / "project.json"
        self.imports = self.root / "imports"
        self.scenes = self.root / "scenes"
        self.characters = self.root / "characters"
        self.environments = self.root / "environments"
        self.storyboard = self.root / "storyboard"
        self.audio = self.root / "audio"
        self.narration = self.audio / "narration"
        self.dialogue = self.audio / "dialogue"
        self.audio_final = self.audio / "final"
        self.music = self.audio / "music"
        self.sfx = self.audio / "sfx"
        self.subtitles = self.root / "subtitles"
        self.exports = self.root / "exports"
        self.qc = self.root / "qc"
        self.flow_package = self.root / "flow_package"
        self.logs = self.root / "logs"

    def ensure(self) -> "ProjectPaths":
        for p in (
            self.root, self.imports, self.scenes, self.characters, self.environments,
            self.storyboard, self.audio, self.narration, self.dialogue, self.audio_final,
            self.music, self.sfx, self.subtitles, self.exports, self.qc,
            self.flow_package, self.logs,
        ):
            p.mkdir(parents=True, exist_ok=True)
        return self

    def shot_dir(self, scene_key: str, shot_key: str) -> Path:
        d = self.scenes / scene_key / shot_key
        (d / "references").mkdir(parents=True, exist_ok=True)
        return d

    def character_dir(self, char_key: str) -> Path:
        d = self.characters / char_key
        (d / "references").mkdir(parents=True, exist_ok=True)
        return d

    def environment_dir(self, env_key: str) -> Path:
        d = self.environments / env_key
        (d / "references").mkdir(parents=True, exist_ok=True)
        return d

    def rel(self, path: Path | str) -> str:
        """Store paths relative to the projects root so the DB stays portable."""
        p = Path(path).resolve()
        try:
            return p.relative_to(PROJECTS_DIR.resolve()).as_posix()
        except ValueError:
            return p.as_posix()


class PathSafetyError(ValueError):
    """Raised when a stored path points outside the allowed project roots."""


def within(path: Path, root: Path) -> Path:
    """Resolve ``path`` and require it to stay inside ``root``."""
    resolved = path.resolve()
    try:
        resolved.relative_to(root.resolve())
    except ValueError as exc:
        raise PathSafetyError(f"path {resolved} escapes {root}") from exc
    return resolved


def resolve(rel_path: str) -> Path:
    """Resolve a stored path to a real file inside an allowed root.

    Project files are stored relative to PROJECTS_DIR; library audio is stored
    relative to the repository root (``assets/...``). Absolute paths are only
    accepted when they are inside one of those roots, so a poisoned database row
    cannot be used to read or delete another project's files.
    """
    if not rel_path:
        return Path()
    p = Path(rel_path)
    if p.is_absolute():
        for root in (PROJECTS_DIR, ASSETS_DIR):
            try:
                return within(p, root)
            except PathSafetyError:
                continue
        raise PathSafetyError(f"absolute path outside projects/assets is not allowed: {p}")
    candidate = within(PROJECTS_DIR / p, PROJECTS_DIR)
    if candidate.exists():
        return candidate
    # Library assets are stored as "assets/music/...".
    asset_candidate = within(ROOT / p, ROOT)
    if asset_candidate.exists():
        return asset_candidate
    return candidate
