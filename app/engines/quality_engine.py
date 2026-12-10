"""Quality control.

Every check returns a record with a severity. Critical failures block the
"production ready" flag; warnings are advisory. Character consistency scoring is
deliberately not claimed here - see the notes in the report.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from sqlmodel import Session, select

from ..config import EXPORT_PROFILES
from ..editor.media import MediaError, detect_black, detect_freeze, measure_volume, probe
from ..models import AudioAsset, Project, QualityReport, Shot, Subtitle, VideoAsset
from ..paths import resolve

log = logging.getLogger(__name__)

CRITICAL = "critical"
MAJOR = "major"
MINOR = "minor"


class QualityEngine:
    def __init__(self, session: Session):
        self.session = session
        self.passed: list[dict] = []
        self.failed: list[dict] = []
        self.warnings: list[dict] = []

    # ------------------------------------------------------------------
    def check(self, project: Project, render_path: Optional[Path] = None) -> QualityReport:
        self.passed, self.failed, self.warnings = [], [], []
        self._check_clip_coverage(project)
        self._check_clip_integrity(project)
        self._check_voice(project)
        self._check_subtitles(project)
        if render_path is not None and Path(render_path).exists():
            self._check_final_video(project, Path(render_path))
        else:
            self._record(False, "final video", "no rendered output to inspect", MAJOR, "render")

        report = QualityReport(
            project_id=project.id,
            passed=self.passed,
            failed=self.failed,
            warnings=self.warnings,
            needs_review=bool(self.failed) or len(self.warnings) > 0,
            production_ready=not any(f["severity"] == CRITICAL for f in self.failed),
        )
        self.session.add(report)
        self.session.flush()
        return report

    # ------------------------------------------------------------------
    def _record(self, ok: bool, name: str, detail: str, severity: str = MAJOR, group: str = "") -> None:
        entry = {"check": name, "detail": detail, "severity": severity, "group": group}
        if ok:
            self.passed.append(entry)
        elif severity == CRITICAL:
            self.failed.append(entry)
        else:
            self.warnings.append(entry)

    def _check_clip_coverage(self, project: Project) -> None:
        shots = self.session.exec(select(Shot).where(Shot.project_id == project.id)).all()
        if not shots:
            self._record(False, "shots exist", "no shots in project", CRITICAL, "story")
            return
        missing = []
        for shot in shots:
            asset = self.session.exec(
                select(VideoAsset).where(
                    VideoAsset.project_id == project.id,
                    VideoAsset.shot_key == shot.shot_key,
                    VideoAsset.selected == True,  # noqa: E712
                )
            ).first()
            if asset is None or not resolve(asset.file_path).exists():
                missing.append(shot.shot_key)
        self._record(
            not missing,
            "clip coverage",
            f"{len(shots) - len(missing)}/{len(shots)} shots have an approved clip"
            + (f"; missing {', '.join(missing[:6])}" if missing else ""),
            CRITICAL,
            "video",
        )
        self._record(True, "shot count", f"{len(shots)} shots planned", MINOR, "story")

    def _check_clip_integrity(self, project: Project) -> None:
        assets = self.session.exec(
            select(VideoAsset).where(
                VideoAsset.project_id == project.id, VideoAsset.selected == True  # noqa: E712
            )
        ).all()
        broken = []
        for asset in assets:
            path = resolve(asset.file_path)
            try:
                info = probe(path)
                if info.duration < 0.4 or not info.has_video:
                    broken.append(asset.shot_key)
            except MediaError:
                broken.append(asset.shot_key)
        self._record(
            not broken,
            "clip integrity",
            "all selected clips decode correctly" if not broken else f"corrupt clips: {broken}",
            CRITICAL,
            "video",
        )

    def _check_voice(self, project: Project) -> None:
        audio = self.session.exec(
            select(AudioAsset).where(AudioAsset.project_id == project.id).order_by(AudioAsset.start_time)
        ).all()
        if not audio:
            self._record(False, "voice track", "no narration or dialogue audio", CRITICAL, "audio")
            self._record(False, "voice assignment", "no dialogue audio to assign", MAJOR, "audio")
            return
        self._record(True, "voice track", f"{len(audio)} voiced lines", MINOR, "audio")

        empty = [a for a in audio if a.duration < 0.25]
        self._record(not empty, "voice durations", "every line has measurable audio" if not empty else f"{len(empty)} suspiciously short lines", MAJOR, "audio")

        # Real voice-assignment check: every dialogue speaker must exist as a
        # project character and keep one consistent voice across the whole film.
        from ..models import Character
        characters = {
            c.char_key: c for c in self.session.exec(
                select(Character).where(Character.project_id == project.id)
            ).all()
        }
        speakers = {a.speaker for a in audio if a.kind == "dialogue" and a.speaker}
        unknown = sorted(speakers - set(characters))
        self._record(
            not unknown,
            "voice assignment",
            f"{len(speakers)} speaker(s) mapped to characters"
            if not unknown else f"dialogue speakers without a character: {', '.join(unknown)}",
            MAJOR,
            "audio",
        )
        by_speaker: dict[str, set[str]] = {}
        for a in audio:
            if a.kind == "dialogue" and a.speaker and a.voice:
                by_speaker.setdefault(a.speaker, set()).add(a.voice)
        drifting = {s: sorted(v) for s, v in by_speaker.items() if len(v) > 1}
        self._record(
            not drifting,
            "voice continuity",
            "each character keeps one voice" if not drifting else f"voice changed for: {drifting}",
            MAJOR,
            "audio",
        )

        # overlap check: two lines starting closer than 0.1s would be unintelligible
        overlaps = 0
        for prev, cur in zip(audio, audio[1:]):
            if prev.start_time + prev.duration - 0.05 > cur.start_time:
                overlaps += 1
        self._record(overlaps == 0, "voice overlaps", "no overlapping speech" if overlaps == 0 else f"{overlaps} overlapping lines", MAJOR, "audio")

    def _check_subtitles(self, project: Project) -> None:
        sub = self.session.exec(
            select(Subtitle).where(Subtitle.project_id == project.id).order_by(Subtitle.created_at.desc())
        ).first()
        if sub is None:
            self._record(False, "subtitles", "no subtitle file generated", CRITICAL, "subtitles")
            return
        segs = sub.segments_json or []
        self._record(bool(segs), "subtitles", f"{len(segs)} subtitle segments", CRITICAL, "subtitles")
        voiced = self.session.exec(
            select(AudioAsset).where(
                AudioAsset.project_id == project.id,
                AudioAsset.kind.in_(("narration", "dialogue")),
            )
        ).all()
        # Coverage is a time question, not a counting question: consecutive lines
        # are deliberately merged into one on-screen segment, so comparing
        # len(segments) to len(lines) flags correct output as broken. What actually
        # matters is that no line of speech plays without a subtitle under it.
        uncovered = []
        for asset in voiced:
            start = asset.start_time
            end = start + max(asset.duration, 0.05)
            if not any(s.get("start", 0.0) < end and s.get("end", 0.0) > start for s in segs):
                uncovered.append(asset)
        if not voiced:
            self._record(False, "subtitle coverage", "no voiced lines to cover", MINOR, "subtitles")
        else:
            self._record(
                not uncovered,
                "subtitle coverage",
                (
                    f"{len(segs)} segments cover all {len(voiced)} voiced lines"
                    if not uncovered
                    else f"{len(uncovered)} of {len(voiced)} voiced lines have no subtitle on screen"
                ),
                MAJOR,
                "subtitles",
            )
        bad = [s for s in segs if s.get("end", 0) <= s.get("start", 0)]
        self._record(not bad, "subtitle timing", "all segments have positive duration" if not bad else f"{len(bad)} invalid segments", CRITICAL, "subtitles")
        ordered = sorted(segs, key=lambda s: float(s.get("start", 0)))
        overlaps = [
            (a.get("index"), b.get("index"))
            for a, b in zip(ordered, ordered[1:])
            if float(a.get("end", 0)) > float(b.get("start", 0)) + 0.001
        ]
        self._record(
            not overlaps,
            "subtitle overlaps",
            "no overlapping subtitle segments" if not overlaps else f"{len(overlaps)} overlapping pairs: {overlaps[:4]}",
            MAJOR,
            "subtitles",
        )
        max_end = max((float(s.get("end", 0)) for s in segs), default=0.0)
        out_of_range = [s.get("index") for s in segs if float(s.get("start", 0)) < 0 or float(s.get("end", 0)) > max_end + 1]
        self._record(
            not out_of_range,
            "subtitle bounds",
            "all segments within the subtitle timeline" if not out_of_range else f"out-of-range segments: {out_of_range[:6]}",
            MINOR,
            "subtitles",
        )
        empty = [s.get("index") for s in segs if not str(s.get("text", "")).strip()]
        self._record(
            not empty,
            "subtitle text",
            "no empty subtitle lines" if not empty else f"empty lines: {empty[:6]}",
            MAJOR,
            "subtitles",
        )

    def _check_final_video(self, project: Project, path: Path) -> None:
        try:
            info = probe(path)
        except MediaError as exc:
            self._record(False, "final video", f"cannot probe output: {exc}", CRITICAL, "render")
            return

        spec = EXPORT_PROFILES.get(project.export_profile, EXPORT_PROFILES["youtube_1080p"])
        self._record(info.has_video, "video stream", f"{info.vcodec} {info.width}x{info.height} @ {info.fps}fps", CRITICAL, "render")
        self._record(info.has_audio, "audio stream", f"{info.acodec} present" if info.has_audio else "no audio stream", CRITICAL, "render")
        self._record(
            (info.width, info.height) == (spec["width"], spec["height"]),
            "resolution",
            f"{info.width}x{info.height} (target {spec['width']}x{spec['height']})",
            CRITICAL,
            "render",
        )
        self._record(info.duration > 5, "duration", f"{info.duration:.2f}s", MAJOR, "render")

        shots_total = len(
            self.session.exec(select(Shot).where(Shot.project_id == project.id)).all()
        )
        expected = sum(
            float(s.duration_seconds or 0)
            for s in self.session.exec(select(Shot).where(Shot.project_id == project.id)).all()
        )
        drift = abs(info.duration - expected)
        self._record(
            drift <= max(2.0, expected * 0.04),
            "timeline sync",
            f"output {info.duration:.2f}s vs timeline {expected:.2f}s ({shots_total} shots)",
            MAJOR,
            "render",
        )

        blacks = detect_black(path, min_duration=1.0)
        self._record(
            len(blacks) == 0,
            "black frames",
            "no black segments over 1s" if not blacks else f"{len(blacks)} black segments detected",
            MAJOR,
            "video",
        )
        freezes = detect_freeze(path, min_duration=max(3.0, info.duration * 0.25))
        self._record(
            len(freezes) == 0,
            "frozen frames",
            "no long frozen segments" if not freezes else f"{len(freezes)} freeze events",
            MINOR,
            "video",
        )

        vol = measure_volume(path)
        max_db = vol.get("max_db")
        self._record(
            max_db is not None and max_db < -0.1,
            "audio clipping",
            f"peak {max_db} dB" if max_db is not None else "could not measure audio level",
            MAJOR,
            "audio",
        )
        mean_db = vol.get("mean_db")
        self._record(
            mean_db is not None and -34 < mean_db < -8,
            "audio level",
            f"mean {mean_db} dB" if mean_db is not None else "could not measure mean level",
            MINOR,
            "audio",
        )

        # Advisory note required by the PRD: identity consistency is not guaranteed.
        self.warnings.append(
            {
                "check": "character consistency",
                "detail": "reference-based consistency is advisory only; identity is not guaranteed "
                          "frame by frame. Review flagged shots manually.",
                "severity": MINOR,
                "group": "characters",
            }
        )

    # ------------------------------------------------------------------
    @staticmethod
    def summary(report: QualityReport) -> dict:
        return {
            "passed": len(report.passed),
            "failed": len(report.failed),
            "warnings": len(report.warnings),
            "production_ready": report.production_ready,
            "needs_review": report.needs_review,
        }
