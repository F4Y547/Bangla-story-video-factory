"""Subtitle, timing and clip-import tests."""
from __future__ import annotations

import re

import pytest

from app.db import get_session
from app.editor.clip_manager import ClipImportError, ClipManager, guess_shot_key, guess_take
from app.engines.subtitle_engine import (
    SubtitleSegment,
    build_segments,
    wrap_bengali,
    write_ass,
    write_srt,
)
from app.models import AudioAsset, Project, VideoAsset
from app.paths import ProjectPaths

from .conftest import make_clip


def test_wrap_bengali_keeps_words_intact():
    text = "ভোরের আলো ফুটতেই মধুপুর গ্রামের মাটির পথে হেঁটে যাচ্ছে হীরু। হাতে লাঠি, মুখে হাসি।"
    lines = wrap_bengali(text, max_chars=30)
    assert lines
    assert len(lines) <= 2
    # no word may be split, dropped or duplicated
    joined = " ".join(lines)
    assert joined.split() == text.split()
    assert all(len(line) <= 60 for line in lines)


def test_srt_time_format_and_no_overlap(tmp_path):
    segs = [
        SubtitleSegment(index=1, start=0.0, end=2.5, text="প্রথম বাক্য।"),
        SubtitleSegment(index=2, start=2.0, end=5.0, text="দ্বিতীয় বাক্য।"),
        SubtitleSegment(index=3, start=6.0, end=9.25, text="তৃতীয় বাক্য।"),
    ]
    out = write_srt(segs, tmp_path / "t.srt")
    body = out.read_text(encoding="utf-8")
    assert "00:00:00,000 --> 00:00:02,500" in body
    assert body.count("-->") == 3


def test_build_segments_sorts_and_prevents_overlap():
    rows = [
        AudioAsset(project_id="p", kind="narration", text_bn="দুই", start_time=5.0, duration=3.0),
        AudioAsset(project_id="p", kind="dialogue", text_bn="এক", start_time=1.0, duration=6.0, speaker="CHAR_HERO"),
        AudioAsset(project_id="p", kind="narration", text_bn="", start_time=9.0, duration=1.0),
    ]
    segs = build_segments(rows)
    assert len(segs) == 2  # empty text dropped
    assert segs[0].start == 1.0
    assert segs[0].end <= segs[1].start
    assert segs[0].speaker == "CHAR_HERO"


def test_ass_contains_bengali_style_and_events(tmp_path):
    segs = [SubtitleSegment(index=1, start=1.0, end=3.0, text="বাংলা সাবটাইটেল পরীক্ষা।")]
    out = write_ass(segs, tmp_path / "t.ass", 1920, 1080)
    body = out.read_text(encoding="utf-8")
    assert "PlayResX: 1920" in body
    assert "Style: Bengali" in body
    assert "Dialogue: 0,0:00:01.00,0:00:03.00" in body
    assert "বাংলা" in body


def test_guess_shot_key_and_take():
    assert guess_shot_key("SCENE_001_SHOT_002_take1.mp4") == "SCENE_001_SHOT_002"
    assert guess_shot_key("random_clip.mp4") is None
    assert guess_take("SCENE_001_SHOT_002_take3.mp4") == 3
    assert guess_take("SCENE_001_SHOT_002.mp4") == 1


def test_import_matches_shot_and_marks_first_take(with_script: str, tmp_path):
    with get_session() as session:
        project = session.get(Project, with_script)
        paths = ProjectPaths(project.id).ensure()
        source = make_clip(tmp_path / "SCENE_001_SHOT_001_take1.mp4", 4.0)
        asset = ClipManager(session).import_clip(project, source)

        assert asset.shot_key == "SCENE_001_SHOT_001"
        assert asset.take == 1
        assert asset.selected is True
        assert asset.duration > 3.5
        assert (paths.root / asset.file_path.split("/", 1)[1]).exists()

        # a second take must not silently replace the selected one
        second = make_clip(tmp_path / "SCENE_001_SHOT_001_take2.mp4", 4.0, colour="0x33658a")
        asset2 = ClipManager(session).import_clip(project, second)
        assert asset2.take == 2
        assert asset2.selected is False
        assert ClipManager(session).approved_clip(project.id, "SCENE_001_SHOT_001").take == 1


def test_import_rejects_unknown_shot(with_script: str, tmp_path):
    with get_session() as session:
        project = session.get(Project, with_script)
        source = make_clip(tmp_path / "no_shot_id_here.mp4", 3.0)
        with pytest.raises(ClipImportError):
            ClipManager(session).import_clip(project, source)


def test_import_rejects_audio_only(with_script: str, tmp_path):
    import subprocess

    from app.config import settings

    target = tmp_path / "SCENE_001_SHOT_001_audio.mp4"
    subprocess.run(
        [settings.ffmpeg, "-hide_banner", "-y", "-loglevel", "error",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=2", str(target)],
        check=True,
    )
    with get_session() as session:
        project = session.get(Project, with_script)
        with pytest.raises(ClipImportError):
            ClipManager(session).import_clip(project, target)


def test_coverage_reports_missing_shots(with_script: str, tmp_path):
    with get_session() as session:
        project = session.get(Project, with_script)
        coverage = ClipManager(session).clip_coverage(project)
        assert coverage["total"] > 0
        assert coverage["have"] == 0
        assert len(coverage["missing"]) == coverage["total"]


def test_probe_accepts_complete_json_with_bad_exit(monkeypatch, tmp_path):
    """A decoder warning on the last packet can make ffprobe exit non-zero after
    emitting complete JSON. Discarding that data would throw away a good render."""
    from app.editor import media

    clip = make_clip(tmp_path / "SCENE_001_SHOT_001_take1.mp4", 2.0)
    good = media.probe(clip)

    real_run = media.subprocess.run
    calls = {"n": 0}

    def fake_run(cmd, **kwargs):
        calls["n"] += 1
        proc = real_run(cmd, **kwargs)
        proc.returncode = 1  # non-fatal exit, but stdout is complete
        return proc

    monkeypatch.setattr(media.subprocess, "run", fake_run)
    info = media.probe(clip)
    assert info.has_video and info.width == good.width
    assert abs(info.duration - good.duration) < 0.1
    assert calls["n"] == 1  # parsed on the first attempt, no pointless retries


def test_probe_reports_diagnostics_when_unusable(monkeypatch, tmp_path):
    from app.editor import media

    clip = make_clip(tmp_path / "SCENE_001_SHOT_001_take1.mp4", 1.0)
    monkeypatch.setattr(media, "_wait_readable", lambda *a, **k: False)

    class Proc:
        returncode = 1
        stdout = ""
        stderr = ""

    monkeypatch.setattr(media.subprocess, "run", lambda *a, **k: Proc())
    monkeypatch.setattr(media.time, "sleep", lambda *_: None)
    with pytest.raises(media.MediaError) as exc:
        media.probe(clip)
    # The message must say something actionable rather than trailing off.
    assert "exit 1" in str(exc.value)
    assert "no diagnostic output" in str(exc.value)


def test_subtitles_rebuild_when_voice_moves(with_script: str):
    """A voice re-run shifts every line. Subtitles must follow the audio rather
    than being burned from a snapshot taken before the move."""
    from app.engines.subtitle_engine import SubtitleEngine
    from app.models import AudioAsset
    from sqlmodel import select

    with get_session() as session:
        project = session.get(Project, with_script)
        for i, (start, text) in enumerate(((1.0, "প্রথম লাইন"), (5.0, "দ্বিতীয় লাইন"))):
            session.add(
                AudioAsset(
                    project_id=project.id,
                    kind="narration" if i == 0 else "dialogue",
                    speaker="" if i == 0 else "CHAR_HERO",
                    line_index=i,
                    text_bn=text,
                    duration=2.0,
                    start_time=start,
                )
            )
        session.commit()

        engine = SubtitleEngine(session)
        first = engine.generate(project)
        assert len(first.segments_json) == 2
        assert engine.ensure_current(project).id == first.id  # nothing moved, no rebuild

        assets = session.exec(
            select(AudioAsset).where(AudioAsset.project_id == project.id)
        ).all()
        for asset in assets:
            asset.start_time += 10.0
        session.commit()

        refreshed = engine.ensure_current(project)
        assert refreshed.id != first.id
        assert refreshed.segments_json[0]["start"] == pytest.approx(11.0, abs=0.05)
        # dialogue must be subtitled too, not just narration
        assert any(s["speaker"] == "CHAR_HERO" for s in refreshed.segments_json)


def test_wrapped_subtitle_lines_do_not_collide(tmp_path):
    """Bengali matras sit above and below the glyph base, so stacked lines need
    more room than the font's own metrics give. Each wrapped line must land on
    its own y coordinate."""
    from app.engines.subtitle_engine import BENGALI_LINE_HEIGHT, SubtitleSegment, write_ass

    long_line = (
        "বাজারের মোড়ে জমিদারের লোক ঢোল পিটিয়ে ঘোষণা দিল — যে তিনটি প্রশ্নের "
        "উত্তর দিতে পারবে, সে পাবে একশো টাকা; না পারলে দিতে হবে দশ মণ ধান।"
    )
    ass = write_ass(
        [SubtitleSegment(index=1, start=0.0, end=5.0, text=long_line)],
        tmp_path / "subs.ass", 1920, 1080,
    )
    events = [ln for ln in ass.read_text(encoding="utf-8").splitlines() if ln.startswith("Dialogue:")]
    assert len(events) == 2, "the sentence should wrap to exactly two lines"

    ys = [int(re.search(r"\\pos\(\d+,(\d+)\)", ev).group(1)) for ev in events]
    size = max(28, int(1080 * 0.045))
    assert ys[1] - ys[0] >= size * (BENGALI_LINE_HEIGHT - 0.01)
    assert ys[1] <= 1080 - int(1080 * 0.055)  # last line stays inside the margin
    assert all(1080 - y > size for y in ys)   # nothing pushed off the bottom
