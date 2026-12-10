"""Real system health information for the dashboard and settings page."""
from __future__ import annotations

import platform
import shutil
import socket
import subprocess
from pathlib import Path

from sqlmodel import Session, select

from ..config import ASSETS_DIR, FONTS_DIR, PROJECTS_DIR, STORAGE_DIR, settings
from ..db import engine
from ..providers.llm.base import get_llm
from ..providers.tts.base import get_tts


def _check(name: str, ok: bool, detail: str, group: str = "system") -> dict:
    return {"name": name, "ok": bool(ok), "detail": str(detail), "group": group}


def _binary_version(binary: str, args: list[str]) -> str:
    try:
        result = subprocess.run(
            [binary, *args], capture_output=True, text=True, timeout=8,
            shell=False, check=False,  # argument array only — never shell interpolation
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return f"unavailable ({exc})"
    first = (result.stdout or result.stderr).strip().splitlines()
    return first[0][:120] if first and result.returncode == 0 else f"unavailable (exit {result.returncode})"


def _disk() -> dict:
    usage = shutil.disk_usage(PROJECTS_DIR)
    return {
        "free_gb": round(usage.free / (1024 ** 3), 2),
        "total_gb": round(usage.total / (1024 ** 3), 2),
        "path": str(PROJECTS_DIR),
    }


def _network() -> dict:
    try:
        with socket.create_connection(("1.1.1.1", 53), timeout=1.5):
            return _check("Network", True, "outbound connection available", "network")
    except OSError:
        return _check("Network", False, "no outbound connection (offline mode still works)", "network")


def health(session: Session) -> dict:
    checks: list[dict] = []
    checks.append(_check("Python", True, platform.python_version()))
    ffmpeg = _binary_version(settings.ffmpeg, ["-version"])
    ffprobe = _binary_version(settings.ffprobe, ["-version"])
    checks.append(_check("FFmpeg", "unavailable" not in ffmpeg, ffmpeg, "render"))
    checks.append(_check("FFprobe", "unavailable" not in ffprobe, ffprobe, "render"))
    try:
        session.exec(select(1)).first()  # type: ignore[arg-type]
        db_ok, db_detail = True, f"{engine.url.get_backend_name()} (reachable)"
    except Exception as exc:  # noqa: BLE001
        db_ok, db_detail = False, f"database error: {exc}"
    checks.append(_check("Database", db_ok, db_detail, "database"))
    disk = _disk()
    checks.append(_check("Disk space", disk["free_gb"] > 1, f"{disk['free_gb']} GB free of {disk['total_gb']} GB", "storage"))
    font = FONTS_DIR / "NotoSansBengali-Regular.ttf"
    checks.append(_check("Bengali font", font.exists(), font.name if font.exists() else "bundled font missing", "assets"))
    llm = get_llm()
    checks.append(_check("LLM provider", llm is not None, llm.name if llm else "offline composer (no API key)", "providers"))
    tts = get_tts()
    checks.append(_check("TTS provider", tts is not None, tts.name if tts else "not configured", "providers"))
    checks.append(_check("Flow video", True, "manual/human-assisted mode (no automation)", "providers"))
    checks.append(_network())
    storage_bytes = sum(p.stat().st_size for p in PROJECTS_DIR.rglob("*") if p.is_file()) if PROJECTS_DIR.exists() else 0
    return {
        "checks": checks,
        "healthy": all(c["ok"] for c in checks if c["group"] != "network"),
        "storage_bytes": storage_bytes,
        "storage_dir": str(STORAGE_DIR),
        "assets_dir": str(ASSETS_DIR),
    }
