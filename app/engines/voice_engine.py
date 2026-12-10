"""Bengali voice production.

Produces one audio file per narration line and per dialogue line, measures the
real duration of each, and lays them out on an absolute timeline. The measured
timings are written back into the shot durations, which is what keeps subtitles,
clips and audio in sync later.

Nothing here estimates a duration that it could measure.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from sqlmodel import Session, select

from ..config import settings
from ..editor.media import MediaError, concat_wavs, run_ffmpeg, wav_duration, write_silence
from ..models import AudioAsset, Project, Scene, Script, Shot, utcnow
from ..paths import ProjectPaths
from ..providers.tts.base import TTSError, TTSSpec, get_tts
from ..schemas import ScriptDoc

log = logging.getLogger(__name__)

NARRATION_RATE = "-6%"
DIALOGUE_RATE = "+0%"
LEAD_IN = 0.35          # silence before narration starts inside a shot
LINE_GAP = 0.25         # gap between two spoken lines
TAIL_PAD = 0.45         # breathing room after the last line in a shot

_VOICE_KIND = {"male": "male", "female": "female", "child": "female"}


@dataclass
class VoiceSegment:
    shot_key: str
    kind: str
    speaker: str
    text_bn: str
    file_path: Path
    start: float
    end: float
    voice: str = ""

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


class VoiceEngine:
    def __init__(self, session: Session):
        self.session = session

    # ------------------------------------------------------------------
    def generate(
        self,
        project: Project,
        script: Script,
        progress=None,
        trim_silence: bool = True,
    ) -> dict:
        tts = get_tts()
        if tts is None:
            raise TTSError(
                "No TTS provider is configured. Install edge-tts and set BSVF_TTS_PROVIDER=edge, "
                "or configure a Google Cloud TTS provider adapter."
            )

        doc = ScriptDoc.model_validate(script.content_json)
        paths = ProjectPaths(project.id).ensure()
        voice_map = self._voice_map(project.id, doc)
        prefs = dict(project.settings_json or {})
        narrator_voice = prefs.get("narrator_voice") or settings.tts_voice_male
        narrator_rate = prefs.get("narrator_rate") or NARRATION_RATE

        specs: list[TTSSpec] = []
        for shot in doc.all_shots():
            safe = shot.shot_id
            if shot.narration_bn.strip():
                specs.append(
                    TTSSpec(
                        text=shot.narration_bn.strip(),
                        out_path=paths.narration / f"narration_{safe}.wav",
                        voice=narrator_voice,
                        rate=narrator_rate,
                        kind="narration",
                        shot_key=safe,
                        speaker="NARRATOR",
                    )
                )
            for i, line in enumerate(shot.dialogue, start=1):
                voice_kind = voice_map.get(line.speaker, "male")
                profile = self._voice_profile(project.id, line.speaker)
                voice = profile.get("voice") or voice_kind
                resolved = (
                    tts.resolve_voice(_VOICE_KIND.get(str(voice), "male"))
                    if str(voice) in _VOICE_KIND else str(voice)
                )
                specs.append(
                    TTSSpec(
                        text=line.text_bn.strip(),
                        out_path=paths.dialogue / f"{line.speaker.lower()}_{safe}_{i:02d}.wav",
                        voice=resolved,
                        rate=profile.get("rate") or DIALOGUE_RATE,
                        pitch=profile.get("pitch") or ("+30Hz" if voice_kind == "child" else "+0Hz"),
                        kind="dialogue",
                        shot_key=safe,
                        speaker=line.speaker,
                        line_index=i,
                    )
                )

        if not specs:
            raise TTSError("the script contains no narration or dialogue to voice")

        # Clear previous takes for these shots so a re-run never mixes old audio
        # with new timing.
        expected = {Path(s.out_path) for s in specs}
        for folder in (paths.narration, paths.dialogue):
            for stale in folder.glob("*.wav"):
                if stale not in expected:
                    stale.unlink(missing_ok=True)
            for stale in folder.glob("*.mp3"):
                stale.unlink(missing_ok=True)

        tts.synthesize_many(specs, concurrency=4, progress=progress)

        for spec in specs:
            if trim_silence:
                self._trim(spec.out_path)
            spec.duration = round(wav_duration(spec.out_path), 3)

        segments, durations = self._layout(doc, specs)
        self._apply_timing(doc, durations)
        self._persist_audio(project, doc, segments)
        self._persist_script_timing(project, script, doc)

        track = self._build_track(paths, segments)
        total = round(sum(durations.values()), 3)

        project.current_stage = "voice"
        project.updated_at = utcnow()
        self.session.add(project)
        self.session.flush()
        return {"segments": len(segments), "duration": round(total, 2), "voice_track": str(track)}

    # ------------------------------------------------------------------
    @staticmethod
    def _trim(path: Path) -> None:
        """Remove leading/trailing silence so line timings stay tight."""
        try:
            run_ffmpeg([
                "-i", str(path),
                "-af",
                "silenceremove=start_periods=1:start_silence=0.05:start_threshold=-50dB:"
                "stop_periods=-1:stop_silence=0.10:stop_threshold=-50dB",
                "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", str(path.with_suffix(".trim.wav")),
            ])
            trimmed = path.with_suffix(".trim.wav")
            if trimmed.exists() and trimmed.stat().st_size > 1024:
                trimmed.replace(path)
            else:
                trimmed.unlink(missing_ok=True)
        except MediaError as exc:  # trimming is cosmetic; never fail the stage
            log.warning("silence trim failed for %s: %s", path.name, exc)

    def _layout(self, doc: ScriptDoc, specs: list[TTSSpec]) -> tuple[list[VoiceSegment], dict[str, float]]:
        """Place every line on an absolute timeline and fix each shot's duration.

        A shot never becomes shorter than the speech it contains, and it never
        shrinks below its planned duration. The returned durations are the same
        numbers used for placement, so audio, subtitles and clips cannot drift
        apart.
        """
        by_shot: dict[str, list[TTSSpec]] = {}
        for spec in specs:
            by_shot.setdefault(spec.shot_key, []).append(spec)

        segments: list[VoiceSegment] = []
        durations: dict[str, float] = {}
        cursor = 0.0
        for shot in doc.all_shots():
            items = sorted(
                by_shot.get(shot.shot_id, []),
                key=lambda s: (0 if s.kind == "narration" else 1, s.line_index),
            )
            needed = 0.0
            if items:
                needed = LEAD_IN + sum(s.duration for s in items) + LINE_GAP * (len(items) - 1) + TAIL_PAD
            duration = round(max(float(shot.duration_seconds or 0.0), needed), 3)
            durations[shot.shot_id] = duration

            t = cursor + LEAD_IN
            for spec in items:
                start = t
                end = start + spec.duration
                segments.append(
                    VoiceSegment(
                        shot_key=shot.shot_id,
                        kind=spec.kind,
                        speaker=spec.speaker,
                        text_bn=spec.text,
                        file_path=Path(spec.out_path),
                        start=round(start, 3),
                        end=round(end, 3),
                        voice=spec.voice,
                    )
                )
                t = end + LINE_GAP
            cursor += duration
        return segments, durations

    def _apply_timing(self, doc: ScriptDoc, durations: dict[str, float]) -> None:
        """Write the exact timeline durations back into shots, scenes and document."""
        for scene in doc.scenes:
            for shot in scene.shots:
                if shot.shot_id in durations:
                    shot.duration_seconds = durations[shot.shot_id]
            scene.recompute_duration()
        doc.total_duration = round(sum(s.recompute_duration() for s in doc.scenes), 2)

    def _persist_audio(self, project: Project, doc: ScriptDoc, segments: list[VoiceSegment]) -> None:
        paths = ProjectPaths(project.id).ensure()
        existing = self.session.exec(
            select(AudioAsset).where(
                AudioAsset.project_id == project.id,
                AudioAsset.kind.in_(["narration", "dialogue"]),  # type: ignore[attr-defined]
            )
        ).all()
        for row in existing:
            self.session.delete(row)
        self.session.flush()

        shot_rows = {
            s.shot_key: s
            for s in self.session.exec(select(Shot).where(Shot.project_id == project.id)).all()
        }
        for seg in segments:
            shot = shot_rows.get(seg.shot_key)
            self.session.add(
                AudioAsset(
                    project_id=project.id,
                    scene_id=shot.scene_id if shot else "",
                    shot_id=shot.id if shot else "",
                    kind=seg.kind,
                    speaker=seg.speaker,
                    text_bn=seg.text_bn,
                    file_path=paths.rel(seg.file_path),
                    provider=settings.tts_provider,
                    voice=seg.voice or settings.tts_voice_male,
                    duration=seg.duration,
                    start_time=seg.start,
                    metadata_json={"shot_key": seg.shot_key},
                )
            )
        self.session.flush()

    def _persist_script_timing(self, project: Project, script: Script, doc: ScriptDoc) -> None:
        script.content_json = doc.model_dump(mode="json")
        self.session.add(script)
        for scene in doc.scenes:
            scene_row = self.session.exec(
                select(Scene).where(Scene.project_id == project.id, Scene.scene_key == scene.scene_id)
            ).first()
            if scene_row:
                scene_row.duration_seconds = scene.duration_seconds
                scene_row.data_json = scene.model_dump(mode="json")
                self.session.add(scene_row)
            for shot in scene.shots:
                shot_row = self.session.exec(
                    select(Shot).where(Shot.project_id == project.id, Shot.shot_key == shot.shot_id)
                ).first()
                if shot_row:
                    shot_row.duration_seconds = shot.duration_seconds
                    shot_row.data_json = shot.model_dump(mode="json")
                    self.session.add(shot_row)
        self.session.flush()

    def _build_track(self, paths: ProjectPaths, segments: list[VoiceSegment]) -> Path:
        """Assemble a sample-exact continuous voice track."""
        pieces: list[Path] = []
        cursor = 0.0
        gap_index = 0
        for seg in sorted(segments, key=lambda s: s.start):
            gap = seg.start - cursor
            if gap > 0.01:
                gap_index += 1
                pieces.append(write_silence(paths.audio / f"_gap_{gap_index:04d}.wav", gap))
            pieces.append(seg.file_path)
            cursor = seg.end
        if cursor < 1.0:
            pieces.append(write_silence(paths.audio / "_gap_tail.wav", 1.0))

        track = concat_wavs(pieces, paths.audio_final / "complete_voice_track.wav")
        for p in pieces:
            if p.name.startswith("_gap_"):
                p.unlink(missing_ok=True)
        return track

    def _voice_profile(self, project_id: str, speaker: str) -> dict:
        """Per-character voice continuity, stored at project level."""
        from ..models import Character
        row = self.session.exec(
            select(Character).where(Character.project_id == project_id, Character.char_key == speaker)
        ).first()
        return dict(row.voice_profile or {}) if row else {}

    def _voice_map(self, project_id: str, doc: ScriptDoc) -> dict[str, str]:
        from ..models import Character

        rows = self.session.exec(select(Character).where(Character.project_id == project_id)).all()
        out = {}
        for row in rows:
            out[row.char_key] = (row.voice_profile or {}).get("voice", "male")
        for key, kind in doc.voice_map.items():
            out.setdefault(key, kind)
        return out


def audio_segments(session: Session, project_id: str) -> list[AudioAsset]:
    rows = session.exec(
        select(AudioAsset)
        .where(AudioAsset.project_id == project_id)
        .where(AudioAsset.kind.in_(["narration", "dialogue"]))  # type: ignore[attr-defined]
        .order_by(AudioAsset.start_time)
    ).all()
    return list(rows)
