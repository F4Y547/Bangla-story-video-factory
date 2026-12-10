"""End-to-end render tests using real FFmpeg output (small, fast fixtures)."""
from __future__ import annotations

from pathlib import Path

import pytest

from app.db import get_session
from app.editor import ffmpeg_renderer, timeline
from app.editor.media import probe, write_silence
from app.engines.quality_engine import QualityEngine
from app.engines.subtitle_engine import SubtitleEngine
from app.models import AudioAsset, Project, Scene, Script, Shot, Story, Subtitle, VideoAsset
from app.paths import ProjectPaths, resolve

from .conftest import make_clip

SHOT_SECONDS = 3.0


def _build_two_shot_project(project: Project) -> str:
    """A tiny but structurally complete project: 2 shots, 2 clips, 2 voice lines."""
    with get_session() as session:
        p = session.get(Project, project.id)
        paths = ProjectPaths(p.id).ensure()

        story = Story(project_id=p.id, title="পরীক্ষা", body_bn="পরীক্ষা")
        session.add(story)
        session.flush()
        script_row = Script(
            project_id=p.id,
            story_id=story.id,
            content_json={"title": "পরীক্ষা", "scenes": []},
        )
        session.add(script_row)
        session.flush()

        script = Scene(
            project_id=p.id,
            script_id=script_row.id,
            scene_key="SCENE_001",
            order_index=1,
            title="পরীক্ষা দৃশ্য",
            duration_seconds=SHOT_SECONDS * 2,
            location="ENV_VILLAGE_ROAD",
            time_of_day="morning",
            data_json={},
        )
        session.add(script)
        session.flush()

        for i in (1, 2):
            shot_key = f"SCENE_001_SHOT_{i:03d}"
            shot = Shot(
                project_id=p.id,
                scene_id=script.id,
                shot_key=shot_key,
                order_index=i,
                duration_seconds=SHOT_SECONDS,
                camera_shot="wide",
                camera_movement="static",
                action="The hero walks along the village road.",
                data_json={"transition": "cut", "sound_effects": []},
            )
            session.add(shot)
            session.flush()

            clip = make_clip(paths.scenes / "SCENE_001" / shot_key / f"take_001.mp4", SHOT_SECONDS + 1)
            session.add(
                VideoAsset(
                    project_id=p.id,
                    scene_id=script.id,
                    shot_id=shot.id,
                    shot_key=shot_key,
                    take=1,
                    file_path=paths.rel(clip),
                    source="fixture",
                    duration=SHOT_SECONDS + 1,
                    width=1280,
                    height=720,
                    fps=30.0,
                    selected=True,
                )
            )

        # Two voice lines with real (silent) wav files so timing is measurable.
        for idx, start in enumerate((0.2, 3.2), start=1):
            wav = paths.narration / f"narration_{idx}.wav"
            write_silence(wav, 1.4)
            session.add(
                AudioAsset(
                    project_id=p.id,
                    kind="narration",
                    speaker="NARRATOR",
                    line_index=idx,
                    text_bn=f"বাংলা বর্ণনা লাইন {idx}।",
                    file_path=paths.rel(wav),
                    duration=1.4,
                    start_time=start,
                )
            )
        total = SHOT_SECONDS * 2
        write_silence(paths.audio_final / "complete_voice_track.wav", total)
        return p.id


def test_timeline_refuses_without_clips(with_script: str):
    with get_session() as session:
        project = session.get(Project, with_script)
        with pytest.raises(timeline.TimelineError) as exc:
            timeline.build_plan(session, project, profile="preview_720p")
        assert "no approved clip" in str(exc.value)


def test_full_render_produces_playable_mp4(project: Project):
    project_id = _build_two_shot_project(project)
    with get_session() as session:
        p = session.get(Project, project_id)
        sub = SubtitleEngine(session).generate(p, 1280, 720)
        assert sub.segments_json

        plan = timeline.build_plan(session, p, profile="preview_720p")
        assert len(plan.clips) == 2
        assert plan.total_duration == pytest.approx(SHOT_SECONDS * 2, abs=0.1)

        out = ProjectPaths(project_id).exports / "test_render.mp4"
        result = ffmpeg_renderer.render(plan, out, quality="draft", title="পরীক্ষা")

    assert out.exists() and out.stat().st_size > 10_000
    info = probe(out)
    assert (info.width, info.height) == (1280, 720)
    assert info.has_audio and info.has_video
    assert info.duration == pytest.approx(SHOT_SECONDS * 2, abs=0.6)
    assert result.log_path.exists()

    with get_session() as session:
        report = QualityEngine(session).check(session.get(Project, project_id), out)
        assert report.production_ready is True
        assert any(item["check"] == "resolution" for item in report.passed)
        assert any(item["check"] == "audio clipping" for item in report.passed)


def test_quality_flags_missing_clips(with_script: str):
    with get_session() as session:
        report = QualityEngine(session).check(session.get(Project, with_script), None)
        assert report.production_ready is False
        failed = {item["check"] for item in report.failed}
        assert "clip coverage" in failed


def test_render_output_path_is_written_not_into_workdir(project: Project):
    """Regression: the renderer used to write into its own working directory."""
    project_id = _build_two_shot_project(project)
    with get_session() as session:
        p = session.get(Project, project_id)
        plan = timeline.build_plan(session, p, profile="preview_720p")
        target = ProjectPaths(project_id).exports / "nested" / "out.mp4"
        ffmpeg_renderer.render(plan, target, quality="draft")

    assert target.exists()
    assert not (ProjectPaths(project_id).exports / "work" / "out.mp4").exists()
