"""Database engine and session helpers."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlmodel import Session, SQLModel, create_engine, select

from .config import settings
from . import models  # noqa: F401  (register tables)

engine = create_engine(
    settings.db_url,
    echo=False,
    connect_args={"check_same_thread": False} if settings.db_url.startswith("sqlite") else {},
)


@event.listens_for(Engine, "connect")
def _sqlite_pragmas(dbapi_connection, _record):  # pragma: no cover - driver level
    if settings.db_url.startswith("sqlite"):
        cur = dbapi_connection.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()


def init_db() -> None:
    SQLModel.metadata.create_all(engine)
    _seed_provider_settings()


def _seed_provider_settings() -> None:
    defaults = [
        ("offline_llm", {"engine": "deterministic_template", "note": "Works with no network or API key"}),
        ("gemini", {"model": settings.gemini_model}),
        ("google_flow", {"mode": "assisted", "note": "Browser workflow, no public API used"}),
        ("veo", {"mode": "api", "note": "Requires official Vertex/Gemini API access"}),
        ("edge_tts", {"voices": [settings.tts_voice_male, settings.tts_voice_female]}),
    ]
    with Session(engine, expire_on_commit=False) as session:
        for name, cfg in defaults:
            existing = session.exec(select(models.ProviderSettings).where(models.ProviderSettings.provider == name)).first()
            if existing is None:
                session.add(models.ProviderSettings(provider=name, config_json=cfg))
        session.commit()


@contextmanager
def get_session() -> Iterator[Session]:
    # expire_on_commit=False keeps loaded rows usable after the session closes,
    # which the UI relies on heavily (cards render from closed sessions).
    session = Session(engine, expire_on_commit=False)
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def session() -> Session:
    """Bare session for code that manages its own transaction."""
    return Session(engine, expire_on_commit=False)
