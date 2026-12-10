"""Timeline construction.

The timeline is built from the approved shot order and the measured shot
durations (which came from the voice track). It is persisted before rendering so
a failed render can be inspected and resumed.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from sqlmodel import Session, select

from ..config import EXPORT_PROFILES
from ..models import AudioAsset, Project, Shot, Subtitle, Timeline, VideoAsset
from ..paths import ProjectPaths, resolve


class TimelineError(RuntimeError):
    pass


@dataclass
class TimelineClip:
    shot_key: str
    path: Path
    start: float
    duration: float
    source_duration: float
    scene_key: str = ""
    transition: str = "cut"


@dataclass
class AudioEvent:
    path: Path
    start: float
    duration: float
    volume: float = 1.0
    kind: str = "sfx"
    label: str = ""


@dataclass
class TimelinePlan:
    project_id: str
    profile: str
    width: int
    height: int
    fps: int
    clips: list[TimelineClip] = field(default_factory=list)
    voice_track: Optional[Path] = None
    music: Optional[AudioEvent] = None
    sfx: list[AudioEvent] = field(default_factory=list)
    subtitle_ass: Optional[Path] = None
    total_duration: float = 0.0

    def to_dict(self) -> dict:
        return {
            "profile": self.profile,
            "resolution": f"{self.width}x{self.height}",
            "fps": self.fps,
            "total_duration": round(self.total_duration, 3),
            "clips": [
                {
                    "shot_key": c.shot_key,
                    "path": str(c.path),
                    "start": round(c.start, 3),
                    "duration": round(c.duration, 3),
                    "source_duration": round(c.source_duration, 3),
                    "transition": c.transition,
                }
                for c in self.clips
            ],
            "voice_track": str(self.voice_track) if self.voice_track else "",
            "music": (
                {"path": str(self.music.path), "volume": self.music.volume} if self.music else None
            ),
            "sfx_count": len(self.sfx),
            "subtitle_ass": str(self.subtitle_ass) if self.subtitle_ass else "",
        }


def build_plan(
    session: Session,
    project: Project,
    profile: str = "youtube_1080p",
    music_path: Optional[Path] = None,
    music_volume: float = 0.12,
    include_subtitles: bool = True,
    sfx_enabled: bool = True,
) -> TimelinePlan:
    if profile not in EXPORT_PROFILES:
        raise TimelineError(f"unknown export profile: {profile}")
    spec = EXPORT_PROFILES[profile]
    paths = ProjectPaths(project.id).ensure()

    shots = session.exec(
        select(Shot).where(Shot.project_id == project.id).order_by(Shot.shot_key)
    ).all()
    if not shots:
        raise TimelineError("this project has no shots; generate a script first")

    clips: list[TimelineClip] = []
    missing: list[str] = []
    cursor = 0.0
    for shot in shots:
        asset = session.exec(
            select(VideoAsset)
            .where(
                VideoAsset.project_id == project.id,
                VideoAsset.shot_key == shot.shot_key,
                VideoAsset.selected == True,  # noqa: E712
            )
            .order_by(VideoAsset.take.desc())
        ).first()
        if asset is None:
            missing.append(shot.shot_key)
            continue
        clip_path = resolve(asset.file_path)
        if not clip_path.exists():
            missing.append(shot.shot_key)
            continue
        duration = max(1.0, float(shot.duration_seconds or asset.duration or 3.0))
        clips.append(
            TimelineClip(
                shot_key=shot.shot_key,
                path=clip_path,
                start=round(cursor, 3),
                duration=round(duration, 3),
                source_duration=float(asset.duration or 0.0),
                scene_key=shot.shot_key.split("_SHOT_")[0],
                transition=(shot.data_json or {}).get("transition", "cut"),
            )
        )
        cursor += duration

    if missing:
        raise TimelineError(
            "cannot build a timeline: no approved clip for "
            + ", ".join(missing[:8])
            + (f" (+{len(missing) - 8} more)" if len(missing) > 8 else "")
        )

    plan = TimelinePlan(
        project_id=project.id,
        profile=profile,
        width=int(spec["width"]),
        height=int(spec["height"]),
        fps=int(spec["fps"]),
        clips=clips,
        total_duration=round(cursor, 3),
    )

    voice = paths.audio_final / "complete_voice_track.wav"
    if voice.exists():
        plan.voice_track = voice

    if music_path and Path(music_path).exists():
        plan.music = AudioEvent(
            path=Path(music_path).resolve(),
            start=0.0,
            duration=plan.total_duration,
            volume=music_volume,
            kind="music",
        )

    if include_subtitles:
        sub = session.exec(
            select(Subtitle).where(Subtitle.project_id == project.id).order_by(Subtitle.created_at.desc())
        ).first()
        if sub and sub.ass_path:
            ass = resolve(sub.ass_path)
            if ass.exists():
                plan.subtitle_ass = ass

    if sfx_enabled:
        plan.sfx = _collect_sfx(session, project, plan)

    return plan


def _collect_sfx(session: Session, project: Project, plan: TimelinePlan) -> list[AudioEvent]:
    """Match script sound-effect names against the local licensed library."""
    from ..config import SFX_DIR

    events: list[AudioEvent] = []
    library = {p.stem.lower(): p for p in SFX_DIR.glob("*") if p.is_file()}
    if not library:
        return events
    shots = {
        s.shot_key: s
        for s in session.exec(select(Shot).where(Shot.project_id == project.id)).all()
    }
    for clip in plan.clips:
        shot = shots.get(clip.shot_key)
        if not shot:
            continue
        names = (shot.data_json or {}).get("sound_effects", []) or []
        for name in names[:2]:
            key = str(name).lower().replace(" ", "_")
            path = library.get(key)
            if path:
                events.append(
                    AudioEvent(
                        path=path, start=clip.start, duration=clip.duration, volume=0.35,
                        kind="sfx", label=key,
                    )
                )
    return events


def persist(session: Session, project: Project, plan: TimelinePlan) -> Timeline:
    prior = session.exec(select(Timeline).where(Timeline.project_id == project.id)).all()
    row = Timeline(
        project_id=project.id,
        version=len(prior) + 1,
        duration=plan.total_duration,
        tracks_json={
            "video": len(plan.clips),
            "voice": bool(plan.voice_track),
            "music": bool(plan.music),
            "sfx": len(plan.sfx),
            "subtitles": bool(plan.subtitle_ass),
            "profile": plan.profile,
        },
        clips_json=plan.to_dict()["clips"],
    )
    session.add(row)
    session.flush()
    return row


def write_plan_snapshot(plan: TimelinePlan, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return path
