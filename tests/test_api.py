"""REST API tests against the real router and a real database."""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import router


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_project_crud_and_story_generation():
    client = _client()
    created = client.post(
        "/api/projects",
        json={"idea": "এক গ্রামের বুদ্ধিমান ছেলে", "genre": "folk_comedy", "target_minutes": 3},
    )
    assert created.status_code == 200
    project_id = created.json()["id"]

    listed = client.get("/api/projects").json()
    assert any(p["id"] == project_id for p in listed)

    story = client.post(
        "/api/stories/generate",
        json={"project_id": project_id, "idea": "এক গ্রামের বুদ্ধিমান ছেলে", "genre": "folk_comedy", "target_minutes": 3},
    )
    assert story.status_code == 200
    assert story.json()["scenes"] >= 5

    detail = client.get(f"/api/projects/{project_id}").json()
    assert detail["story"]["approval"] == "PENDING"

    approved = client.post(f"/api/stories/{detail['story']['id']}/approve")
    assert approved.json()["approval"] == "APPROVED"

    script = client.post("/api/scripts/generate", json={"project_id": project_id})
    assert script.status_code == 200
    assert script.json()["shots"] > 0


def test_prompts_and_shot_lookup():
    client = _client()
    project_id = client.post("/api/projects", json={"idea": "রহস্য গল্প", "genre": "mystery"}).json()["id"]
    client.post("/api/stories/generate", json={"project_id": project_id, "genre": "mystery", "target_minutes": 3})
    client.post("/api/scripts/generate", json={"project_id": project_id})
    prompts = client.post(f"/api/prompts/generate?target=flow", json={"project_id": project_id})
    assert prompts.status_code == 200
    assert prompts.json()["prompts"] > 0

    from sqlmodel import select

    from app.db import get_session
    from app.models import Shot

    with get_session() as session:
        shot = session.exec(select(Shot).where(Shot.project_id == project_id)).first()
        shot_id = shot.id
    response = client.get(f"/api/shots/{shot_id}/prompt")
    assert response.status_code == 200
    assert "VISUAL STYLE" in response.json()["positive"]


def test_render_requires_clips():
    client = _client()
    project_id = client.post("/api/projects", json={"idea": "গল্প"}).json()["id"]
    client.post("/api/stories/generate", json={"project_id": project_id})
    client.post("/api/scripts/generate", json={"project_id": project_id})
    assembled = client.post("/api/timeline/assemble", json={"project_id": project_id})
    assert assembled.status_code == 400
    assert "clip" in assembled.json()["detail"].lower()


def test_unknown_project_returns_404():
    client = _client()
    assert client.get("/api/projects/does-not-exist").status_code == 404
    assert client.post("/api/scripts/generate", json={"project_id": "nope"}).status_code == 404


def test_quality_report_absent_then_present():
    client = _client()
    project_id = client.post("/api/projects", json={"idea": "গল্প"}).json()["id"]
    assert client.get(f"/api/projects/{project_id}/quality-report").status_code == 404
    client.post("/api/quality/check", json={"project_id": project_id})
    report = client.get(f"/api/projects/{project_id}/quality-report")
    assert report.status_code == 200
    assert report.json()["production_ready"] is False
