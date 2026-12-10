"""Voice Studio tests: real audio processing, mocked model inference."""
from __future__ import annotations

import os
import wave
from pathlib import Path

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import select

from app.audio import PRESETS, apply_effects, prepare_text, sample_rate, waveform_peaks
from app.audio.presets import preset_settings
from app.db import get_session
from app.models import (
    ApprovalState, DialogueAudioLine, Project, VoiceProfile, VoiceTake,
)
from app.pipeline.production import ProductionPipeline
from app.schemas import StoryRequest
from app.services import ConflictError, ValidationError, voice_studio_service as vs
from tests.conftest import make_clip


def _tone(path: Path, seconds: float = 1.0, rate: int = 24000, freq: float = 220.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    t = np.linspace(0, seconds, int(seconds * rate), endpoint=False)
    data = (np.sin(2 * np.pi * freq * t) * 16000).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(data.tobytes())
    return path


class FakeProvider:
    """Writes a real WAV; stands in for expensive IndicF5 inference."""
    name = "indicf5_fake"
    calls = 0

    def available(self) -> bool:
        return True

    def synthesize_many(self, specs, concurrency=1, progress=None):
        for i, spec in enumerate(specs, start=1):
            assert spec.metadata.get("reference_audio")
            assert spec.metadata.get("reference_text")
            _tone(Path(spec.out_path), 1.2)
            FakeProvider.calls += 1
            if progress:
                progress(i, len(specs))
        return specs

    def synthesize(self, text, out_path, voice="", rate="+0%", pitch="+0Hz"):
        self.synthesize_many([type("S", (), {
            "text": text, "out_path": Path(out_path),
            "metadata": {"reference_audio": "x", "reference_text": "x"},
        })()])
        return Path(out_path)


def _project_with_lines(monkeypatch):
    with get_session() as s:
        project = Project(title="voice", slug="voice", idea="এক গ্রামের গল্প", target_minutes=2)
        s.add(project)
        s.flush()
        ProductionPipeline(s).stage_story(project, StoryRequest(idea=project.idea, target_minutes=2))
        ProductionPipeline(s).stage_script(project)
        monkeypatch.setattr(vs, "configured_tts_or_error", lambda: FakeProvider())
        vs.extract_dialogue(s, project.id)
        profile = vs.create_profile(s, project.id, name="Hero", character_name="CHAR_HERO", preset="excited_hero")
        wav = _tone(Path(s.__class__.__name__ + "_ref.wav"), 2.0)
        vs.upload_reference(s, profile.id, wav, "এটি একটি রেফারেন্স বাক্য।")
        wav.unlink(missing_ok=True)
        lines = vs.list_lines(s, project.id)
        for line in lines:
            vs.assign_profile(s, line["id"], profile.id)
        return project.id, profile.id, lines


# ----------------------------------------------------------------------
# Text and presets
# ----------------------------------------------------------------------
def test_bengali_text_preparation_preserves_original():
    original = "আমি  123 টা কলা কিনলাম... বললাম, 'দারুন!'"
    prepared = prepare_text(original, convert_numbers=True)
    assert prepared.original == original
    assert "১২৩" in prepared.prepared
    assert "digits_to_bengali" in prepared.changes
    assert "pause_marker_to_punctuation" in prepared.changes
    assert "..." not in prepared.prepared


def test_presets_map_to_distinct_real_settings():
    assert len(PRESETS) >= 10
    a = preset_settings("funny_cartoon")
    b = preset_settings("dramatic_villain")
    assert a["pitch_semitones"] > 0 > b["pitch_semitones"]
    assert a["speed"] != b["speed"] and a["echo"] != b["echo"]
    with pytest.raises(ValueError):
        preset_settings("not_a_preset")


# ----------------------------------------------------------------------
# Audio processing (real FFmpeg)
# ----------------------------------------------------------------------
def test_effects_produce_valid_changed_audio(tmp_path):
    src = _tone(tmp_path / "src.wav", 2.0)
    slower = apply_effects(src, tmp_path / "slow.wav", speed=0.8)
    pitch = apply_effects(src, tmp_path / "pitch.wav", pitch_semitones=5, fade_in=0.1, fade_out=0.1)
    with wave.open(str(slower)) as w:
        assert w.getframerate() == 24000 and w.getnchannels() == 1
        assert w.getnframes() / w.getframerate() > 2.2
    with wave.open(str(pitch)) as w:
        assert w.getnframes() > 0
    assert sample_rate(pitch) == 24000
    assert len(waveform_peaks(pitch, 12)) == 12


# ----------------------------------------------------------------------
# Profiles, generation, takes, assembly
# ----------------------------------------------------------------------
def test_profile_crud_and_reference_upload(monkeypatch, tmp_path):
    pid, profile_id, _ = _project_with_lines(monkeypatch)
    with get_session() as s:
        profile = s.get(VoiceProfile, profile_id)
        assert profile.reference_path and profile.reference_duration > 0
        assert "reference" in str(profile.reference_path)
        updated = vs.update_profile(s, profile_id, {"preset": "cute_character", "speed": 1.1})
        assert updated.preset == "cute_character"
        with pytest.raises(ValidationError):
            vs.delete_profile(s, profile_id)
        items = vs.list_profiles(s, pid)
        assert any(p["id"] == profile_id for p in items)


def test_generate_line_batch_approve_and_reprocess(monkeypatch):
    pid, profile_id, lines = _project_with_lines(monkeypatch)
    with get_session() as s:
        result = vs.generate_batch(s, pid, [l["id"] for l in lines[:2]])
        assert len(result["generated"]) == 2 and not result["failed"]
        first_take = s.exec(select(VoiceTake).where(VoiceTake.line_id == lines[0]["id"])).first()
        assert first_take.duration > 0 and first_take.sample_rate == 24000
        approved = vs.approve_take(s, first_take.id)
        assert approved.approval == ApprovalState.APPROVED.value
        with pytest.raises(ConflictError):
            vs.generate_line(s, lines[0]["id"])
        processed = vs.reprocess_take(s, first_take.id, preset="deep_character")
        assert processed.take > first_take.take and processed.params_json["pitch_semitones"] < 0


def test_assemble_scene_subtitles_and_export(monkeypatch):
    pid, profile_id, lines = _project_with_lines(monkeypatch)
    with get_session() as s:
        vs.generate_batch(s, pid, [l["id"] for l in lines])
        for line in vs.list_lines(s, pid):
            draft = line["takes"][0]["id"]
            vs.approve_take(s, draft)
        scene_id = lines[0]["scene_id"]
        mixed = vs.assemble_scene(s, pid, scene_id)
        assert Path(mixed["path"]).exists() and mixed["duration"] > 0
        project_mix = vs.assemble_project(s, pid)
        assert Path(project_mix["path"]).exists()
        subs = vs.sync_subtitles(s, pid)
        assert subs["segments"] > 0 and "not available" in subs["note"]
        exported = vs.export_audio(s, pid)
        assert "mix" in exported


def test_provider_selection_honours_configuration(monkeypatch):
    import app.providers.tts.base as tts_base
    listing = {p["id"]: p for p in tts_base.tts_providers()}
    assert listing["indicf5"]["requires_reference"] is True
    assert listing["indicf5"]["license"].startswith("MIT")
    monkeypatch.setattr(tts_base, "get_tts", lambda: None)
    with pytest.raises(tts_base.TTSError):
        tts_base.configured_tts_or_error()


# ----------------------------------------------------------------------
# REST API
# ----------------------------------------------------------------------
def _client():
    from app.api.voice_routes import router
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_api_profiles_and_dialogue(monkeypatch):
    monkeypatch.setattr(vs, "configured_tts_or_error", lambda: FakeProvider())
    monkeypatch.setattr(vs, "queue_generation", lambda s, pid, ids, **kw: {"job_id": "fake", "status": "QUEUED"})
    client = _client()
    with get_session() as s:
        project = Project(title="api voice", slug="apiv", idea="গল্প", target_minutes=2)
        s.add(project)
        s.flush()
        pid = project.id
        ProductionPipeline(s).stage_story(project, StoryRequest(idea="গল্প", target_minutes=2))
        ProductionPipeline(s).stage_script(project)
    assert client.get("/api/voice-studio/providers").status_code == 200
    assert client.get("/api/voice-studio/hardware").status_code == 200
    assert client.get("/api/voice-studio/model/status").status_code == 200
    created = client.post(f"/api/voice-studio/projects/{pid}/profiles", json={"name": "Narrator", "preset": "normal_narrator"})
    assert created.status_code == 200
    profile_id = created.json()["id"]
    wav = _tone(Path("api_ref_test.wav"), 1.0)
    upload = client.post(
        f"/api/voice-studio/profiles/{profile_id}/reference",
        data={"transcript": "একটি রেফারেন্স"},
        files={"file": ("ref.wav", wav.read_bytes(), "audio/wav")},
    )
    wav.unlink(missing_ok=True)
    assert upload.status_code == 200
    extracted = client.post(f"/api/voice-studio/projects/{pid}/lines/extract")
    assert extracted.status_code == 200 and extracted.json()["created"] > 0
    lines = client.get(f"/api/voice-studio/projects/{pid}/lines").json()["items"]
    assign = client.patch(f"/api/voice-studio/lines/{lines[0]['id']}", json={"profile_id": profile_id})
    assert assign.status_code == 200
    queued = client.post(f"/api/voice-studio/lines/{lines[0]['id']}/generate")
    assert queued.status_code == 200
    assert client.get(f"/api/voice-studio/projects/{pid}/jobs").status_code == 200
    assert client.get(f"/api/voice-studio/projects/{pid}/stats").status_code == 200
    assert client.delete(f"/api/voice-studio/profiles/{profile_id}").status_code == 400
    assert client.delete(f"/api/voice-studio/profiles/{profile_id}?confirm=true").status_code == 200


def test_full_voice_to_render_workflow(monkeypatch):
    """Voice studio audio feeds the real FFmpeg render pipeline."""
    from app.editor.clip_manager import ClipManager
    from app.editor.media import probe
    from app.engines.quality_engine import QualityEngine
    from app.models import Shot, VideoAsset
    from app.pipeline.production import ProductionPipeline
    from app.paths import ProjectPaths

    pid, _, lines = _project_with_lines(monkeypatch)
    with get_session() as s:
        vs.generate_batch(s, pid, [l["id"] for l in lines])
        for line in vs.list_lines(s, pid):
            vs.approve_take(s, line["takes"][0]["id"])
        vs.sync_subtitles(s, pid)
        project = s.get(Project, pid)
        paths = ProjectPaths(pid).ensure()
        shots = s.exec(select(Shot).where(Shot.project_id == pid)).all()
        for shot in shots:
            clip = paths.scenes / "SCENE_001" / shot.shot_key / "take_001.mp4"
            make_clip(clip, 3.0, "1280x720")
            ClipManager(s).import_clip(project, clip, shot_key=shot.shot_key, source="fixture", copy=False)
        plan = ProductionPipeline(s).build_timeline(project, profile="preview_720p")
        assert plan.voice_track and plan.voice_track.exists()
        from app.editor.ffmpeg_renderer import render
        out = paths.exports / "voice_studio_render.mp4"
        result = render(plan, out, quality="draft")
        info = probe(result.output)
        assert info.has_video and info.has_audio and info.duration > 1
        report = QualityEngine(s).check(project, result.output)
        assert isinstance(report.production_ready, bool)


@pytest.mark.skipif(
    os.environ.get("BSVF_RUN_REAL_INDICF5_TEST") != "1",
    reason="Real model test is opt-in: requires IndicF5 install, HF gated access and model weights.",
)
def test_real_bengali_indicf5_inference():
    """Documented real inference check (not mocked).

    Run with:
        $env:BSVF_RUN_REAL_INDICF5_TEST="1"; pytest -q tests/test_voice_studio.py -k real
    """
    from app.providers.tts.indicf5 import IndicF5TTS
    from app.providers.tts.base import TTSSpec
    provider = IndicF5TTS()
    assert provider.available(), "install IndicF5 and accept the HF model conditions"
    ref = Path(os.environ["BSVF_TEST_INDICF5_REFERENCE"])  # WAV + exact transcript supplied by the operator
    transcript = os.environ["BSVF_TEST_INDICF5_TRANSCRIPT"]
    out = Path("storage/real_indicf5_bn_test.wav")
    spec = TTSSpec(
        text="একদিন এক গ্রামে এক অদ্ভুত ঘটনা ঘটল।", out_path=out,
        reference_audio=str(ref), reference_text=transcript,
        metadata={"reference_audio": str(ref), "reference_text": transcript},
    )
    provider.synthesize_many([spec])
    assert out.exists() and out.stat().st_size > 10000
    assert provider.duration(out) > 1.0
