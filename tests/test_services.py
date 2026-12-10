"""Unit and persistence tests for the shared service layer and engine fixes."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlmodel import select

from app.db import get_session
from app.models import (
    ApprovalState, Character, CharacterAsset, Environment, Project, QualityReport,
    RenderJob, Shot, Story,
)
from app.paths import PathSafetyError, ProjectPaths, resolve
from app.pipeline.production import ProductionPipeline
from app.schemas import StoryRequest
from app.services import (
    ConflictError, ValidationError, asset_service, character_service,
    environment_service, export_service, project_service, script_service,
    story_service, subtitle_service, system_service, veo_service,
)
from tests.conftest import make_clip


def _project_with_story():
    with get_session() as s:
        p = project_service.create(s, title=" service test ", idea="এক সাহসী ছেলে", target_minutes=3)
        req = StoryRequest(idea=p.idea, genre="folk_comedy", target_minutes=3, num_characters=3)
        story = story_service.regenerate(s, p, req)
        ProductionPipeline(s).stage_script(p)
        script = script_service.latest(s, p.id)
        story_service.approve(s, story.id)
        script_service.approve(s, script.id)
        return p.id, story.id, script.id


# ----------------------------------------------------------------------
# Story service
# ----------------------------------------------------------------------
def test_story_edit_creates_new_version_when_approved():
    pid, sid, _ = _project_with_story()
    with get_session() as s:
        edited = story_service.edit(s, sid, {"title": "নতুন শিরোনাম"})
        assert edited.version == 2
        assert edited.approval == ApprovalState.DRAFT.value
        original = s.get(type(edited), sid)
        assert original.title != "নতুন শিরোনাম"
        assert len(story_service.list_versions(s, pid)) == 2


def test_story_optimistic_concurrency_and_restore():
    pid, sid, _ = _project_with_story()
    with get_session() as s:
        with pytest.raises(ConflictError):
            story_service.edit(s, sid, {"title": "x"}, expected_version=99)
        restored = story_service.restore_version(s, sid)
        assert restored.version == 2
        assert restored.approval == ApprovalState.DRAFT.value


def test_story_rewrite_expand_shorten_and_dialogue():
    _, sid, _ = _project_with_story()
    with get_session() as s:
        original = s.get(Story, sid)
        length = len(original.body_bn)
        story_service.shorten(s, sid)
        shortened = len(s.get(type(original), sid).body_bn)
        assert shortened <= length
        story_service.expand(s, sid)
        assert len(s.get(type(original), sid).body_bn) >= shortened
        story_service.rewrite_paragraph(s, sid, 0, "more vivid")
        story_service.improve_dialogue(s, sid)
        with pytest.raises(ValidationError):
            story_service.rewrite_paragraph(s, sid, 999)


# ----------------------------------------------------------------------
# Script service
# ----------------------------------------------------------------------
def test_script_crud_stable_ids_and_reorder():
    _, _, script_id = _project_with_story()
    with get_session() as s:
        doc = script_service.load_doc(script_service.get(s, script_id))
        first_scene = doc.scenes[0].scene_id
        first_shot = doc.scenes[0].shots[0].shot_id
        added = script_service.add_scene(s, script_id)
        new_scene = added["scene_id"]
        shot = script_service.add_shot(s, script_id, new_scene)
        new_shot = shot["shot_id"]
        doc = script_service.load_doc(script_service.get(s, script_id))
        ids = [x.scene_id for x in doc.scenes]
        script_service.reorder_scenes(s, script_id, list(reversed(ids)))
        doc = script_service.load_doc(script_service.get(s, script_id))
        assert {x.scene_id for x in doc.scenes} == set(ids)
        assert {x.scene_id for x in doc.scenes}.issuperset({first_scene, new_scene})
        script_service.update_shot(s, script_id, new_shot, {"action": "edited action"})
        doc = script_service.load_doc(script_service.get(s, script_id))
        scene = next(x for x in doc.scenes if x.scene_id == new_scene)
        assert next(x for x in scene.shots if x.shot_id == new_shot).action == "edited action"
        assert any(sh.shot_id == first_shot for sc in doc.scenes for sh in sc.shots)


def test_script_split_merge_and_delete_confirmation():
    _, _, script_id = _project_with_story()
    with get_session() as s:
        doc = script_service.load_doc(script_service.get(s, script_id))
        shot = doc.scenes[0].shots[0]
        doc = script_service.load_doc(script_service.get(s, script_id))
        scene = doc.scenes[0]
        candidate = next(
            (sh for sh in scene.shots if len(sh.narration_bn.split("।")) >= 3),
            scene.shots[0],
        )
        if len(candidate.narration_bn.split("।")) < 3:
            script_service.update_shot(s, script_id, candidate.shot_id,
                                       {"narration_bn": "প্রথম বাক্য। দ্বিতীয় বাক্য। তৃতীয় বাক্য।"})
        result = script_service.split_shot(s, script_id, candidate.shot_id)
        assert result["created"] != result["original"]
        with pytest.raises(ValidationError):
            script_service.delete_shot(s, script_id, candidate.shot_id)
        merged = script_service.merge_shots(s, script_id, result["original"], result["created"])
        assert merged["removed"] == result["created"]


# ----------------------------------------------------------------------
# Character / environment
# ----------------------------------------------------------------------
def test_character_edit_lock_voice_and_consistency():
    pid, _, _ = _project_with_story()
    with get_session() as s:
        char = s.exec(select(Character).where(Character.project_id == pid)).first()
        updated = character_service.update_character(s, char.id, {"outfit": "red panjabi", "name_bn": "রহিম"})
        assert updated.outfit == "red panjabi"
        assigned = character_service.assign_voice(s, char.id, "bn-BD-NabanitaNeural")
        assert assigned.voice_profile["voice"] == "bn-BD-NabanitaNeural"
        character_service.update_character(s, char.id, {"locked": True})
        with pytest.raises(ConflictError):
            character_service.update_character(s, char.id, {"outfit": "blue"})
        report = character_service.consistency_report(s, pid)
        assert "shots_without_references" in report
        assert "guarantee" in report["warning"]
        prompts = character_service.reference_prompts(s, char.id)
        assert set(prompts) >= {"front", "side", "full_body", "expression"}


def test_environment_crud_and_reference_prompt():
    pid, _, _ = _project_with_story()
    with get_session() as s:
        project = s.get(Project, pid)
        env = environment_service.create_environment(s, project, "হাটবাজার", "হাটবাজার")
        env = environment_service.update_environment(s, env.id, {"architecture": "tin roof stalls", "props": ["basket"]})
        assert env.props == ["basket"]
        prompt = environment_service.reference_prompt(s, env.id)
        assert "ENVIRONMENT REFERENCE" in prompt and "tin roof stalls" in prompt
        items = environment_service.list_environments(s, pid)
        assert any(e["env_key"] == env.env_key for e in items)
        with pytest.raises(ValidationError):
            environment_service.delete_environment(s, env.id)
        environment_service.delete_environment(s, env.id, confirm=True)


# ----------------------------------------------------------------------
# Projects
# ----------------------------------------------------------------------
def test_project_update_duplicate_archive_backup_restore_and_delete():
    with get_session() as s:
        p = project_service.create(s, title="original", idea="গল্প")
        renamed = project_service.rename(s, p.id, "renamed")
        assert renamed.slug == "renamed"
        clone = project_service.duplicate(s, p.id)
        assert clone.id != p.id
        assert project_service.archive(s, p.id).status == "ARCHIVED"
        backup = project_service.backup(s, p.id)
        assert backup.exists() and backup.stat().st_size > 0
        restored = project_service.restore(s, backup)
        assert restored.id != p.id
        result = project_service.delete(s, clone.id, confirm=True)
        assert result["deleted"] == clone.id
        with pytest.raises(ValidationError):
            project_service.delete(s, p.id)
        assert project_service.list_projects(s, search="renamed")["total"] >= 1


def test_delete_project_with_full_document_tree():
    pid, _, _ = _project_with_story()
    with get_session() as s:
        result = project_service.delete(s, pid, confirm=True)
        assert result["deleted"] == pid
        assert s.get(Project, pid) is None


def test_path_safety_rejects_escaping_project():
    with pytest.raises(PathSafetyError):
        resolve("../../secrets.txt")
    with pytest.raises(ValidationError):
        project_service._safe_root("../evil")


# ----------------------------------------------------------------------
# Subtitles
# ----------------------------------------------------------------------
def test_subtitle_style_timing_and_segment_edit():
    pid, _, _ = _project_with_story()
    with get_session() as s:
        project = s.get(Project, pid)
        with pytest.raises(Exception):
            subtitle_service.regenerate(s, pid)  # no voice yet
        # Provide a measured-audio-like subtitle row manually.
        from app.models import Subtitle
        s.add(Subtitle(project_id=pid, segments_json=[
            {"index": 1, "start": 0.0, "end": 2.0, "text": "প্রথম লাইন", "speaker": "NARRATOR"},
            {"index": 2, "start": 2.1, "end": 4.0, "text": "দ্বিতীয় লাইন", "speaker": "CHAR_HERO"},
        ]))
        s.flush()
        style = subtitle_service.set_style(s, pid, {"font_size": 40, "speaker_labels": True})
        assert style["font_size"] == 40
        segs = subtitle_service.segments(s, pid)
        assert segs[0]["text"].startswith("NARRATOR")
        assert segs[0]["wrapped"]
        adjusted = subtitle_service.adjust_timing(s, pid, offset=1.0)
        assert adjusted.segments_json[0]["start"] == 1.0
        edited = subtitle_service.edit_segment(s, pid, 1, text="সম্পাদিত লাইন")
        assert edited.segments_json[0]["text"] == "সম্পাদিত লাইন"
        paths = subtitle_service.export_paths(s, pid)
        assert paths["srt_exists"] and paths["ass_exists"]


# ----------------------------------------------------------------------
# Audio library
# ----------------------------------------------------------------------
def test_audio_library_upload_rename_license_delete(tmp_path: Path):
    name = "unit_test_tone.wav"
    asset_service.upload_library("sfx", name, b"RIFF" + b"\x00" * 2048)
    assert any(i["name"] == name for i in asset_service.list_library("sfx"))
    asset_service.set_license("sfx", name, "CC0", True)
    licensed = next(i for i in asset_service.list_library("sfx") if i["name"] == name)
    assert licensed["licensing_verified"] and licensed["licensing_verified"] is True
    asset_service.rename_library("sfx", name, "unit_tone_renamed.wav")
    with pytest.raises(ValidationError):
        asset_service.delete_library("sfx", "unit_tone_renamed.wav")
    asset_service.delete_library("sfx", "unit_tone_renamed.wav", confirm=True)


# ----------------------------------------------------------------------
# Quality / flow / export / system / Veo
# ----------------------------------------------------------------------
def test_quality_voice_assignment_is_a_real_check():
    pid, _, _ = _project_with_story()
    with get_session() as s:
        from app.engines.quality_engine import QualityEngine
        from app.models import AudioAsset
        char = s.exec(select(Character).where(Character.project_id == pid)).first()
        s.add(AudioAsset(project_id=pid, kind="dialogue", speaker=char.char_key,
                         voice="bn-BD-NabanitaNeural", text_bn="কেমন আছেন?", duration=1.2, start_time=1.0))
        s.flush()
        report = QualityEngine(s).check(s.get(Project, pid))
        names = [c["check"] for c in report.failed + report.warnings + report.passed]
        assert "voice assignment" in names
        assert "voice continuity" in names


def test_flow_package_has_reference_checklist():
    pid, _, _ = _project_with_story()
    with get_session() as s:
        project = s.get(Project, pid)
        script = script_service.latest(s, pid)
        from app.pipeline.flow_package import export_package
        root = export_package(s, project, script)
        for required in (
            "00_START_HERE.html", "ALL_PROMPTS.md", "01_shot_list.csv", "manifest.json",
            "prompts", "character_refs", "environment_refs", "storyboard", "reference_checklist",
        ):
            assert (root / required).exists()
        checklists = list((root / "reference_checklist").glob("*.txt"))
        assert checklists and "WARNING" in checklists[0].read_text(encoding="utf-8")


def test_export_service_chapters_and_english_title():
    pid, _, _ = _project_with_story()
    with get_session() as s:
        project = s.get(Project, pid)
        settings_json = dict(project.settings_json or {})
        settings_json["title_en"] = "The Clever Boy"
        project.settings_json = settings_json
        s.add(project)
        result = export_service.build(s, project)
        metadata = json.loads((Path(result["export_dir"]) / "youtube_metadata.json").read_text(encoding="utf-8"))
        assert metadata["title_en"] == "The Clever Boy"
        assert "chapters" in metadata
        assert (Path(result["export_dir"]) / "production_report.json").exists()


def test_system_health_is_real():
    with get_session() as s:
        health = system_service.health(s)
        names = {c["name"] for c in health["checks"]}
        assert {"Python", "FFmpeg", "FFprobe", "Database", "Disk space"}.issubset(names)
        assert all(isinstance(c["ok"], bool) for c in health["checks"])


class _FakeVeo:
    name = "fake_veo"
    model = "veo-test"
    available = lambda self: True  # noqa: E731
    def start(self, request):
        from app.providers.veo.base import VeoJob
        return VeoJob(operation_id="op-1", status="RUNNING")
    def poll(self, operation_id):
        from app.providers.veo.base import VeoJob
        return VeoJob(operation_id=operation_id, status="COMPLETED", progress=100.0,
                      videos=[{"uri": "https://example.invalid/v.mp4"}], usage={"model": "veo-test"})
    def cancel(self, operation_id):
        return True
    def download(self, video, destination):
        destination.write_bytes(b"video")
        return destination


def test_veo_validation_and_job_persistence():
    from app.providers.veo.base import VideoRequest, VeoError
    with pytest.raises(VeoError):
        VideoRequest(prompt="", model="veo-test").validate()
    with pytest.raises(VeoError):
        VideoRequest(prompt="x", model="imagen-3").validate()
    pid, _, _ = _project_with_story()
    fake = _FakeVeo()
    with get_session() as s:
        job = veo_service.start(s, pid, "SCENE_001_SHOT_001",
                                VideoRequest(prompt="a cat", model="veo-test"), provider=fake)
        assert job.operation_id == "op-1"
        updated = veo_service.poll(s, job.id, provider=fake)
        assert updated.status == "COMPLETED"
        assert veo_service.status(provider=fake)["mode"] == "official_veo_api"


def test_last_shot_speaker_kept_in_shot_characters():
    """A dialogue speaker must never be omitted from the shot's character list."""
    pid, _, _ = _project_with_story()
    with get_session() as s:
        from app.schemas import ScriptDoc
        script = script_service.latest(s, pid)
        doc = ScriptDoc.model_validate(script.content_json)
        for scene in doc.scenes:
            for shot in scene.shots:
                for line in shot.dialogue:
                    assert line.speaker in shot.characters
