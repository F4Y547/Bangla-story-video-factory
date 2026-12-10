"""Tests for management REST endpoints backed by the shared services."""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import select

from app.api.management_routes import router as management_router
from app.api.routes import router as production_router
from app.db import get_session
from app.models import Character, Shot, Subtitle
from app.services import script_service


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(production_router)
    app.include_router(management_router)
    return TestClient(app)


def _project_with_script(client: TestClient) -> tuple[str, str, str, str]:
    pid = client.post("/api/projects", json={"idea": "এক বুদ্ধিমান ছেলে", "genre": "folk_comedy", "target_minutes": 3}).json()["id"]
    story = client.post("/api/stories/generate", json={"project_id": pid, "target_minutes": 3})
    sid = story.json()["story_id"]
    client.post(f"/api/stories/{sid}/approve")
    client.post("/api/scripts/generate", json={"project_id": pid})
    script_id = client.get(f"/api/projects/{pid}").json()["script"]["id"]
    with get_session() as s:
        shot_id = s.exec(select(Shot).where(Shot.project_id == pid)).first().id
    return pid, sid, script_id, shot_id


def test_health_and_video_provider_status():
    client = _client()
    health = client.get("/api/system/health")
    assert health.status_code == 200
    assert any(c["name"] == "FFmpeg" for c in health.json()["checks"])
    assert client.get("/api/video-provider/status").json()["mode"] == "flow_manual"


def test_project_update_duplicate_archive_and_delete():
    client = _client()
    pid = client.post("/api/projects", json={"title": "api", "idea": "গল্প"}).json()["id"]
    updated = client.patch(f"/api/projects/{pid}", json={"title": "renamed", "title_en": "Renamed"})
    assert updated.status_code == 200 and updated.json()["project"]["title"] == "renamed"
    clone = client.post(f"/api/projects/{pid}/duplicate")
    assert clone.status_code == 200 and clone.json()["id"] != pid
    assert client.post(f"/api/projects/{pid}/archive").json()["status"] == "ARCHIVED"
    assert client.post(f"/api/projects/{pid}/unarchive").json()["status"] == "PENDING"
    assert client.delete(f"/api/projects/{clone.json()['id']}").status_code == 400
    assert client.delete(f"/api/projects/{clone.json()['id']}?confirm=true").status_code == 200
    backup = client.post(f"/api/projects/{pid}/backup")
    assert backup.status_code == 200
    restored = client.post("/api/backups/restore", params={"filename": backup.json()["path"], "title": "restored"})
    assert restored.status_code == 200


def test_story_edit_versions_reject_and_regenerate():
    client = _client()
    pid, sid, _, _ = _project_with_script(client)
    edited = client.patch(f"/api/stories/{sid}", json={"title": "সম্পাদিত"})
    assert edited.status_code == 200 and edited.json()["version"] == 2
    assert client.get(f"/api/stories/{sid}/versions", params={"project_id": pid}).json()["items"]
    assert client.post(f"/api/stories/{sid}/reject").json()["approval"] == "REJECTED"
    assert client.post(f"/api/stories/{sid}/expand").status_code == 200
    assert client.post(f"/api/stories/{sid}/shorten").status_code == 200
    assert client.post(f"/api/stories/{sid}/rewrite", json={"index": 0}).status_code == 200
    assert client.post(f"/api/stories/{sid}/improve-dialogue").status_code == 200
    assert client.post(f"/api/stories/{sid}/restore").status_code == 200


def test_script_scene_shot_editing_endpoints():
    client = _client()
    _, _, script_id, shot_id = _project_with_script(client)
    assert client.patch(f"/api/scripts/{script_id}/shots/{shot_id}", json={"action": "new action"}).status_code == 200
    added = client.post(f"/api/scripts/{script_id}/scenes")
    assert added.status_code == 200
    scene_id = added.json()["scene"]["scene_id"]
    shot = client.post(f"/api/scripts/{script_id}/scenes/{scene_id}/shots")
    assert shot.status_code == 200
    new_shot = shot.json()["shot"]["shot_id"]
    assert client.patch(f"/api/scripts/{script_id}/scenes/{scene_id}", json={"title": "নতুন"}).status_code == 200
    assert client.post(f"/api/scripts/{script_id}/scenes/{scene_id}/duplicate").status_code == 200
    assert client.post(f"/api/scripts/{script_id}/shots/{new_shot}/regenerate").status_code == 200
    spare = client.post(f"/api/scripts/{script_id}/scenes/{scene_id}/shots").json()["shot"]["shot_id"]
    assert client.delete(f"/api/scripts/{script_id}/shots/{new_shot}").status_code == 400
    assert client.delete(f"/api/scripts/{script_id}/shots/{new_shot}?confirm=true").status_code == 200
    with get_session() as s:
        scenes = [x.scene_id for x in script_service.load_doc(script_service.get(s, script_id)).scenes]
    assert client.post(f"/api/scripts/{script_id}/scenes/reorder", json={"ordered_ids": list(reversed(scenes))}).status_code == 200


def test_character_and_environment_endpoints():
    client = _client()
    pid, _, _, _ = _project_with_script(client)
    chars = client.get(f"/api/projects/{pid}/characters")
    assert chars.status_code == 200 and chars.json()["items"]
    char_id = chars.json()["items"][0]["id"]
    assert client.patch(f"/api/characters/{char_id}", json={"outfit": "নীল পাঞ্জাবি"}).status_code == 200
    assert client.post(f"/api/characters/{char_id}/voice", json={"voice": "bn-BD-NabanitaNeural"}).status_code == 200
    prompts = client.get(f"/api/characters/{char_id}/reference-prompts")
    assert prompts.status_code == 200 and "front" in prompts.json()["prompts"]
    assert client.get(f"/api/projects/{pid}/character-consistency").status_code == 200
    created = client.post(f"/api/projects/{pid}/environments", params={"name": "বাজার"})
    assert created.status_code == 200
    env_id = created.json()["id"]
    assert client.patch(f"/api/environments/{env_id}", json={"props": ["basket"]}).status_code == 200
    assert "ENVIRONMENT REFERENCE" in client.get(f"/api/environments/{env_id}/reference-prompt").json()["prompt"]
    assert client.delete(f"/api/environments/{env_id}").status_code == 400
    assert client.delete(f"/api/environments/{env_id}?confirm=true").status_code == 200


def test_subtitle_editing_endpoints():
    client = _client()
    pid, _, _, _ = _project_with_script(client)
    with get_session() as s:
        s.add(Subtitle(project_id=pid, segments_json=[
            {"index": 1, "start": 0.0, "end": 2.0, "text": "নমস্কার", "speaker": "NARRATOR"},
        ]))
        s.flush()
    segs = client.get(f"/api/projects/{pid}/subtitles")
    assert segs.status_code == 200 and segs.json()["segments"]
    style = client.patch(f"/api/projects/{pid}/subtitles/style", json={"font_size": 42, "speaker_labels": True})
    assert style.status_code == 200 and style.json()["style"]["font_size"] == 42
    assert client.post(f"/api/projects/{pid}/subtitles/adjust", json={"offset": 1.0}).status_code == 200
    assert client.patch(f"/api/projects/{pid}/subtitles/segments/1", json={"text": "সম্পাদিত"}).status_code == 200
    exported = client.get(f"/api/projects/{pid}/subtitles/export")
    assert exported.status_code == 200 and exported.json()["srt_exists"]


def test_take_and_job_endpoints():
    client = _client()
    pid, _, _, _ = _project_with_script(client)
    assert client.get(f"/api/projects/{pid}/takes").status_code == 200
    assert client.get("/api/generation/jobs", params={"project_id": pid}).status_code == 200
    assert client.get(f"/api/render-history/{pid}").status_code == 200
    assert client.post("/api/generation/jobs/not-a-job/cancel").status_code == 404


def test_audio_library_upload_and_license():
    client = _client()
    upload = client.post(
        "/api/audio-library", params={"kind": "sfx", "name": "api_tone.wav"},
        files={"file": ("tone.wav", b"RIFF" + b"\x00" * 1024, "audio/wav")},
    )
    assert upload.status_code == 200
    assert any(i["name"] == "api_tone.wav" for i in client.get("/api/audio-library", params={"kind": "sfx"}).json()["items"])
    lic = client.post("/api/audio-library/license", json={"kind": "sfx", "name": "api_tone.wav", "license": "CC0", "verified": True})
    assert lic.status_code == 200
    assert client.delete("/api/audio-library/sfx/api_tone.wav").status_code == 400
    assert client.delete("/api/audio-library/sfx/api_tone.wav?confirm=true").status_code == 200
