"""Application entry point: FastAPI + REST routes + NiceGUI studio."""
from __future__ import annotations

import logging
from pathlib import Path

from nicegui import app, ui

from .api.routes import router as api_router
from .config import ASSETS_DIR, FONTS_DIR, PROJECTS_DIR, settings
from .db import init_db
from .pipeline.job_manager import get_job_manager
from .ui.pages import register_pages

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(PROJECTS_DIR.parent / "storage" / "factory.log", encoding="utf-8"),
    ],
)
log = logging.getLogger("bsvf")

init_db()

# Project assets (clips, audio, subtitles, packages) are served read-only so the
# UI can preview and download real files.
app.add_static_files("/media", str(PROJECTS_DIR))
app.add_static_files("/assets", str(ASSETS_DIR))
app.include_router(api_router)

register_pages()


@app.on_startup
def _startup() -> None:
    interrupted = get_job_manager().recover_interrupted()
    if interrupted:
        log.warning("marked %s interrupted job(s) as failed", interrupted)
    log.info("Bangla Story Video Factory ready on http://%s:%s", settings.host, settings.port)


@app.on_shutdown
def _shutdown() -> None:
    get_job_manager().shutdown()


def main() -> None:
    ui.run(
        host=settings.host,
        port=settings.port,
        title="Bangla Story Video Factory",
        favicon="🎬",
        reload=False,
        show=False,
        language="en-US",
        uvicorn_logging_level="warning",
    )


if __name__ in {"__main__", "__mp_main__"}:
    main()
