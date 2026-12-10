"""Test fixtures: an isolated database and project directory per test session."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Must be set before app.config is imported anywhere.
_TMP = Path(tempfile.mkdtemp(prefix="bsvf-tests-"))
os.environ["BSVF_DB_URL"] = f"sqlite:///{(_TMP / 'test.db').as_posix()}"
os.environ["BSVF_PROJECTS_DIR"] = str(_TMP / "projects")
os.environ["BSVF_STORAGE_DIR"] = str(_TMP / "storage")
os.environ["BSVF_ASSETS_DIR"] = str(_TMP / "assets")
os.environ["BSVF_TTS_PROVIDER"] = "none"
os.environ["BSVF_LLM_PROVIDER"] = "offline"

from app.config import settings  # noqa: E402
from app.db import get_session, init_db  # noqa: E402
from app.models import Project  # noqa: E402
from app.paths import ProjectPaths  # noqa: E402


def pytest_sessionstart(session):  # noqa: ARG001
    init_db()


def pytest_sessionfinish(session, exitstatus):  # noqa: ARG001
    shutil.rmtree(_TMP, ignore_errors=True)


@pytest.fixture()
def project() -> Project:
    with get_session() as session:
        row = Project(
            title="",
            slug="test",
            idea="এক গ্রামের বুদ্ধিমান ছেলে জমিদারকে হারায়",
            genre="folk_comedy",
            target_minutes=3,
            export_profile="preview_720p",
        )
        session.add(row)
        session.flush()
        ProjectPaths(row.id).ensure()
        return row


@pytest.fixture()
def with_script(project: Project):
    """A project with a generated story and script."""
    from app.pipeline.production import ProductionPipeline
    from app.schemas import StoryRequest

    with get_session() as session:
        p = session.get(Project, project.id)
        pipe = ProductionPipeline(session)
        pipe.stage_story(p, StoryRequest(idea=p.idea, genre="folk_comedy", target_minutes=3, num_characters=4))
        pipe.stage_script(p)
        return p.id


def make_clip(path: Path, seconds: float, size: str = "1280x720", colour: str = "0x24344d") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        settings.ffmpeg, "-hide_banner", "-y", "-loglevel", "error",
        "-f", "lavfi", "-i", f"color=c={colour}:s={size}:r=30:d={seconds}",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-pix_fmt", "yuv420p", "-an",
        str(path),
    ]
    subprocess.run(cmd, check=True)
    return path
