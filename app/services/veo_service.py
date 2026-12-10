"""Optional Veo job persistence. Flow manual mode is never affected by it."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from sqlmodel import Session, select

from ..models import GenerationJob, JobStatus, utcnow
from ..providers.veo.base import VideoRequest, VeoError, VeoJob, VeoProvider, get_veo
from .errors import NotFoundError, ValidationError

log = logging.getLogger(__name__)


def status(provider: Optional[VeoProvider] = None) -> dict:
    p = provider if provider is not None else get_veo()
    return {
        "mode": "official_veo_api" if p and p.available() else "flow_manual",
        "enabled": bool(p and p.available()),
        "model": getattr(p, "model", "veo-3.1-generate-preview") if p else "",
        "note": (
            "Optional. Uses the documented google-genai API only; requires the SDK, "
            "official credentials and explicit opt-in. Flow remains the default."
        ),
    }


def start(
    session: Session,
    project_id: str,
    shot_key: str,
    request: VideoRequest,
    provider: Optional[VeoProvider] = None,
) -> GenerationJob:
    p = provider if provider is not None else get_veo()
    if p is None or not p.available():
        raise ValidationError(
            "Official Veo API is not configured. Install google-genai, set GEMINI_API_KEY "
            "and opt in with BSVF_VIDEO_PROVIDER=veo; otherwise use Flow manual mode."
        )
    try:
        request.validate()
        job = p.start(request)
    except VeoError as exc:
        raise ValidationError(str(exc)) from exc
    row = GenerationJob(
        project_id=project_id, shot_key=shot_key, kind="video", stage="veo",
        provider=p.name, model=request.model, operation_id=job.operation_id,
        status=JobStatus.QUEUED.value, message="submitted to official Veo API",
        request_json={
            "prompt": request.prompt, "model": request.model,
            "duration_seconds": request.duration_seconds,
            "aspect_ratio": request.aspect_ratio, "resolution": request.resolution,
            "negative_prompt": request.negative_prompt,
            "reference_images": [str(p) for p in request.reference_images],
            "shot_key": shot_key,
        },
        response_json={"status": job.status, "usage": job.usage},
    )
    session.add(row)
    session.flush()
    return row


def poll(
    session: Session, job_id: str, provider: Optional[VeoProvider] = None
) -> GenerationJob:
    row = session.get(GenerationJob, job_id)
    if row is None:
        raise NotFoundError("Veo job not found")
    p = provider if provider is not None else get_veo()
    if p is None:
        raise ValidationError("Veo adapter is not configured")
    try:
        job: VeoJob = p.poll(row.operation_id)
    except VeoError as exc:
        raise ValidationError(str(exc)) from exc
    row.status = job.status if job.status in {s.value for s in JobStatus} else JobStatus.FAILED.value
    row.progress = job.progress
    row.message = "videos ready" if job.videos else (job.error or "polling")
    row.error = job.error
    row.response_json = {
        "status": job.status, "videos": job.videos, "usage": job.usage,
        "operation_id": job.operation_id,
    }
    row.updated_at = utcnow()
    session.add(row)
    session.flush()
    return row


def download(
    session: Session, job_id: str, destination: Path, provider: Optional[VeoProvider] = None
) -> Path:
    row = session.get(GenerationJob, job_id)
    if row is None:
        raise NotFoundError("Veo job not found")
    videos = (row.response_json or {}).get("videos") or []
    if not videos:
        raise ValidationError("this Veo operation has no completed video yet")
    p = provider if provider is not None else get_veo()
    if p is None:
        raise ValidationError("Veo adapter is not configured")
    try:
        return p.download(videos[0], destination)
    except VeoError as exc:
        raise ValidationError(str(exc)) from exc
