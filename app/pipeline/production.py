"""Production pipeline orchestrator.

Each stage is a separate, independently testable unit. Stages write a
PipelineCheckpoint so the UI (and a resumed process) can see exactly how far a
project got and what failed.

The pipeline never invents progress: a stage is COMPLETED only when its real
artefacts exist on disk.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable, Optional

from sqlmodel import Session, select

from ..config import EXPORT_PROFILES, settings
from ..editor import ffmpeg_renderer, timeline
from ..editor.clip_manager import ClipManager
from ..editor.ffmpeg_renderer import RenderError, RenderResult
from ..editor.media import MediaError
from ..engines import (
    character_engine,
    storyboard_engine,
    prompt_engine,
    quality_engine,
    script_engine,
    story_engine,
    subtitle_engine,
    voice_engine,
)
from ..engines.subtitle_engine import SubtitleSegment
from ..models import (
    ApprovalState,
    Character,
    Environment,
    JobStatus,
    PipelineCheckpoint,
    Project,
    RenderJob,
    Script,
    Story,
    utcnow,
)
from ..paths import ProjectPaths, resolve
from ..schemas import StoryRequest
from ..providers.tts.base import TTSError
from . import flow_package

log = logging.getLogger(__name__)

ProgressFn = Callable[[float, str], None]


class PipelineError(RuntimeError):
    pass


class ProductionPipeline:
    def __init__(self, session: Session, progress: Optional[ProgressFn] = None):
        self.session = session
        self._progress = progress or (lambda pct, msg="": None)

    def progress(self, pct: float, msg: str = "") -> None:
        try:
            self._progress(pct, msg)
        except Exception:  # noqa: BLE001 - progress must never break a stage
            log.debug("progress callback failed", exc_info=True)

    # ------------------------------------------------------------------
    # Stage 1-2: story
    # ------------------------------------------------------------------
    def stage_story(self, project: Project, req: StoryRequest) -> dict:
        self.progress(5, "writing story")
        story = story_engine.StoryEngine(self.session).generate(project, req)
        self._checkpoint(project.id, "story", JobStatus.COMPLETED, {"story_id": story.id, "title": story.title})
        self.progress(100, "story ready")
        return {
            "story_id": story.id,
            "title": story.title,
            "scenes": len(story.scene_outline),
            "characters": len(story.characters_json),
            "provider": story.provider,
        }

    # ------------------------------------------------------------------
    # Stage 3: script
    # ------------------------------------------------------------------
    def stage_script(self, project: Project) -> dict:
        story = story_engine.latest_story(self.session, project.id)
        if story is None:
            raise PipelineError("generate a story first")
        self.progress(10, "breaking the story into scenes and shots")
        script = script_engine.ScriptEngine(self.session).generate(project, story)
        doc = script_engine.load_script_doc(script)
        self._checkpoint(
            project.id, "script", JobStatus.COMPLETED,
            {"script_id": script.id, "scenes": len(doc.scenes), "shots": len(doc.all_shots())},
        )
        self.progress(100, "script ready")
        return {
            "script_id": script.id,
            "scenes": len(doc.scenes),
            "shots": len(doc.all_shots()),
            "duration": doc.total_duration,
        }

    # ------------------------------------------------------------------
    # Stage 4: character and environment references
    # ------------------------------------------------------------------
    def stage_characters(self, project: Project) -> dict:
        chars = self.session.exec(
            select(Character).where(Character.project_id == project.id)
        ).all()
        if not chars:
            raise PipelineError("no characters yet; generate a story first")
        self.progress(30, "preparing reference sheets")
        paths = ProjectPaths(project.id).ensure()
        prompts_written = 0
        for char in chars:
            cdir = paths.character_dir(char.char_key)
            for atype in character_engine.REFERENCE_TYPES:
                (cdir / f"PROMPT_{atype}.txt").write_text(
                    character_engine.character_reference_prompt(char, atype), encoding="utf-8"
                )
                prompts_written += 1
        envs = self.session.exec(
            select(Environment).where(Environment.project_id == project.id)
        ).all()
        for env in envs:
            edir = paths.environment_dir(env.env_key)
            (edir / "PROMPT.txt").write_text(
                character_engine.environment_reference_prompt(env), encoding="utf-8"
            )
        self._checkpoint(
            project.id, "characters", JobStatus.COMPLETED,
            {"characters": len(chars), "environments": len(envs), "prompts": prompts_written},
        )
        self.progress(100, "reference prompts ready")
        return {
            "characters": len(chars),
            "environments": len(envs),
            "reference_prompts": prompts_written,
            "note": "run these prompts in Flow, then attach the images as references",
        }

    # ------------------------------------------------------------------
    # Stage 6: prompts
    # ------------------------------------------------------------------
    def stage_prompts(self, project: Project, target: str = "flow") -> dict:
        script = script_engine.latest_script(self.session, project.id)
        if script is None:
            raise PipelineError("generate a script first")
        self.progress(20, f"building {target} prompts")
        prompts = prompt_engine.PromptEngine(self.session).generate_for_script(project, script, target)
        warnings = sum(1 for p in prompts if p.validation_notes)
        self._checkpoint(
            project.id, "prompts", JobStatus.COMPLETED, {"prompts": len(prompts), "target": target}
        )
        self.progress(100, "prompts ready")
        return {"prompts": len(prompts), "target": target, "with_warnings": warnings}

    # ------------------------------------------------------------------
    # Stage 5: storyboard
    # ------------------------------------------------------------------
    def stage_storyboard(self, project: Project) -> dict:
        script = script_engine.latest_script(self.session, project.id)
        if script is None:
            raise PipelineError("generate a script first")
        self.progress(20, "building storyboard panels")
        panels = storyboard_engine.StoryboardEngine(self.session).generate(project, script)
        self._checkpoint(
            project.id, "storyboard", JobStatus.COMPLETED, {"panels": len(panels)}
        )
        self.progress(100, "storyboard ready")
        return {"panels": len(panels), "sheet": "projects/<id>/storyboard/STORYBOARD.md"}

    # ------------------------------------------------------------------
    # Stage 7a: Flow package
    # ------------------------------------------------------------------
    def stage_flow_package(self, project: Project) -> dict:
        script = script_engine.latest_script(self.session, project.id)
        if script is None:
            raise PipelineError("generate a script first")
        self.progress(20, "exporting Flow production package")
        root = flow_package.export_package(self.session, project, script)
        shot_files = len(list((root / "prompts").glob("*.txt")))
        self._checkpoint(
            project.id, "flow_package", JobStatus.COMPLETED, {"path": str(root), "shots": shot_files}
        )
        self.progress(100, "package exported")
        return {"path": str(root), "prompts": shot_files}

    # ------------------------------------------------------------------
    # Stage 8: voice
    # ------------------------------------------------------------------
    def stage_voice(self, project: Project) -> dict:
        script = script_engine.latest_script(self.session, project.id)
        if script is None:
            raise PipelineError("generate a script first")
        self.progress(2, "starting Bengali voice production")

        def cb(done: int, total: int) -> None:
            self.progress(min(92.0, 2 + done / max(1, total) * 90), f"voiced {done}/{total} lines")

        try:
            result = voice_engine.VoiceEngine(self.session).generate(project, script, progress=cb)
        except TTSError as exc:
            self._checkpoint(project.id, "voice", JobStatus.FAILED, {}, str(exc))
            raise PipelineError(f"voice production failed: {exc}") from exc

        self._checkpoint(project.id, "voice", JobStatus.COMPLETED, result)
        self.progress(100, "voice track ready")
        return result

    # ------------------------------------------------------------------
    # Stage 10: subtitles
    # ------------------------------------------------------------------
    def stage_subtitles(self, project: Project) -> dict:
        spec = EXPORT_PROFILES.get(project.export_profile, EXPORT_PROFILES["youtube_1080p"])
        self.progress(30, "building Bengali subtitles")
        row = subtitle_engine.SubtitleEngine(self.session).generate(
            project, spec["width"], spec["height"]
        )
        self._checkpoint(
            project.id, "subtitles", JobStatus.COMPLETED,
            {"segments": len(row.segments_json), "srt": row.srt_path},
        )
        self.progress(100, "subtitles ready")
        return {"segments": len(row.segments_json), "srt": row.srt_path, "ass": row.ass_path}

    # ------------------------------------------------------------------
    # Stage 9 + 11: timeline and render
    # ------------------------------------------------------------------
    def build_timeline(self, project: Project, profile: Optional[str] = None, music: Optional[Path] = None):
        profile = profile or project.export_profile
        self.progress(10, "assembling timeline")
        plan = timeline.build_plan(self.session, project, profile=profile, music_path=music)
        timeline.persist(self.session, project, plan)
        timeline.write_plan_snapshot(plan, ProjectPaths(project.id).qc / "timeline_plan.json")
        self._checkpoint(
            project.id, "timeline", JobStatus.COMPLETED,
            {"clips": len(plan.clips), "duration": plan.total_duration},
        )
        return plan

    def stage_render(
        self,
        project: Project,
        profile: Optional[str] = None,
        quality: str = "standard",
        music: Optional[Path] = None,
    ) -> dict:
        plan = self.build_timeline(project, profile, music)
        self.progress(15, "rendering video")

        spec = EXPORT_PROFILES.get(project.export_profile, EXPORT_PROFILES["youtube_1080p"])
        # Never burn a stored subtitle snapshot blindly: if the voice track moved
        # since it was written, this rebuilds it from the live audio.
        sub = subtitle_engine.SubtitleEngine(self.session).ensure_current(
            project, spec["width"], spec["height"]
        )
        self.session.flush()
        segments = [
            SubtitleSegment(
                index=s["index"], start=s["start"], end=s["end"],
                text=s["text"], speaker=s.get("speaker", ""),
            )
            for s in (sub.segments_json or [])
        ] or None

        job = RenderJob(
            project_id=project.id,
            export_profile=plan.profile,
            status=JobStatus.RUNNING.value,
        )
        self.session.add(job)
        self.session.flush()

        output = ffmpeg_renderer.resolve_output(project.id, plan.profile)
        credits = (project.settings_json or {}).get("credits") or "A Bangla Story Video Factory production"
        subtitle_line = (project.settings_json or {}).get("channel_name", "")

        def on_progress(pct: float) -> None:
            job.progress = pct
            self.progress(15 + pct * 0.8, f"encoding {pct:.0f}%")

        try:
            result: RenderResult = ffmpeg_renderer.render(
                plan,
                output,
                quality=quality,
                title=project.title,
                subtitle_line=subtitle_line,
                credits=credits,
                subtitle_segments=segments,
                on_progress=on_progress,
            )
        except (RenderError, MediaError) as exc:
            job.status = JobStatus.FAILED.value
            job.error = str(exc)
            job.updated_at = utcnow()
            self.session.add(job)
            self._checkpoint(project.id, "render", JobStatus.FAILED, {}, str(exc))
            raise PipelineError(f"render failed: {exc}") from exc

        paths = ProjectPaths(project.id)
        job.status = JobStatus.COMPLETED.value
        job.progress = 100.0
        job.output_path = paths.rel(result.output)
        job.log_path = str(result.log_path)
        job.updated_at = utcnow()
        self.session.add(job)
        self.session.flush()

        self._checkpoint(
            project.id, "render", JobStatus.COMPLETED,
            {
                "output": job.output_path,
                "duration": result.duration,
                "warnings": result.warnings,
                "probe_degraded": result.probe_degraded,
            },
        )
        self.progress(100, "render complete")
        return {
            "render_job_id": job.id,
            "output": job.output_path,
            "duration": result.duration,
            "warnings": result.warnings,
        }

    # ------------------------------------------------------------------
    def stage_qc(self, project: Project, render_path: Optional[Path] = None) -> dict:
        self.progress(30, "running quality checks")
        if render_path is None:
            last = self.session.exec(
                select(RenderJob)
                .where(RenderJob.project_id == project.id, RenderJob.status == JobStatus.COMPLETED.value)
                .order_by(RenderJob.created_at.desc())
            ).first()
            if last and last.output_path:
                render_path = resolve(last.output_path)
        report = quality_engine.QualityEngine(self.session).check(project, render_path)
        self._checkpoint(
            project.id, "qc", JobStatus.COMPLETED,
            {"production_ready": report.production_ready, "failed": len(report.failed)},
        )
        self.progress(100, "quality report ready")
        return {
            "report_id": report.id,
            **quality_engine.QualityEngine.summary(report),
            "failed_checks": [f["check"] for f in report.failed],
        }

    def run_auto(
        self,
        project: Project,
        music: Optional[Path] = None,
        profile: Optional[str] = None,
        quality: str = "standard",
        req: Optional[StoryRequest] = None,
    ) -> dict:
        """Run every stage that can run unattended.

        Stops cleanly before the render if clips are missing, and says exactly what
        the operator must do next. It never renders a video out of nothing.
        """
        from ..editor.clip_manager import ClipManager

        steps: list[dict] = []
        total_stages = 9
        step_no = 0

        def tick(msg: str) -> None:
            nonlocal step_no
            step_no += 1
            self.progress(min(95.0, step_no / total_stages * 100), msg)

        if story_engine.latest_story(self.session, project.id) is None:
            tick("writing story")
            steps.append({"stage": "story", **self.stage_story(project, req or StoryRequest(idea=project.idea, genre=project.genre, target_minutes=project.target_minutes))})
        if script_engine.latest_script(self.session, project.id) is None:
            tick("writing script")
            steps.append({"stage": "script", **self.stage_script(project)})

        tick("preparing character references")
        steps.append({"stage": "characters", **self.stage_characters(project)})
        tick("building storyboard")
        steps.append({"stage": "storyboard", **self.stage_storyboard(project)})
        tick("building prompts")
        steps.append({"stage": "prompts", **self.stage_prompts(project, "flow")})
        tick("exporting Flow package")
        steps.append({"stage": "flow_package", **self.stage_flow_package(project)})

        coverage = ClipManager(self.session).clip_coverage(project)
        if coverage["missing"]:
            self.progress(100, "waiting for clips")
            return {
                "status": "WAITING_FOR_CLIPS",
                "steps": steps,
                "missing": coverage["missing"],
                "next_action": (
                    f"Import {len(coverage['missing'])} clips from Google Flow into Flow Studio, "
                    "then run the render."
                ),
            }

        tick("voicing the script")
        steps.append({"stage": "voice", **self.stage_voice(project)})
        tick("writing subtitles")
        steps.append({"stage": "subtitles", **self.stage_subtitles(project)})
        tick("rendering")
        steps.append({"stage": "render", **self.stage_render(project, profile=profile, quality=quality, music=music)})
        steps.append({"stage": "qc", **self.stage_qc(project)})
        self.progress(100, "production complete")
        return {"status": "COMPLETED", "steps": steps, "next_action": "Review the quality report and export the package."}

    # ------------------------------------------------------------------
    def _checkpoint(
        self,
        project_id: str,
        stage: str,
        status: JobStatus,
        payload: dict,
        error: str = "",
    ) -> None:
        row = self.session.exec(
            select(PipelineCheckpoint).where(
                PipelineCheckpoint.project_id == project_id, PipelineCheckpoint.stage == stage
            )
        ).first()
        if row is None:
            row = PipelineCheckpoint(project_id=project_id, stage=stage)
        row.status = status.value
        row.payload_json = payload
        row.error = error
        row.updated_at = utcnow()
        self.session.add(row)
        self.session.flush()
        # Durability: every finished stage commits on its own. A failure in a
        # later stage must never roll back work that already succeeded.
        self.session.commit()


# ----------------------------------------------------------------------
def checkpoint_status(session: Session, project_id: str) -> dict[str, str]:
    rows = session.exec(
        select(PipelineCheckpoint).where(PipelineCheckpoint.project_id == project_id)
    ).all()
    return {r.stage: r.status for r in rows}


STAGE_ORDER = [
    "story", "script", "characters", "storyboard", "prompts", "flow_package",
    "voice", "subtitles", "timeline", "render", "qc",
]


def next_stage(session: Session, project_id: str) -> Optional[str]:
    done = checkpoint_status(session, project_id)
    for stage in STAGE_ORDER:
        if done.get(stage) != JobStatus.COMPLETED.value:
            return stage
    return None


def project_progress(session: Session, project_id: str) -> float:
    done = checkpoint_status(session, project_id)
    completed = sum(1 for s in STAGE_ORDER if done.get(s) == JobStatus.COMPLETED.value)
    return round(completed / len(STAGE_ORDER) * 100, 1)
