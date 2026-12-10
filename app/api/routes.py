"""REST API (PRD section 11).

Heavy stages (voice, render, QC) return a job id and run on the job manager.
Fast stages run inline and return their result. Every endpoint validates input
and returns structured errors - no endpoint reports success without artefacts.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, UploadFile, File, Form
from pydantic import BaseModel, Field
from sqlmodel import select

from ..db import get_session
from ..editor import clip_manager, export_manager, timeline
from ..editor.clip_manager import ClipImportError, ClipManager
from ..engines import prompt_engine, script_engine, story_engine
from ..engines.prompt_engine import prompts_for_project
from ..engines.quality_engine import QualityEngine
from ..models import (
    ApprovalState,
    GenerationJob,
    Project,
    QualityReport,
    RenderJob,
    Script,
    Shot,
    Story,
    VideoAsset,
    utcnow,
)
from ..paths import ProjectPaths, resolve, slugify
from ..pipeline.job_manager import get_job_manager
from ..pipeline.production import PipelineError, ProductionPipeline, checkpoint_status
from ..schemas import StoryRequest
from ..services import ServiceError, script_service, story_service

router = APIRouter(prefix="/api", tags=["production"])


# ----------------------------------------------------------------------
# Schemas
# ----------------------------------------------------------------------
class ProjectCreate(BaseModel):
    title: str = ""
    idea: str = ""
    genre: str = "folk_comedy"
    target_minutes: int = Field(default=4, ge=1, le=15)
    export_profile: str = "youtube_1080p"
    num_characters: int = Field(default=3, ge=2, le=8)


class StoryGenerateRequest(BaseModel):
    project_id: str
    idea: str = ""
    genre: str = "folk_comedy"
    target_minutes: int = 4
    num_characters: int = 3
    humor_level: str = "medium"
    emotional_intensity: str = "medium"
    complexity: str = "standard"
    ending_type: str = "twist"
    moral: str = ""
    cultural_setting: str = "rural_bengal"
    age_suitability: str = "family"


class RenderRequest(BaseModel):
    project_id: str
    profile: str = "youtube_1080p"
    quality: str = "standard"
    music_path: str = ""


class IdRequest(BaseModel):
    project_id: str


# ----------------------------------------------------------------------
# Projects
# ----------------------------------------------------------------------
@router.post("/projects")
def create_project(body: ProjectCreate) -> dict:
    with get_session() as session:
        project = Project(
            title=body.title or "",
            slug=slugify(body.title or body.idea or "project"),
            idea=body.idea,
            genre=body.genre,
            target_minutes=body.target_minutes,
            export_profile=body.export_profile,
        )
        session.add(project)
        session.flush()
        ProjectPaths(project.id).ensure()
        return {"id": project.id, "slug": project.slug}


@router.get("/projects")
def list_projects() -> list[dict]:
    with get_session() as session:
        rows = session.exec(select(Project).order_by(Project.created_at.desc())).all()
        return [
            {
                "id": p.id,
                "title": p.title,
                "status": p.status,
                "stage": p.current_stage,
                "created_at": p.created_at.isoformat(),
            }
            for p in rows
        ]


@router.get("/projects/{project_id}")
def get_project(project_id: str) -> dict:
    with get_session() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(404, "project not found")
        story = story_engine.latest_story(session, project_id)
        script = script_engine.latest_script(session, project_id)
        return {
            "project": project.model_dump(mode="json"),
            "stages": checkpoint_status(session, project_id),
            "story": {"id": story.id, "title": story.title, "approval": story.approval} if story else None,
            "script": {
                "id": script.id,
                "approval": script.approval,
                "duration": script.content_json.get("total_duration"),
            } if script else None,
        }


# ----------------------------------------------------------------------
# Story / script
# ----------------------------------------------------------------------
@router.post("/stories/generate")
def generate_story(body: StoryGenerateRequest) -> dict:
    with get_session() as session:
        project = session.get(Project, body.project_id)
        if project is None:
            raise HTTPException(404, "project not found")
        req = StoryRequest(
            idea=body.idea or project.idea,
            genre=body.genre,
            target_minutes=body.target_minutes,
            num_characters=body.num_characters,
            humor_level=body.humor_level,  # type: ignore[arg-type]
            emotional_intensity=body.emotional_intensity,  # type: ignore[arg-type]
            complexity=body.complexity,  # type: ignore[arg-type]
            ending_type=body.ending_type,  # type: ignore[arg-type]
            moral=body.moral,
            cultural_setting=body.cultural_setting,
            age_suitability=body.age_suitability,
        )
        try:
            result = ProductionPipeline(session).stage_story(project, req)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(500, f"story generation failed: {exc}") from exc
        return result


@router.post("/stories/{story_id}/approve")
def approve_story(story_id: str, project_id: str = "") -> dict:
    with get_session() as session:
        try:
            story = story_service.approve(session, story_id)
        except ServiceError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc
        if project_id and story.project_id != project_id:
            raise HTTPException(404, "story not found in this project")
        return {"id": story.id, "approval": story.approval, "approved_at": story.approved_at.isoformat() if story.approved_at else None}


@router.post("/scripts/generate")
def generate_script(body: IdRequest) -> dict:
    with get_session() as session:
        project = session.get(Project, body.project_id)
        if project is None:
            raise HTTPException(404, "project not found")
        try:
            return ProductionPipeline(session).stage_script(project)
        except PipelineError as exc:
            raise HTTPException(400, str(exc)) from exc


@router.post("/scripts/{script_id}/approve")
def approve_script(script_id: str, project_id: str = "") -> dict:
    with get_session() as session:
        try:
            script = script_service.approve(session, script_id)
        except ServiceError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc
        if project_id and script.project_id != project_id:
            raise HTTPException(404, "script not found in this project")
        return {"id": script.id, "approval": script.approval, "approved_at": script.approved_at.isoformat() if script.approved_at else None}


@router.post("/characters/generate")
def generate_characters(body: IdRequest) -> dict:
    with get_session() as session:
        project = session.get(Project, body.project_id)
        if project is None:
            raise HTTPException(404, "project not found")
        return ProductionPipeline(session).stage_characters(project)


@router.post("/storyboards/generate")
def generate_storyboard(body: IdRequest) -> dict:
    with get_session() as session:
        project = session.get(Project, body.project_id)
        if project is None:
            raise HTTPException(404, "project not found")
        return ProductionPipeline(session).stage_storyboard(project)


@router.post("/prompts/generate")
def generate_prompts(body: IdRequest, target: str = "flow") -> dict:
    with get_session() as session:
        project = session.get(Project, body.project_id)
        if project is None:
            raise HTTPException(404, "project not found")
        return ProductionPipeline(session).stage_prompts(project, target)


@router.get("/shots/{shot_id}/prompt")
def get_shot_prompt(shot_id: str, target: str = "flow") -> dict:
    with get_session() as session:
        shot = session.get(Shot, shot_id)
        if shot is None:
            raise HTTPException(404, "shot not found")
        prompts = prompts_for_project(session, shot.project_id, target)
        prompt = next((p for p in prompts if p.shot_key == shot.shot_key), None)
        if prompt is None:
            raise HTTPException(404, "no prompt generated for this shot yet")
        return {
            "shot_key": prompt.shot_key,
            "version": prompt.version,
            "positive": prompt.positive,
            "negative": prompt.negative,
            "start_frame": prompt.start_frame,
            "end_frame": prompt.end_frame,
            "validation_notes": prompt.validation_notes,
        }


# ----------------------------------------------------------------------
# Generation jobs
# ----------------------------------------------------------------------
@router.post("/generation/submit")
def submit_generation(body: IdRequest, stage: str = "flow_package") -> dict:
    """Flow-assisted mode: this prepares the package; it does not call Flow."""
    if stage not in {"flow_package", "prompts"}:
        raise HTTPException(400, f"unsupported generation stage: {stage}")
    with get_session() as session:
        project = session.get(Project, body.project_id)
        if project is None:
            raise HTTPException(404, "project not found")

    def job(progress):
        with get_session() as s:
            p = s.get(Project, body.project_id)
            pipe = ProductionPipeline(s, progress=progress)
            if stage == "flow_package":
                return pipe.stage_flow_package(p)
            if stage == "prompts":
                return pipe.stage_prompts(p, "flow")
            raise PipelineError(f"unsupported generation stage: {stage}")

    row = get_job_manager().submit(body.project_id, stage, job)
    return {"job_id": row.id, "status": row.status, "note": "Flow is operated by a human; no browser automation is used"}


@router.get("/generation/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    with get_session() as session:
        job = session.get(GenerationJob, job_id)
        if job is None:
            raise HTTPException(404, "job not found")
        return {
            "id": job.id,
            "stage": job.stage,
            "status": job.status,
            "progress": job.progress,
            "message": job.message,
            "error": job.error,
            "attempts": job.attempts,
            "result": job.response_json,
        }


@router.post("/generation/jobs/{job_id}/retry")
def retry_job(job_id: str) -> dict:
    with get_session() as session:
        job = session.get(GenerationJob, job_id)
        if job is None:
            raise HTTPException(404, "job not found")
        if job.status in ("RUNNING", "QUEUED"):
            raise HTTPException(409, "job is still active")
        stage = job.stage
        project_id = job.project_id

    # Only stages with a validated dispatcher may be retried. Building a method
    # name from untrusted stored text is unsafe and silently broke some retries.
    allowed = {
        "story", "script", "characters", "storyboard", "prompts", "flow_package",
        "voice", "subtitles", "timeline", "render", "qc", "run_auto",
    }
    if stage not in allowed:
        raise HTTPException(400, f"stage {stage} cannot be retried automatically")

    request = dict(job.request_json or {})

    def run(progress):
        with get_session() as s:
            p = s.get(Project, project_id)
            if p is None:
                raise PipelineError("project no longer exists")
            pipe = ProductionPipeline(s, progress=progress)
            if stage == "timeline":
                return pipe.build_timeline(
                    p, profile=request.get("profile"),
                    music=Path(request["music"]) if request.get("music") else None,
                )
            fn = getattr(pipe, f"stage_{stage}", None)
            if fn is None:
                raise PipelineError(f"stage {stage} cannot be retried automatically")
            if stage == "story":
                try:
                    req = StoryRequest.model_validate(request) if request else StoryRequest(
                        idea=p.idea, genre=p.genre, target_minutes=p.target_minutes
                    )
                except Exception as exc:  # noqa: BLE001
                    req = StoryRequest(idea=p.idea, genre=p.genre, target_minutes=p.target_minutes)
                return fn(p, req)
            if stage == "prompts":
                return fn(p, request.get("target", "flow"))
            if stage == "render":
                return fn(
                    p, profile=request.get("profile", p.export_profile),
                    quality=request.get("quality", "standard"),
                    music=Path(request["music"]) if request.get("music") else None,
                )
            return fn(p)

    new = get_job_manager().submit(project_id, stage, run, request=request)
    return {"job_id": new.id, "status": new.status, "retried_from": job_id}


@router.post("/generation/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> dict:
    with get_session() as session:
        job = session.get(GenerationJob, job_id)
        if job is None:
            raise HTTPException(404, "job not found")
    return {"job_id": job_id, "cancelled": get_job_manager().cancel(job_id)}


@router.get("/generation/jobs")
def list_jobs(project_id: str = "", limit: int = 50) -> dict:
    from datetime import datetime, timezone
    with get_session() as session:
        query = select(GenerationJob)
        if project_id:
            query = query.where(GenerationJob.project_id == project_id)
        rows = session.exec(query.order_by(GenerationJob.created_at.desc()).limit(min(200, max(1, limit)))).all()
        now = datetime.now(timezone.utc)
        return {
            "items": [
                {
                    "id": j.id, "project_id": j.project_id, "stage": j.stage,
                    "status": j.status, "progress": j.progress, "message": j.message,
                    "error": j.error, "attempts": j.attempts,
                    "elapsed_seconds": round((j.updated_at - j.created_at).total_seconds(), 1),
                    "created_at": j.created_at.isoformat(),
                }
                for j in rows
            ]
        }


@router.get("/render-history/{project_id}")
def render_history(project_id: str) -> dict:
    with get_session() as session:
        rows = session.exec(
            select(RenderJob).where(RenderJob.project_id == project_id)
            .order_by(RenderJob.created_at.desc())
        ).all()
        return {
            "items": [
                {
                    "id": r.id, "status": r.status, "progress": r.progress,
                    "profile": r.export_profile, "output": r.output_path,
                    "error": r.error, "created_at": r.created_at.isoformat(),
                }
                for r in rows
            ]
        }


# ----------------------------------------------------------------------
# Assets
# ----------------------------------------------------------------------
@router.post("/assets/import")
async def import_asset(
    project_id: str = Form(...),
    shot_key: str = Form(""),
    file: UploadFile = File(...),
) -> dict:
    if not file.filename:
        raise HTTPException(400, "no filename")
    safe_name = Path(file.filename).name
    with get_session() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(404, "project not found")
        tmp_dir = ProjectPaths(project_id).ensure().imports
        tmp_path = tmp_dir / safe_name
        with tmp_path.open("wb") as fh:
            shutil.copyfileobj(file.file, fh)
        try:
            asset = ClipManager(session).import_clip(project, tmp_path, shot_key=shot_key or None)
        except ClipImportError as exc:
            tmp_path.unlink(missing_ok=True)
            raise HTTPException(400, str(exc)) from exc
        return {
            "asset_id": asset.id,
            "shot_key": asset.shot_key,
            "take": asset.take,
            "duration": asset.duration,
            "resolution": f"{asset.width}x{asset.height}",
            "selected": asset.selected,
        }


@router.get("/assets")
def list_assets(project_id: str) -> dict:
    with get_session() as session:
        assets = session.exec(
            select(VideoAsset).where(VideoAsset.project_id == project_id).order_by(VideoAsset.shot_key)
        ).all()
        return {
            "clips": [
                {
                    "id": a.id,
                    "shot_key": a.shot_key,
                    "take": a.take,
                    "duration": a.duration,
                    "source": a.source,
                    "selected": a.selected,
                    "path": a.file_path,
                }
                for a in assets
            ]
        }


# ----------------------------------------------------------------------
# Voice, subtitles, timeline, render, QC
# ----------------------------------------------------------------------
@router.post("/voice/generate")
def generate_voice(body: IdRequest) -> dict:
    project_id = body.project_id
    with get_session() as session:
        if session.get(Project, project_id) is None:
            raise HTTPException(404, "project not found")

    def job(progress):
        with get_session() as s:
            p = s.get(Project, project_id)
            return ProductionPipeline(s, progress=progress).stage_voice(p)

    row = get_job_manager().submit(project_id, "voice", job, request={})
    return {"job_id": row.id, "status": row.status}


@router.post("/subtitles/generate")
def generate_subtitles(body: IdRequest) -> dict:
    with get_session() as session:
        project = session.get(Project, body.project_id)
        if project is None:
            raise HTTPException(404, "project not found")
        try:
            return ProductionPipeline(session).stage_subtitles(project)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc


@router.post("/timeline/assemble")
def assemble_timeline(body: IdRequest) -> dict:
    with get_session() as session:
        project = session.get(Project, body.project_id)
        if project is None:
            raise HTTPException(404, "project not found")
        try:
            plan = ProductionPipeline(session).build_timeline(project)
        except timeline.TimelineError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"clips": len(plan.clips), "duration": plan.total_duration, "profile": plan.profile}


@router.post("/render")
def start_render(body: RenderRequest) -> dict:
    project_id = body.project_id
    from ..config import EXPORT_PROFILES
    if body.profile not in EXPORT_PROFILES:
        raise HTTPException(400, f"unknown export profile: {body.profile}")
    if body.quality not in {"draft", "standard", "premium", "high", "maximum"}:
        raise HTTPException(400, f"unknown render quality: {body.quality}")
    with get_session() as session:
        if session.get(Project, project_id) is None:
            raise HTTPException(404, "project not found")

    def job(progress):
        with get_session() as s:
            p = s.get(Project, project_id)
            return ProductionPipeline(s, progress=progress).stage_render(
                p, profile=body.profile, quality=body.quality,
                music=Path(body.music_path) if body.music_path else None,
            )

    row = get_job_manager().submit(
        project_id, "render", job,
        request={"profile": body.profile, "quality": body.quality, "music": body.music_path},
    )
    return {"job_id": row.id, "status": row.status}


@router.get("/render/{render_job_id}")
def get_render(render_job_id: str) -> dict:
    with get_session() as session:
        job = session.get(RenderJob, render_job_id)
        if job is None:
            raise HTTPException(404, "render job not found")
        return {
            "id": job.id,
            "status": job.status,
            "progress": job.progress,
            "output": job.output_path,
            "error": job.error,
        }


@router.post("/quality/check")
def run_quality_check(body: IdRequest) -> dict:
    with get_session() as session:
        project = session.get(Project, body.project_id)
        if project is None:
            raise HTTPException(404, "project not found")
        return ProductionPipeline(session).stage_qc(project)


@router.get("/projects/{project_id}/quality-report")
def get_quality_report(project_id: str) -> dict:
    with get_session() as session:
        report = session.exec(
            select(QualityReport)
            .where(QualityReport.project_id == project_id)
            .order_by(QualityReport.created_at.desc())
        ).first()
        if report is None:
            raise HTTPException(404, "no quality report yet")
        return {
            "id": report.id,
            "production_ready": report.production_ready,
            "needs_review": report.needs_review,
            "passed": report.passed,
            "failed": report.failed,
            "warnings": report.warnings,
            "created_at": report.created_at.isoformat(),
        }


@router.get("/exports/{project_id}")
def get_exports(project_id: str) -> dict:
    with get_session() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(404, "project not found")
        return export_manager.export_bundle(session, project)
