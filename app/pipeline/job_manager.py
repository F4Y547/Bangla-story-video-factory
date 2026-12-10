"""Persistent background job manager.

Long tasks (TTS, rendering, QC) run in worker threads so the UI stays responsive.
Every job is a database row, so the queue survives a restart: jobs left RUNNING by
a crash are marked interrupted on startup and can be retried by the user.

The production deployment path is Celery + Redis; this in-process manager keeps
the same interface so swapping it does not touch the pipeline.
"""
from __future__ import annotations

import contextvars
import logging
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable, Optional

from sqlmodel import select

from ..db import get_session
from ..models import GenerationJob, JobStatus, Project, utcnow

log = logging.getLogger(__name__)

ProgressFn = Callable[[float, str], None]
JobFn = Callable[[ProgressFn], dict]


@dataclass
class RunningJob:
    job_id: str
    cancel: threading.Event


class JobManager:
    def __init__(self, max_workers: int = 2):
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="bsvf-job")
        self._running: dict[str, RunningJob] = {}
        self._lock = threading.Lock()
        self._project_locks: dict[str, threading.Lock] = {}

    def _project_lock(self, project_id: str) -> threading.Lock:
        """Serialise jobs that share a project's files and output directory."""
        with self._lock:
            return self._project_locks.setdefault(project_id, threading.Lock())

    # ------------------------------------------------------------------
    def recover_interrupted(self) -> int:
        """Mark jobs that were RUNNING/QUEUED when the process died."""
        with get_session() as session:
            rows = session.exec(
                select(GenerationJob).where(
                    GenerationJob.status.in_([JobStatus.RUNNING.value, JobStatus.QUEUED.value])  # type: ignore[attr-defined]
                )
            ).all()
            for row in rows:
                row.status = JobStatus.FAILED.value
                row.error = "interrupted by application restart; safe to retry"
                row.updated_at = utcnow()
                session.add(row)
            return len(rows)

    # ------------------------------------------------------------------
    def submit(
        self,
        project_id: str,
        stage: str,
        fn: JobFn,
        kind: str = "stage",
        provider: str = "local",
        model: str = "",
        idempotency_key: str = "",
        request: Optional[dict] = None,
    ) -> GenerationJob:
        if idempotency_key:
            with get_session() as session:
                existing = session.exec(
                    select(GenerationJob).where(
                        GenerationJob.idempotency_key == idempotency_key,
                        GenerationJob.status.in_(
                            [JobStatus.QUEUED.value, JobStatus.RUNNING.value]  # type: ignore[attr-defined]
                        ),
                    )
                ).first()
                if existing:
                    return existing

        with get_session() as session:
            job = GenerationJob(
                project_id=project_id,
                kind=kind,
                stage=stage,
                provider=provider,
                model=model,
                idempotency_key=idempotency_key,
                request_json=request or {},
                status=JobStatus.QUEUED.value,
                message="queued",
            )
            session.add(job)
            session.flush()
            job_id = job.id

        cancel = threading.Event()
        with self._lock:
            self._running[job_id] = RunningJob(job_id=job_id, cancel=cancel)

        self._executor.submit(self._run, job_id, project_id, stage, fn, cancel)
        with get_session() as session:
            return session.get(GenerationJob, job_id)

    # ------------------------------------------------------------------
    def _run(self, job_id: str, project_id: str, stage: str, fn: JobFn, cancel: threading.Event) -> None:
        # Let the submitting request finish its short write transaction before we
        # open another one; SQLite allows only one writer at a time.
        time.sleep(0.15)

        def progress(pct: float, msg: str = "") -> None:
            if cancel.is_set():
                raise JobCancelled()
            with get_session() as session:
                job = session.get(GenerationJob, job_id)
                if job is None:
                    return
                job.progress = round(max(0.0, min(100.0, pct)), 2)
                if msg:
                    job.message = msg
                job.updated_at = utcnow()
                session.add(job)

        started = time.time()
        if cancel.is_set():
            with get_session() as session:
                job = session.get(GenerationJob, job_id)
                if job:
                    job.status = JobStatus.CANCELLED.value
                    job.message = "cancelled before start"
                    job.updated_at = utcnow()
                    session.add(job)
            with self._lock:
                self._running.pop(job_id, None)
            return

        with get_session() as session:
            job = session.get(GenerationJob, job_id)
            if job is None:
                return
            job.status = JobStatus.RUNNING.value
            job.message = "running"
            job.attempts += 1
            session.add(job)

        token = _current_cancel.set(cancel)
        try:
            # One job per project at a time: renders, voice and clip writes share
            # the same directories and would otherwise race.
            with self._project_lock(project_id):
                raise_if_cancelled()
                result = fn(progress)
            with get_session() as session:
                job = session.get(GenerationJob, job_id)
                if job:
                    job.status = JobStatus.COMPLETED.value
                    job.progress = 100.0
                    job.message = "completed"
                    job.response_json = result or {}
                    job.updated_at = utcnow()
                    session.add(job)
                    project = session.get(Project, project_id)
                    if project:
                        project.current_stage = stage
                        project.updated_at = utcnow()
                        session.add(project)
            log.info("job %s (%s) completed in %.1fs", job_id, stage, time.time() - started)
        except JobCancelled:
            with get_session() as session:
                job = session.get(GenerationJob, job_id)
                if job:
                    job.status = JobStatus.CANCELLED.value
                    job.message = "cancelled by user"
                    job.updated_at = utcnow()
                    session.add(job)
        except Exception as exc:  # noqa: BLE001 - surfaced to the user
            log.error("job %s (%s) failed: %s", job_id, stage, exc)
            log.debug(traceback.format_exc())
            with get_session() as session:
                job = session.get(GenerationJob, job_id)
                if job:
                    job.status = JobStatus.FAILED.value
                    job.error = f"{type(exc).__name__}: {exc}"
                    job.message = "failed"
                    job.updated_at = utcnow()
                    session.add(job)
                project = session.get(Project, project_id)
                if project:
                    project.status = JobStatus.FAILED.value
                    session.add(project)
        finally:
            _current_cancel.reset(token)
            with self._lock:
                self._running.pop(job_id, None)

    # ------------------------------------------------------------------
    def cancel(self, job_id: str) -> bool:
        with self._lock:
            running = self._running.get(job_id)
        if running is None:
            with get_session() as session:
                job = session.get(GenerationJob, job_id)
                if job and job.status == JobStatus.QUEUED.value:
                    job.status = JobStatus.CANCELLED.value
                    session.add(job)
                    return True
            return False
        running.cancel.set()
        return True

    def is_running(self, job_id: str) -> bool:
        with self._lock:
            return job_id in self._running

    def active_count(self) -> int:
        with self._lock:
            return len(self._running)

    def shutdown(self) -> None:
        with self._lock:
            for running in self._running.values():
                running.cancel.set()
        self._executor.shutdown(wait=False, cancel_futures=True)


class JobCancelled(RuntimeError):
    pass


# The cancellation event for the job executing in this thread. Engines that run
# long subprocesses (FFmpeg) can check it and stop cooperatively.
_current_cancel: contextvars.ContextVar[Optional[threading.Event]] = contextvars.ContextVar(
    "bsvf_current_cancel", default=None
)


def current_cancel_event() -> Optional[threading.Event]:
    return _current_cancel.get()


def raise_if_cancelled() -> None:
    event = _current_cancel.get()
    if event is not None and event.is_set():
        raise JobCancelled()


_manager: Optional[JobManager] = None
_manager_lock = threading.Lock()


def get_job_manager() -> JobManager:
    global _manager
    with _manager_lock:
        if _manager is None:
            from ..config import settings

            _manager = JobManager(max_workers=settings.max_concurrent_jobs)
        return _manager
