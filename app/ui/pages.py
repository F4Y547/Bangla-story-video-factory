"""Studio UI pages."""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Optional

from nicegui import ui
from sqlmodel import select
from starlette.requests import Request

from ..config import ASSETS_DIR, EXPORT_PROFILES, MUSIC_DIR, PROJECTS_DIR, settings
from ..db import get_session
from ..editor import export_manager
from ..editor.clip_manager import ClipImportError, ClipManager
from ..engines import character_engine, script_engine, story_engine
from ..engines.prompt_engine import prompts_for_project
from ..engines.quality_engine import QualityEngine
from ..models import (
    ApprovalState,
    AudioAsset,
    Character,
    CharacterAsset,
    Environment,
    GenerationJob,
    JobStatus,
    Project,
    QualityReport,
    RenderJob,
    Scene,
    Script,
    Shot,
    Story,
    Subtitle,
    Timeline,
    VideoAsset,
)
from ..paths import ProjectPaths, resolve, slugify
from ..pipeline.job_manager import get_job_manager
from ..pipeline.production import (
    STAGE_ORDER,
    ProductionPipeline,
    checkpoint_status,
    project_progress,
)
from ..providers.tts.base import get_tts
from ..providers.llm.base import get_llm
from ..schemas import ScriptDoc, StoryRequest
from .components import (
    ACCENT,
    INK,
    LINE,
    MUTED,
    PANEL,
    copy_button,
    empty_state,
    page_title,
    project_media_url,
    section,
    shell,
    stage_color,
    stage_row,
    start_job,
    stat_card,
)

TAB_LABELS = [
    ("overview", "Overview"),
    ("story", "Story"),
    ("script", "Script"),
    ("characters", "Characters"),
    ("environments", "Environments"),
    ("prompts", "Storyboard"),
    ("flow", "Flow Studio"),
    ("voice", "Voice"),
    ("subtitles", "Subtitles"),
    ("audio", "Music & SFX"),
    ("timeline", "Timeline"),
    ("qc", "Quality"),
    ("export", "Export"),
]

GENRES = {
    "folk_comedy": "Folk comedy (Gopal Bhar style)",
    "moral": "Moral story",
    "adventure": "Adventure",
    "mystery": "Mystery",
    "fantasy": "Fantasy",
    "historical": "Historical fiction",
    "educational": "Educational",
    "family_drama": "Family drama",
    "horror": "Horror (age-gated)",
}


def _dir_size(path: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def _human(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def register_pages() -> None:
    # ==================================================================
    @ui.page("/")
    def dashboard(request: Request) -> None:
        with shell("/"):
            page_title(
                "Dashboard",
                "Every button below runs real production code. Nothing is simulated.",
            )

            with get_session() as session:
                projects = session.exec(select(Project).order_by(Project.created_at.desc())).all()
                completed = len(
                    session.exec(select(RenderJob).where(RenderJob.status == JobStatus.COMPLETED.value)).all()
                )
                failed = len(
                    session.exec(select(GenerationJob).where(GenerationJob.status == JobStatus.FAILED.value)).all()
                )
                pending = len(
                    session.exec(select(Story).where(Story.approval == ApprovalState.PENDING.value)).all()
                ) + len(
                    session.exec(select(Script).where(Script.approval == ApprovalState.PENDING.value)).all()
                )
                in_production = len(
                    session.exec(select(Project).where(Project.status == JobStatus.RUNNING.value)).all()
                )

            with ui.row().classes("w-full gap-3 flex-wrap"):
                stat_card("Projects", len(projects), "folder_open", "total in library")
                stat_card("Rendered videos", completed, "movie", "completed MP4 exports")
                stat_card("In production", in_production, "engineering", "projects being produced")
                stat_card("Active jobs", get_job_manager().active_count(), "bolt", "running now")
                stat_card("Failed jobs", failed, "error_outline", "needs attention")
                stat_card("Pending approvals", pending, "task_alt", "story / script")
                stat_card("Storage used", _human(_dir_size(PROJECTS_DIR)), "hard_drive", "projects folder")

            section("Quick actions")
            latest_id = projects[0].id if projects else ""
            with ui.row().classes("w-full gap-2 flex-wrap"):
                ui.button("Create New Story", icon="auto_awesome", on_click=lambda: ui.navigate.to("/new")).props("color=amber-8")
                ui.button("Continue Production", icon="play_arrow",
                          on_click=lambda: ui.navigate.to(f"/project/{latest_id}?tab=overview")).props("flat dense").set_enabled(bool(latest_id))
                ui.button("Import Flow Clips", icon="file_upload",
                          on_click=lambda: ui.navigate.to(f"/project/{latest_id}?tab=flow")).props("flat dense").set_enabled(bool(latest_id))
                ui.button("Open Video Editor", icon="video_settings",
                          on_click=lambda: ui.navigate.to(f"/project/{latest_id}?tab=timeline")).props("flat dense").set_enabled(bool(latest_id))
                ui.button("View Render Queue", icon="queue_play_next",
                          on_click=lambda: ui.navigate.to(f"/project/{latest_id}?tab=timeline")).props("flat dense").set_enabled(bool(latest_id))
                ui.button("Open Export Center", icon="ios_share",
                          on_click=lambda: ui.navigate.to(f"/project/{latest_id}?tab=export")).props("flat dense").set_enabled(bool(latest_id))

            section("Recent projects")
            if not projects:
                empty_state("No projects yet", "Start with a one-line Bangla story idea.")
            else:
                with ui.grid(columns=3).classes("w-full gap-3"):
                    for project in projects[:9]:
                        with get_session() as session:
                            progress = project_progress(session, project.id)
                            story = story_engine.latest_story(session, project.id)
                            shots = len(
                                session.exec(select(Shot).where(Shot.project_id == project.id)).all()
                            )
                        with ui.card().classes(
                            "studio-card p-4 gap-2 cursor-pointer hover:shadow-md transition"
                        ).on("click", lambda pid=project.id: ui.navigate.to(f"/project/{pid}")):
                            ui.label(story.title if story else project.title or "Untitled project").classes(
                                "bn text-sm font-medium"
                            ).style(f"color:{INK}")
                            ui.label(project.idea or "—").classes("text-xs line-clamp-2").style(f"color:{MUTED}")
                            ui.linear_progress(value=progress / 100, show_value=False).props("rounded color=amber-8")
                            with ui.row().classes("items-center gap-2 text-[11px]"):
                                ui.label(f"{progress:.0f}% complete").style(f"color:{MUTED}")
                                ui.label(f"· {shots} shots").style(f"color:{MUTED}")
                                ui.badge(project.status, color="grey-7").props("outline")

            with ui.card().classes("studio-card p-5 gap-3"):
                section("Production pipeline", "real stage completion from the latest project")
                if latest_id:
                    with get_session() as session:
                        stages = checkpoint_status(session, latest_id)
                    with ui.row().classes("w-full gap-2 flex-wrap"):
                        for name in [*STAGE_ORDER, "export"]:
                            status = stages.get(name, "PENDING")
                            with ui.column().classes("items-center gap-1 min-w-[92px]"):
                                ui.element("span").classes("stage-dot").style(
                                    f"background:{stage_color(status)}; width:14px; height:14px"
                                )
                                ui.label(name.replace("_", " ").title()).classes("text-[11px]").style(f"color:{INK}")
                                ui.label(status).classes("text-[10px]").style(f"color:{stage_color(status)}")
                else:
                    ui.label("Create a project to see its real stage progress.").classes("text-xs").style(f"color:{MUTED}")
                ui.label(
                    "Google Flow has no public automation API. Prompts and references are prepared here; "
                    "clips are generated by you in Flow and imported back."
                ).classes("text-xs").style(f"color:{MUTED}")

            with ui.card().classes("studio-card p-5 gap-2"):
                section("System health")
                from ..services import system_service
                with get_session() as session:
                    health = system_service.health(session)
                with ui.row().classes("w-full gap-2 flex-wrap"):
                    for check in health["checks"]:
                        ui.badge(
                            f"{check['name']}: {'OK' if check['ok'] else '—'}",
                            color="green-8" if check["ok"] else "orange-9",
                        ).props("outline")

    # ==================================================================
    @ui.page("/new")
    def new_story(request: Request) -> None:
        with shell("/new"):
            page_title("New story", "Describe an idea, or leave it to the writer engine.")

            with ui.card().classes("studio-card p-5 w-full gap-4"):
                idea = ui.textarea(
                    "Story idea (Bangla or English)",
                    placeholder="এক গ্রামের বুদ্ধিমান ছেলে জমিদারের তিন প্রশ্নের উত্তর দেয়…",
                ).classes("w-full bn").props("outlined autogrow")

                with ui.row().classes("w-full gap-4"):
                    genre = ui.select(GENRES, value="folk_comedy", label="Genre").classes("w-64").props("outlined")
                    minutes = ui.number("Target duration (minutes)", value=4, min=1, max=15, step=1).classes("w-40").props("outlined")
                    chars = ui.number("Main characters", value=4, min=2, max=6, step=1).classes("w-40").props("outlined")

                with ui.row().classes("w-full gap-4"):
                    humor = ui.select(
                        {"low": "Low", "medium": "Medium", "high": "High"}, value="medium", label="Humor"
                    ).classes("w-40").props("outlined")
                    ending = ui.select(
                        {"twist": "Twist", "happy": "Happy", "moral": "Moral", "bittersweet": "Bittersweet"},
                        value="twist",
                        label="Ending",
                    ).classes("w-44").props("outlined")
                    profile = ui.select(
                        {k: v["label"] for k, v in EXPORT_PROFILES.items()},
                        value="youtube_1080p",
                        label="Export profile",
                    ).classes("w-64").props("outlined")
                    moral = ui.input("Moral (optional)").classes("flex-1").props("outlined")

                ui.label(
                    "Story writing uses the deterministic local composer. Set GEMINI_API_KEY and "
                    "BSVF_LLM_PROVIDER=gemini in .env to use an LLM instead."
                ).classes("text-[11px]").style(f"color:{MUTED}")

                def create() -> None:
                    text = (idea.value or "").strip()
                    with get_session() as session:
                        project = Project(
                            title="",
                            slug=slugify(text or f"project-{int(time.time())}"),
                            idea=text,
                            genre=genre.value,
                            target_minutes=int(minutes.value or 4),
                            export_profile=profile.value,
                        )
                        session.add(project)
                        session.flush()
                        project_id = project.id
                    ProjectPaths(project_id).ensure()

                    req = StoryRequest(
                        idea=text,
                        genre=genre.value,
                        target_minutes=int(minutes.value or 4),
                        num_characters=int(chars.value or 4),
                        humor_level=humor.value,
                        ending_type=ending.value,
                        moral=(moral.value or ""),
                    )
                    start_job(
                        project_id,
                        "story",
                        lambda pipe, p: pipe.stage_story(p, req),
                        label="Writing story",
                        tab="story",
                    )

                with ui.row().classes("w-full justify-end gap-2"):
                    ui.button("Cancel", on_click=lambda: ui.navigate.to("/")).props("flat")
                    ui.button("Generate story", icon="auto_awesome", on_click=create).props("unelevated color=amber-9")

    # ==================================================================
    @ui.page("/projects")
    def library(request: Request) -> None:
        from ..services import project_service
        from .studios import library_controls, project_row_actions, restore_controls
        with shell("/projects"):
            page_title("Story library", "Search, duplicate, archive, back up and restore projects.")
            holder = ui.column().classes("w-full gap-3")

            def render(search: str = "", status: str = "", sort: str = "updated_at") -> None:
                holder.clear()
                with holder:
                    library_controls(lambda s, st, so: render(s, st, so))
                    with get_session() as session:
                        result = project_service.list_projects(session, search=search, status=status, sort=sort)
                    if not result["items"]:
                        empty_state("No matching projects", "Create your first story.")
                        return
                    for row in result["items"]:
                        with get_session() as session:
                            project = session.get(Project, row["id"])
                            shots = len(session.exec(select(Shot).where(Shot.project_id == row["id"])).all())
                        with ui.card().classes("studio-card p-4 w-full gap-1"):
                            with ui.row().classes("w-full items-center justify-between"):
                                ui.label(row["title"] or "Untitled").classes("bn text-sm font-medium").style(f"color:{INK}")
                                with ui.row().classes("gap-2 items-center"):
                                    ui.label(f"{row['stage']} · {shots} shots").classes("text-xs").style(f"color:{MUTED}")
                                    ui.badge(row["status"], color="grey-7").props("outline")
                            ui.label((project.idea if project else "") or "—").classes("text-xs").style(f"color:{MUTED}")
                            project_row_actions(row, lambda s, st, so: render(s, st, so))
                    restore_controls()
            render()

    # ==================================================================
    @ui.page("/project/{project_id}")
    def workspace(project_id: str, request: Request) -> None:
        tab = request.query_params.get("tab", "overview")
        with get_session() as session:
            project = session.get(Project, project_id)
            if project is None:
                with shell("/projects"):
                    empty_state("Project not found")
                return
            story = story_engine.latest_story(session, project_id)
            script = script_engine.latest_script(session, project_id)
            progress = project_progress(session, project_id)
            stages = checkpoint_status(session, project_id)
            title = (story.title if story else "") or project.title or "Untitled project"

        with shell("/projects"):
            with ui.row().classes("w-full items-start justify-between gap-4"):
                with ui.column().classes("gap-1"):
                    ui.label(title).classes("bn text-2xl font-semibold").style(f"color:{INK}")
                    ui.label(
                        f"{project.genre} · target {project.target_minutes} min · {EXPORT_PROFILES.get(project.export_profile, {}).get('label', project.export_profile)}"
                    ).classes("text-xs").style(f"color:{MUTED}")
                with ui.column().classes("items-end gap-1 w-64"):
                    ui.linear_progress(value=progress / 100, show_value=False).props("rounded color=amber-8").classes("w-full")
                    ui.label(f"{progress:.0f}% · {sum(1 for s in STAGE_ORDER if stages.get(s) == 'COMPLETED')}/{len(STAGE_ORDER)} stages").classes(
                        "text-[11px]"
                    ).style(f"color:{MUTED}")

            tabs = ui.tabs().classes("w-full").style(f"background:transparent;color:{INK}")
            with tabs:
                for key, label in TAB_LABELS:
                    ui.tab(key, label)

            with ui.tab_panels(tabs, value=tab if tab in dict(TAB_LABELS) else "overview").classes(
                "w-full bg-transparent"
            ):
                with ui.tab_panel("overview"):
                    _tab_overview(project_id, project, stages, progress)
                with ui.tab_panel("story"):
                    _tab_story(project_id)
                with ui.tab_panel("script"):
                    _tab_script(project_id)
                with ui.tab_panel("characters"):
                    _tab_characters(project_id)
                with ui.tab_panel("environments"):
                    from .studios import environment_studio
                    environment_studio(project_id)
                with ui.tab_panel("prompts"):
                    _tab_prompts(project_id)
                with ui.tab_panel("flow"):
                    _tab_flow(project_id)
                with ui.tab_panel("voice"):
                    _tab_voice(project_id)
                    from .studios import veo_status_panel, voice_settings
                    voice_settings(project_id)
                    veo_status_panel(project_id)
                with ui.tab_panel("subtitles"):
                    from .studios import subtitle_studio
                    subtitle_studio(project_id)
                with ui.tab_panel("audio"):
                    from .studios import audio_library_studio
                    audio_library_studio(project_id)
                with ui.tab_panel("timeline"):
                    _tab_timeline(project_id, project)
                with ui.tab_panel("qc"):
                    _tab_qc(project_id)
                with ui.tab_panel("export"):
                    _tab_export(project_id, project)

    # ==================================================================
    @ui.page("/settings")
    def settings_page(request: Request) -> None:
        with shell("/settings"):
            page_title("Settings", "Providers, tools and storage. Secrets live in .env, never in the database.")

            with get_session() as session:
                jobs = session.exec(
                    select(GenerationJob).order_by(GenerationJob.created_at.desc())
                ).all()[:12]

            with ui.card().classes("studio-card p-5 w-full gap-3"):
                section("Providers")
                llm = get_llm()
                tts = get_tts()
                rows = [
                    ("Story / script LLM", "Gemini" if llm else "Local deterministic composer", bool(llm)),
                    ("Text to speech", "Edge neural TTS (bn-BD)" if tts else "Not available", bool(tts)),
                    ("Video generation", "Google Flow (assisted) — no automation; optional official Veo API", True),
                    ("Renderer", "FFmpeg " + _ffmpeg_version(), True),
                ]
                for label, value, ok in rows:
                    with ui.row().classes("w-full items-center justify-between border-b py-2").style(
                        f"border-color:{LINE}"
                    ):
                        ui.label(label).classes("text-sm").style(f"color:{INK}")
                        with ui.row().classes("items-center gap-2"):
                            ui.icon("check_circle" if ok else "remove_circle").classes("text-base").style(
                                f"color:{'#3f7d4e' if ok else '#b0442f'}"
                            )
                            ui.label(value).classes("text-xs").style(f"color:{MUTED}")

                ui.label("Environment variables").classes("text-xs font-medium mt-2").style(f"color:{INK}")
                ui.code(
                    "GEMINI_API_KEY=...\nBSVF_LLM_PROVIDER=gemini\nBSVF_TTS_PROVIDER=edge\n"
                    "BSVF_TTS_VOICE_MALE=bn-BD-PradeepNeural\nBSVF_TTS_VOICE_FEMALE=bn-BD-NabanitaNeural",
                    language="bash",
                ).classes("w-full text-xs")

            with ui.card().classes("studio-card p-5 w-full gap-3"):
                section("Maintenance")
                with ui.row().classes("gap-2"):
                    ui.button(
                        "Recover interrupted jobs",
                        icon="restart_alt",
                        on_click=lambda: _recover_jobs(),
                    ).props("outline")
                    def confirm_clear() -> None:
                        with ui.dialog() as dialog, ui.card().classes("studio-card p-5 gap-3"):
                            ui.label("Delete temporary render files?").classes("text-sm")
                            ui.label("Only intermediate work folders are removed; finished exports are kept.").classes("text-xs").style(f"color:{MUTED}")
                            with ui.row().classes("justify-end gap-2"):
                                ui.button("Cancel", on_click=dialog.close).props("flat dense")
                                ui.button("Delete temporary files", color="negative", on_click=lambda: (_clear_work(), dialog.close())).props("flat dense")
                        dialog.open()
                    ui.button("Clear render work folder", icon="cleaning_services", on_click=confirm_clear).props("outline")
                ui.label(f"Storage used by projects: {_human(_dir_size(PROJECTS_DIR))}").classes("text-xs").style(
                    f"color:{MUTED}"
                )

            with ui.card().classes("studio-card p-5 w-full gap-2"):
                section("Recent jobs")
                if not jobs:
                    ui.label("No jobs yet").classes("text-xs").style(f"color:{MUTED}")
                for job in jobs:
                    with ui.row().classes("w-full items-center gap-3 border-b py-1.5").style(f"border-color:{LINE}"):
                        ui.label(job.stage).classes("text-xs w-28").style(f"color:{INK}")
                        ui.label(job.status).classes("text-[11px] font-mono").style(f"color:{stage_color(job.status)}")
                        ui.label(f"{job.progress:.0f}%").classes("text-[11px]").style(f"color:{MUTED}")
                        ui.label((job.error or job.message)[:90]).classes("text-[11px] truncate flex-1").style(f"color:{MUTED}")
                        if job.status in (JobStatus.QUEUED.value, JobStatus.RUNNING.value):
                            from .components import _cancel_job
                            ui.button("Cancel", icon="cancel", dense=True,
                                      on_click=lambda jid=job.id: _cancel_job(jid)).props("flat dense size=sm")
                        elif job.status == JobStatus.FAILED.value:
                            from .components import retry_job_button
                            retry_job_button(job.project_id, job.id, job.stage)

            with ui.card().classes("studio-card p-5 w-full gap-2"):
                from .studios import health_panel
                health_panel()


# ======================================================================
# Tab renderers
# ======================================================================
def _tab_overview(project_id: str, project: Project, stages: dict, progress: float) -> None:
    with get_session() as session:
        coverage = ClipManager(session).clip_coverage(project)
        prompts = len(prompts_for_project(session, project_id, "flow"))
        audio = session.exec(select(AudioAsset).where(AudioAsset.project_id == project_id)).all()
        subs = session.exec(select(Subtitle).where(Subtitle.project_id == project_id)).all()
        renders = session.exec(
            select(RenderJob).where(RenderJob.project_id == project_id, RenderJob.status == "COMPLETED")
        ).all()
        story = story_engine.latest_story(session, project_id)
        script = script_engine.latest_script(session, project_id)

    with ui.row().classes("w-full gap-3 flex-wrap mt-2"):
        stat_card("Shots", coverage["total"], "movie_filter", f"{coverage['have']} with clips")
        stat_card("Prompts", prompts, "edit_note", "Flow-ready")
        stat_card("Voiced lines", len(audio), "record_voice_over", "narration + dialogue")
        stat_card("Subtitle segments", len(subs[0].segments_json) if subs else 0, "subtitles", "Bengali")
        stat_card("Renders", len(renders), "videocam", "completed MP4")

    with ui.card().classes("studio-card p-5 w-full gap-2"):
        section("Production stages", "each stage writes a checkpoint")
        for stage in STAGE_ORDER:
            detail = ""
            if stage == "story" and story:
                detail = f"{len(story.scene_outline)} scenes"
            elif stage == "script" and script:
                detail = f"{len(script.content_json.get('scenes', []))} scenes"
            elif stage == "voice":
                detail = f"{len(audio)} lines"
            elif stage == "timeline":
                detail = f"{coverage['have']}/{coverage['total']} clips ready"
            stage_row(stage, stages.get(stage, "PENDING"), detail)

    with ui.card().classes("studio-card p-5 w-full gap-3"):
        section("Actions")
        music_options = {"": "No music"} | {
            str(p): p.stem.replace("_", " ") for p in sorted(MUSIC_DIR.glob("*")) if p.is_file()
        }
        music_select = ui.select(music_options, value="", label="Background music").classes("w-72").props("outlined")

        def run_all() -> None:
            music = Path(music_select.value) if music_select.value else None
            start_job(
                project_id,
                "run_all",
                lambda pipe, p: pipe.run_auto(p, music=music, profile=p.export_profile),
                label="Running production",
                tab="overview",
            )

        with ui.row().classes("gap-2 flex-wrap"):
            ui.button("Run complete production", icon="play_circle", on_click=run_all).props(
                "unelevated color=amber-9"
            )
            ui.button(
                "Story",
                icon="menu_book",
                on_click=lambda: start_job(
                    project_id, "story",
                    lambda pipe, p: pipe.stage_story(
                        p, StoryRequest(idea=p.idea, genre=p.genre, target_minutes=p.target_minutes)
                    ),
                    label="Writing story", tab="story",
                ),
            ).props("outline")
            ui.button(
                "Script",
                icon="edit_note",
                on_click=lambda: start_job(project_id, "script", lambda pipe, p: pipe.stage_script(p), label="Writing script", tab="script"),
            ).props("outline")
            ui.button(
                "Characters",
                icon="groups",
                on_click=lambda: start_job(project_id, "characters", lambda pipe, p: pipe.stage_characters(p), label="Preparing references", tab="characters"),
            ).props("outline")
            ui.button(
                "Storyboard",
                icon="grid_view",
                on_click=lambda: start_job(
                    project_id, "storyboard", lambda pipe, p: pipe.stage_storyboard(p),
                    label="Building storyboard", tab="prompts",
                ),
            ).props("outline")
            ui.button(
                "Prompts",
                icon="auto_fix_high",
                on_click=lambda: start_job(project_id, "prompts", lambda pipe, p: pipe.stage_prompts(p, "flow"), label="Building prompts", tab="prompts"),
            ).props("outline")
            ui.button(
                "Flow package",
                icon="folder_zip",
                on_click=lambda: start_job(project_id, "flow_package", lambda pipe, p: pipe.stage_flow_package(p), label="Exporting Flow package", tab="flow"),
            ).props("outline")
            ui.button(
                "Voice",
                icon="record_voice_over",
                on_click=lambda: start_job(project_id, "voice", lambda pipe, p: pipe.stage_voice(p), label="Voicing script", tab="voice"),
            ).props("outline")
            ui.button(
                "Subtitles",
                icon="subtitles",
                on_click=lambda: start_job(project_id, "subtitles", lambda pipe, p: pipe.stage_subtitles(p), label="Writing subtitles", tab="timeline"),
            ).props("outline")
            ui.button(
                "Render",
                icon="movie",
                on_click=lambda: start_job(
                    project_id, "render",
                    lambda pipe, p: pipe.stage_render(
                        p, music=Path(music_select.value) if music_select.value else None
                    ),
                    label="Rendering", tab="export",
                ),
            ).props("outline")
            ui.button(
                "Quality check",
                icon="fact_check",
                on_click=lambda: start_job(project_id, "qc", lambda pipe, p: pipe.stage_qc(p), label="Running QC", tab="qc"),
            ).props("outline")

        if coverage["missing"]:
            ui.label(
                f"{len(coverage['missing'])} shots still need a clip. Export the Flow package, generate them, "
                "then import them in Flow Studio."
            ).classes("text-xs").style("color:#b0442f")


def _tab_story(project_id: str) -> None:
    with get_session() as session:
        stories = session.exec(
            select(Story).where(Story.project_id == project_id).order_by(Story.version.desc())
        ).all()
    if not stories:
        empty_state("No story yet", "Run the story stage from Overview.")
        return
    story = stories[0]

    with ui.row().classes("w-full items-center justify-between mt-2"):
        with ui.row().classes("items-center gap-2"):
            ui.label(f"Version {story.version}").classes("text-sm font-medium").style(f"color:{INK}")
            ui.badge(story.approval, color="green-7" if story.approval == "APPROVED" else "amber-8").props("outline")
            ui.label(f"{story.provider} / {story.model}").classes("text-[11px]").style(f"color:{MUTED}")
        with ui.row().classes("gap-2"):
            def approve() -> None:
                from ..services import story_service
                with get_session() as session:
                    story_service.approve(session, story.id)
                ui.notify("Story approved", type="positive")
                ui.navigate.to(f"/project/{project_id}?tab=story&t={int(time.time())}")

            ui.button("Approve story", icon="task_alt", on_click=approve).props("unelevated color=green-7")

    with ui.card().classes("studio-card p-5 w-full gap-3"):
        ui.label("Title").classes("text-xs").style(f"color:{MUTED}")
        title_input = ui.input(value=story.title).classes("w-full bn").props("outlined")
        ui.label("Synopsis").classes("text-xs").style(f"color:{MUTED}")
        synopsis = ui.textarea(value=story.synopsis).classes("w-full bn").props("outlined autogrow")
        ui.label("Full story (Bangla)").classes("text-xs").style(f"color:{MUTED}")
        body = ui.textarea(value=story.body_bn).classes("w-full bn").props("outlined autogrow").style("min-height:320px")
        with ui.row().classes("w-full gap-3"):
            with ui.column().classes("flex-1 gap-1"):
                ui.label("Moral").classes("text-xs").style(f"color:{MUTED}")
                moral = ui.textarea(value=story.moral).classes("w-full bn").props("outlined autogrow")
            with ui.column().classes("flex-1 gap-1"):
                ui.label("YouTube description").classes("text-xs").style(f"color:{MUTED}")
                yt = ui.textarea(value=story.youtube_description).classes("w-full bn").props("outlined autogrow")

        def save() -> None:
            from ..services import story_service
            with get_session() as session:
                story_service.edit(session, story.id, {
                    "title": title_input.value or story.title,
                    "synopsis": synopsis.value or "",
                    "body_bn": body.value or "",
                    "moral": moral.value or "",
                    "youtube_description": yt.value or "",
                })
                project = session.get(Project, project_id)
                if project and not project.title:
                    project.title = title_input.value or project.title
                    session.add(project)
            ui.notify("Saved as a new draft (approved versions are preserved)", type="positive")
            ui.navigate.to(f"/project/{project_id}?tab=story&t={int(time.time())}")

        with ui.row().classes("justify-end w-full"):
            ui.button("Save changes", icon="save", on_click=save).props("unelevated color=amber-9")

    if len(stories) > 1:
        with ui.card().classes("studio-card p-4 w-full gap-1"):
            section("Version history")
            for old in stories[1:]:
                with ui.row().classes("w-full items-center gap-3 py-1 border-b").style(f"border-color:{LINE}"):
                    ui.label(f"v{old.version}").classes("text-xs font-mono w-10").style(f"color:{MUTED}")
                    ui.label(old.title).classes("bn text-xs flex-1").style(f"color:{INK}")
                    ui.label(old.approval).classes("text-[10px]").style(f"color:{MUTED}")

    from .studios import story_actions_with_project
    story_actions_with_project(project_id)


def _tab_script(project_id: str) -> None:
    with get_session() as session:
        script = script_engine.latest_script(session, project_id)
        if script is None:
            empty_state("No script yet", "Run the script stage from Overview.")
            return
        doc = ScriptDoc.model_validate(script.content_json)

    with ui.row().classes("w-full items-center justify-between mt-2"):
        with ui.row().classes("items-center gap-3"):
            ui.label(f"Version {script.version}").classes("text-sm font-medium").style(f"color:{INK}")
            ui.badge(script.approval, color="green-7" if script.approval == "APPROVED" else "amber-8").props("outline")
            ui.label(f"{len(doc.scenes)} scenes · {len(doc.all_shots())} shots · {doc.total_duration/60:.1f} min").classes(
                "text-xs"
            ).style(f"color:{MUTED}")
        def approve() -> None:
            from ..services import script_service
            with get_session() as session:
                script_service.approve(session, script.id)
            ui.notify("Script approved", type="positive")
            ui.navigate.to(f"/project/{project_id}?tab=script&t={int(time.time())}")

        ui.button("Approve script", icon="task_alt", on_click=approve).props("unelevated color=green-7")

    for scene in doc.scenes:
        with ui.expansion(
            f"{scene.scene_id} · {scene.title}  —  {scene.duration_seconds:.1f}s · {len(scene.shots)} shots",
            icon="movie_filter",
        ).classes("w-full studio-card").style(f"border:1px solid {LINE}"):
            ui.label(f"{scene.location} · {scene.time_of_day} · {', '.join(scene.characters)}").classes(
                "text-[11px]"
            ).style(f"color:{MUTED}")
            if scene.narration_bn:
                ui.label(scene.narration_bn).classes("bn text-sm mt-1").style(f"color:{INK}")
            for line in scene.dialogue:
                ui.label(f"— {line.speaker}: {line.text_bn}").classes("bn text-xs").style("color:#6b6354")
            with ui.row().classes("w-full gap-2 mt-2 flex-wrap"):
                for shot in scene.shots:
                    with ui.card().classes("p-2 gap-1 flex-1 min-w-[180px]").style(f"border:1px solid {LINE}"):
                        ui.label(shot.shot_id).classes("text-[10px] font-mono").style(f"color:{MUTED}")
                        ui.label(f"{shot.duration_seconds:.1f}s · {shot.camera.shot} / {shot.camera.movement}").classes(
                            "text-[10px]"
                        ).style(f"color:{MUTED}")
                        if shot.narration_bn:
                            ui.label(shot.narration_bn[:90] + ("…" if len(shot.narration_bn) > 90 else "")).classes(
                                "bn text-[11px]"
                            ).style(f"color:{INK}")

    from .studios import script_editor
    script_editor(project_id)


def _tab_characters(project_id: str) -> None:
    with get_session() as session:
        chars = session.exec(select(Character).where(Character.project_id == project_id)).all()
        envs = session.exec(select(Environment).where(Environment.project_id == project_id)).all()
        assets = session.exec(select(CharacterAsset).where(CharacterAsset.project_id == project_id)).all()
    if not chars:
        empty_state("No characters yet", "Generate a story first.")
        return

    assets_by_char: dict[str, list[CharacterAsset]] = {}
    for asset in assets:
        assets_by_char.setdefault(asset.character_id, []).append(asset)

    section("Characters", "reusable identities — references keep them consistent in Flow")
    with ui.grid(columns=2).classes("w-full gap-3"):
        for char in chars:
            with ui.card().classes("studio-card p-4 gap-2"):
                with ui.row().classes("w-full items-center justify-between"):
                    with ui.column().classes("gap-0"):
                        ui.label(char.name).classes("text-sm font-medium").style(f"color:{INK}")
                        ui.label(char.name_bn).classes("bn text-xs").style(f"color:{MUTED}")
                    ui.badge(char.char_key, color="grey-7").props("outline")
                ui.label(f"{char.age_appearance} · {char.body_type}").classes("text-[11px]").style(f"color:{MUTED}")
                ui.label(char.outfit).classes("text-[11px]").style(f"color:{MUTED}")
                refs = assets_by_char.get(char.id, [])
                ui.label(f"{len(refs)} reference image(s)").classes("text-[11px]").style(
                    f"color:{'#3f7d4e' if refs else '#b0442f'}"
                )
                for ref in refs[:3]:
                    ui.image(project_media_url(ref.file_path)).classes("w-20 h-20 object-cover rounded").props(
                        "fit=cover"
                    )
                with ui.expansion("Reference prompts", icon="description").classes("w-full"):
                    for atype in ("front", "side", "full_body", "expression"):
                        text = character_engine.character_reference_prompt(char, atype)
                        with ui.row().classes("w-full items-center justify-between"):
                            ui.label(atype).classes("text-[11px] w-20").style(f"color:{MUTED}")
                            copy_button(text, "Copy prompt")
                        ui.label(text[:160] + "…").classes("text-[10px] mb-2").style("color:#a49b88")

                async def upload_ref(e, char_key=char.char_key):
                    paths = ProjectPaths(project_id).ensure()
                    name = Path(getattr(e.file, "name", "reference.png")).name
                    target = paths.imports / name
                    await e.file.save(target)
                    stem = Path(name).stem.lower()
                    asset_type = next(
                        (t for t in character_engine.REFERENCE_TYPES if t in stem), "front"
                    )
                    with get_session() as session:
                        character_engine.attach_reference(session, project_id, char_key, asset_type, target)
                    ui.notify(f"Reference attached as {asset_type}", type="positive")
                    ui.navigate.to(f"/project/{project_id}?tab=characters&t={int(time.time())}")

                ui.upload(label="Attach reference", on_upload=upload_ref, auto_upload=True).props(
                    "accept=image/* flat dense color=amber-9"
                ).classes("w-full")

    section("Environments")
    with ui.grid(columns=2).classes("w-full gap-3"):
        for env in envs:
            with ui.card().classes("studio-card p-4 gap-1"):
                ui.label(env.name).classes("text-sm font-medium").style(f"color:{INK}")
                ui.label(env.name_bn).classes("bn text-xs").style(f"color:{MUTED}")
                ui.label(env.description).classes("text-[11px]").style(f"color:{MUTED}")
                ui.label(f"Props: {', '.join(env.props)}").classes("text-[11px]").style("color:#a49b88")

    from .studios import character_studio
    character_studio(project_id)


def _tab_prompts(project_id: str) -> None:
    from ..engines.storyboard_engine import panels_for_project

    with get_session() as session:
        prompts = prompts_for_project(session, project_id, "flow")
        panels = panels_for_project(session, project_id)
        script = script_engine.latest_script(session, project_id)
    if not prompts:
        empty_state("No prompts yet", "Run the prompts stage from Overview.")
        return
    panel_map = {p.shot_key: p for p in panels}

    with ui.card().classes("studio-card p-4 w-full gap-2 mt-2"):
        with ui.row().classes("w-full items-center justify-between"):
            ui.label(f"Storyboard: {len(panels)} panels").classes("text-sm font-medium").style(f"color:{INK}")
            ui.button(
                "Generate storyboard",
                icon="grid_view",
                on_click=lambda: start_job(
                    project_id, "storyboard", lambda pipe, p: pipe.stage_storyboard(p),
                    label="Building storyboard", tab="prompts",
                ),
            ).props("flat dense color=amber-9")
        ui.label(
            "A panel records composition, camera, lighting and the still-image prompt for each shot. "
            "Generate the still in Flow and import it as a character or environment reference."
        ).classes("text-[11px]").style(f"color:{MUTED}")
        if panels:
            ui.link("Open storyboard sheet", f"/media/{project_id}/storyboard/STORYBOARD.md", new_tab=True).classes(
                "text-[11px]"
            )

    ui.label(f"{len(prompts)} shot prompts · versioned, one per shot").classes("text-xs mt-1").style(f"color:{MUTED}")

    for prompt in prompts:
        notes = f" · {len(prompt.validation_notes)} note(s)" if prompt.validation_notes else ""
        with ui.expansion(f"{prompt.shot_key}  ·  v{prompt.version}{notes}", icon="auto_fix_high").classes(
            "w-full studio-card"
        ).style(f"border:1px solid {LINE}"):
            with ui.row().classes("gap-2 mb-2"):
                copy_button(prompt.positive, "Copy positive")
                copy_button(prompt.negative, "Copy negative")
                copy_button(prompt.start_frame, "Copy first frame")
            panel = panel_map.get(prompt.shot_key)
            if panel:
                with ui.row().classes("w-full items-center gap-3 mb-2"):
                    ui.label(f"panel {panel.panel_order:02d}").classes("text-[10px] font-mono").style(f"color:{MUTED}")
                    ui.label(panel.camera_angle).classes("text-[10px]").style(f"color:{MUTED}")
                    ui.label(f"{panel.duration_seconds:.1f}s").classes("text-[10px]").style(f"color:{MUTED}")
                    copy_button(panel.image_prompt, "Copy panel prompt")
                ui.label(panel.composition).classes("text-[10px] mb-2").style("color:#a49b88")
            ui.label("Positive prompt").classes("text-[11px] font-medium").style(f"color:{MUTED}")
            ui.label(prompt.positive).classes("prompt-box p-3 rounded").style("background:#f7f4ec")
            ui.label("Negative / AVOID").classes("text-[11px] font-medium mt-2").style(f"color:{MUTED}")
            ui.label(prompt.negative).classes("text-[11px]").style("color:#7a3b2e")
            if prompt.validation_notes:
                ui.label("Validation notes").classes("text-[11px] font-medium mt-2").style(f"color:{MUTED}")
                for note in prompt.validation_notes:
                    ui.label(f"· {note}").classes("text-[11px]").style("color:#b0442f")


def _tab_flow(project_id: str) -> None:
    with get_session() as session:
        project = session.get(Project, project_id)
        if project is None:
            empty_state("Project not found")
            return
        coverage = ClipManager(session).clip_coverage(project)
        assets = session.exec(
            select(VideoAsset).where(VideoAsset.project_id == project_id).order_by(VideoAsset.shot_key)
        ).all()
        package = ProjectPaths(project_id).flow_package / "00_START_HERE.html"

    with ui.card().classes("studio-card p-5 w-full gap-3"):
        section("1. Export the Flow production package")
        ui.label(
            "Writes one prompt file per shot, a printable HTML checklist, the CSV manifest and the character "
            "references. Google Flow has no public API, so you run these by hand."
        ).classes("text-xs").style(f"color:{MUTED}")
        with ui.row().classes("gap-2 items-center"):
            ui.button(
                "Export package",
                icon="folder_zip",
                on_click=lambda: start_job(
                    project_id, "flow_package", lambda pipe, p: pipe.stage_flow_package(p),
                    label="Exporting package", tab="flow",
                ),
            ).props("unelevated color=amber-9")
            if package.exists():
                ui.link("Open checklist", f"/media/{project_id}/flow_package/00_START_HERE.html", new_tab=True).classes(
                    "text-xs"
                )
                ui.link("All prompts (markdown)", f"/media/{project_id}/flow_package/ALL_PROMPTS.md", new_tab=True).classes(
                    "text-xs"
                )
            ui.link("Open Google Flow", "https://labs.google/flow", new_tab=True).classes("text-xs")

    with ui.card().classes("studio-card p-5 w-full gap-3"):
        section("2. Import the downloaded clips", f"{coverage['have']}/{coverage['total']} shots covered")
        ui.label(
            "Rename each download to SCENE_001_SHOT_001_take1.mp4 so it can be matched automatically. "
            "Files are probed before import; broken or audio-only files are rejected."
        ).classes("text-xs").style(f"color:{MUTED}")

        async def handle_upload(e) -> None:
            paths = ProjectPaths(project_id).ensure()
            files = list(getattr(e, "files", None) or [getattr(e, "file", None)])
            imported, failed = [], []
            for file in files:
                if file is None:
                    continue
                name = Path(getattr(file, "name", "clip.mp4")).name
                target = paths.imports / name
                await file.save(target)
                with get_session() as session:
                    project = session.get(Project, project_id)
                    try:
                        asset = ClipManager(session).import_clip(project, target, source="flow_import")
                        imported.append(f"{asset.shot_key} #{asset.take}")
                    except ClipImportError as exc:
                        failed.append(str(exc))
            if imported:
                ui.notify(f"Imported: {', '.join(imported)}", type="positive", timeout=8000)
            if failed:
                ui.notify("Rejected: " + " | ".join(failed[:3]), type="negative", timeout=12000)
            if imported:
                ui.navigate.to(f"/project/{project_id}?tab=flow&t={int(time.time())}")

        ui.upload(
            label="Drop Flow clips here",
            on_upload=handle_upload,
            multiple=True,
            auto_upload=True,
        ).props("accept=.mp4,.mov,.webm,.mkv flat color=amber-9").classes("w-full").style(
            "background:#faf7f0;border:1px dashed #d8cfbb;border-radius:12px"
        )

        if assets:
            section("Imported clips")
            for asset in assets:
                with ui.row().classes("w-full items-center gap-3 border-b py-1.5").style(f"border-color:{LINE}"):
                    ui.label(asset.shot_key).classes("text-[11px] font-mono w-40").style(f"color:{INK}")
                    ui.label(f"take {asset.take}").classes("text-[11px] w-16").style(f"color:{MUTED}")
                    ui.label(f"{asset.duration:.1f}s · {asset.width}x{asset.height}").classes("text-[11px] w-40").style(
                        f"color:{MUTED}"
                    )
                    ui.label(asset.source).classes("text-[10px] w-24").style(
                        "color:#b0442f" if asset.source == "fixture" else "#3f7d4e"
                    )
                    if asset.selected:
                        ui.badge("selected", color="green-7").props("outline")
                    else:
                        def make_selected(aid=asset.id) -> None:
                            with get_session() as session:
                                row = session.get(VideoAsset, aid)
                                ClipManager(session).select_take(row)
                            ui.notify("Take selected", type="positive")
                            ui.navigate.to(f"/project/{project_id}?tab=flow&t={int(time.time())}")

                        ui.button("Use this take", on_click=make_selected).props("flat dense size=sm")
                    ui.link("preview", project_media_url(asset.file_path), new_tab=True).classes("text-[11px]")


def _tab_voice(project_id: str) -> None:
    ui.link("Open Bangla Cartoon Voice Studio", "/voice-studio", new_tab=True).classes("text-sm text-weight-medium")
    with get_session() as session:
        audio = session.exec(
            select(AudioAsset).where(AudioAsset.project_id == project_id).order_by(AudioAsset.start_time)
        ).all()
        voice_track = ProjectPaths(project_id).audio_final / "complete_voice_track.wav"

    with ui.card().classes("studio-card p-5 w-full gap-3"):
        section("Bengali voice production")
        tts = get_tts()
        ui.label(
            f"Provider: {'Edge neural TTS (bn-BD)' if tts else 'unavailable'} · narrator {settings.tts_voice_male}"
        ).classes("text-xs").style(f"color:{MUTED}")
        ui.button(
            "Generate voice",
            icon="record_voice_over",
            on_click=lambda: start_job(project_id, "voice", lambda pipe, p: pipe.stage_voice(p), label="Voicing", tab="voice"),
        ).props("unelevated color=amber-9")
        if voice_track.exists():
            ui.label("Full voice track").classes("text-xs font-medium mt-2").style(f"color:{INK}")
            ui.audio(f"/media/{project_id}/audio/final/complete_voice_track.wav").props("controls").classes("w-full")

    if audio:
        section("Lines", f"{len(audio)} segments")
        for asset in audio[:80]:
            with ui.row().classes("w-full items-center gap-3 border-b py-1.5").style(f"border-color:{LINE}"):
                ui.label(f"{asset.start_time:6.2f}s").classes("text-[11px] font-mono w-16").style(f"color:{MUTED}")
                ui.label(asset.kind).classes("text-[10px] w-16").style(f"color:{MUTED}")
                ui.label(asset.speaker or "—").classes("text-[10px] w-24").style(f"color:{MUTED}")
                ui.label(asset.text_bn[:70] + ("…" if len(asset.text_bn) > 70 else "")).classes(
                    "bn text-[11px] flex-1"
                ).style(f"color:{INK}")
                ui.audio(f"/media/{asset.file_path}").props("controls").classes("w-48")


def _tab_timeline(project_id: str, project: Project) -> None:
    with get_session() as session:
        timelines = session.exec(
            select(Timeline).where(Timeline.project_id == project_id).order_by(Timeline.version.desc())
        ).all()
        sub = session.exec(
            select(Subtitle).where(Subtitle.project_id == project_id).order_by(Subtitle.created_at.desc())
        ).first()
        renders = session.exec(
            select(RenderJob).where(RenderJob.project_id == project_id).order_by(RenderJob.created_at.desc())
        ).all()

    music_options = {"": "No music"} | {
        str(p): p.stem.replace("_", " ") for p in sorted(MUSIC_DIR.glob("*")) if p.is_file()
    }

    with ui.card().classes("studio-card p-5 w-full gap-3"):
        section("Assemble and render")
        with ui.row().classes("gap-3 items-end flex-wrap"):
            music = ui.select(music_options, value="", label="Music bed").classes("w-64").props("outlined")
            profile = ui.select(
                {k: v["label"] for k, v in EXPORT_PROFILES.items()},
                value=project.export_profile,
                label="Export profile",
            ).classes("w-64").props("outlined")
            quality = ui.select(
                {"draft": "Draft (fast)", "standard": "Standard", "premium": "Premium (slow)"},
                value="standard",
                label="Quality",
            ).classes("w-48").props("outlined")

        with ui.row().classes("gap-2"):
            ui.button(
                "Build timeline",
                icon="view_timeline",
                on_click=lambda: start_job(
                    project_id, "timeline",
                    lambda pipe, p: {"clips": len(pipe.build_timeline(p, profile.value).clips)},
                    label="Building timeline", tab="timeline",
                ),
            ).props("outline")
            ui.button(
                "Render video",
                icon="movie",
                on_click=lambda: start_job(
                    project_id, "render",
                    lambda pipe, p: pipe.stage_render(
                        p, profile=profile.value, quality=quality.value,
                        music=Path(music.value) if music.value else None,
                    ),
                    label="Rendering", tab="export",
                ),
            ).props("unelevated color=amber-9")
            ui.button(
                "Subtitles",
                icon="subtitles",
                on_click=lambda: start_job(project_id, "subtitles", lambda pipe, p: pipe.stage_subtitles(p), label="Subtitles", tab="timeline"),
            ).props("outline")

        if sub:
            ui.label(f"Subtitles: {len(sub.segments_json)} segments").classes("text-xs").style(f"color:{MUTED}")
            with ui.row().classes("gap-3"):
                ui.link("SRT", f"/media/{sub.srt_path}", new_tab=True).classes("text-xs")
                ui.link("ASS", f"/media/{sub.ass_path}", new_tab=True).classes("text-xs")

    if timelines:
        latest = timelines[0]
        section("Timeline", f"v{latest.version} · {latest.duration/60:.2f} min · {len(latest.clips_json)} clips")
        for clip in latest.clips_json[:60]:
            with ui.row().classes("w-full items-center gap-3 border-b py-1").style(f"border-color:{LINE}"):
                ui.label(clip["shot_key"]).classes("text-[11px] font-mono w-40").style(f"color:{INK}")
                ui.label(f"{clip['start']:6.2f} → {clip['start'] + clip['duration']:6.2f}s").classes(
                    "text-[11px] font-mono w-40"
                ).style(f"color:{MUTED}")
                ui.label(f"{clip['duration']:.2f}s").classes("text-[11px]").style(f"color:{MUTED}")
                ui.label(clip.get("transition", "")).classes("text-[10px] ml-auto").style("color:#a49b88")

    if renders:
        section("Render history")
        for job in renders[:8]:
            with ui.row().classes("w-full items-center gap-3 border-b py-1").style(f"border-color:{LINE}"):
                ui.label(job.created_at.strftime("%d %b %H:%M")).classes("text-[11px] w-32").style(f"color:{MUTED}")
                ui.label(job.export_profile).classes("text-[11px] w-40").style(f"color:{INK}")
                ui.label(job.status).classes("text-[11px] font-mono").style(f"color:{stage_color(job.status)}")
                ui.label(f"{job.progress:.0f}%").classes("text-[11px]").style(f"color:{MUTED}")
                if job.output_path:
                    ui.link("open", project_media_url(job.output_path), new_tab=True).classes("text-[11px]")


def _tab_qc(project_id: str) -> None:
    with get_session() as session:
        report = session.exec(
            select(QualityReport).where(QualityReport.project_id == project_id).order_by(QualityReport.created_at.desc())
        ).first()

    with ui.card().classes("studio-card p-5 w-full gap-3"):
        section("Quality control")
        ui.button(
            "Run quality check",
            icon="fact_check",
            on_click=lambda: start_job(project_id, "qc", lambda pipe, p: pipe.stage_qc(p), label="Quality check", tab="qc"),
        ).props("unelevated color=amber-9")

        if report is None:
            ui.label("No report yet.").classes("text-xs").style(f"color:{MUTED}")
            return

        with ui.row().classes("gap-3 flex-wrap"):
            stat_card("Passed", len(report.passed), "check_circle", "checks")
            stat_card("Failed", len(report.failed), "error", "critical")
            stat_card("Warnings", len(report.warnings), "warning", "advisory")
            stat_card("Production ready", "Yes" if report.production_ready else "No", "verified", "")

        for group, items, colour in (
            ("Failed", report.failed, "#b0442f"),
            ("Warnings", report.warnings, "#b07a2b"),
            ("Passed", report.passed, "#3f7d4e"),
        ):
            if not items:
                continue
            ui.label(group).classes("text-xs font-medium mt-3").style(f"color:{colour}")
            for item in items:
                with ui.row().classes("w-full items-start gap-2 py-0.5"):
                    ui.icon("circle" if group != "Passed" else "check").classes("text-[8px] mt-1").style(f"color:{colour}")
                    ui.label(item["check"]).classes("text-[11px] w-40").style(f"color:{INK}")
                    ui.label(item["detail"]).classes("text-[11px] flex-1").style(f"color:{MUTED}")


def _tab_export(project_id: str, project: Project) -> None:
    with get_session() as session:
        render = session.exec(
            select(RenderJob)
            .where(RenderJob.project_id == project_id, RenderJob.status == "COMPLETED")
            .order_by(RenderJob.created_at.desc())
        ).first()
        metadata = export_manager.build_metadata(session, project)

    with ui.card().classes("studio-card p-5 w-full gap-3"):
        section("Final video")
        if render and render.output_path:
            url = project_media_url(render.output_path)
            ui.video(url).classes("w-full rounded-lg").props("controls").style("max-height:520px")
            with ui.row().classes("gap-2"):
                ui.link("Open in new tab", url, new_tab=True).classes("text-xs")
                ui.button(
                    "Download MP4",
                    icon="download",
                    on_click=lambda: ui.download(str(resolve(render.output_path))),
                ).props("outline")
                ui.button(
                    "Export package",
                    icon="inventory_2",
                    on_click=lambda: _export_bundle(project_id),
                ).props("unelevated color=amber-9")
        else:
            empty_state("No rendered video yet", "Import clips, then render from the Timeline tab.")

    with ui.card().classes("studio-card p-5 w-full gap-3"):
        section("YouTube metadata")
        with ui.row().classes("w-full gap-4"):
            with ui.column().classes("flex-1 gap-1"):
                ui.label("Title").classes("text-[11px]").style(f"color:{MUTED}")
                ui.label(metadata["title_bn"]).classes("bn text-sm").style(f"color:{INK}")
                ui.label("Tags").classes("text-[11px] mt-2").style(f"color:{MUTED}")
                ui.label(", ".join(metadata["tags"])).classes("text-xs").style(f"color:{MUTED}")
                ui.label("Hashtags").classes("text-[11px] mt-2").style(f"color:{MUTED}")
                ui.label(" ".join(metadata["hashtags"])).classes("text-xs").style(f"color:{MUTED}")
            with ui.column().classes("flex-1 gap-1"):
                ui.label("Description").classes("text-[11px]").style(f"color:{MUTED}")
                ui.label(metadata["description"]).classes("bn text-xs whitespace-pre-wrap").style(f"color:{MUTED}")
                copy_button(metadata["description"], "Copy description")

    with ui.card().classes("studio-card p-5 w-full gap-2"):
        section("Publishing checklist", "saved with the project — manual upload is your step")
        steps = (
            "Upload the MP4",
            "Paste the Bengali description",
            "Upload subtitles_bn.srt as Bengali subtitles",
            "Set thumbnail.jpg",
            "Set video language to Bengali (Bangladesh)",
        )
        with get_session() as session:
            prefs = dict((session.get(Project, project_id).settings_json or {}))
            checked = prefs.get("publishing_checklist", {})

        def toggle(step: str, value: bool) -> None:
            with get_session() as session:
                row = session.get(Project, project_id)
                saved = dict(row.settings_json or {})
                state = dict(saved.get("publishing_checklist", {}))
                state[step] = bool(value)
                saved["publishing_checklist"] = state
                row.settings_json = saved
                session.add(row)

        for step in steps:
            ui.checkbox(step, value=bool(checked.get(step)), on_change=lambda e, s=step: toggle(s, e.value)).classes("text-xs")


# ======================================================================
def _export_bundle(project_id: str) -> None:
    with get_session() as session:
        project = session.get(Project, project_id)
        result = export_manager.export_bundle(session, project)
    ui.notify(f"Package ready: {len(result['files'])} files", type="positive", timeout=8000)
    ui.navigate.to(f"/project/{project_id}?tab=export&t={int(time.time())}")


def _recover_jobs() -> None:
    count = get_job_manager().recover_interrupted()
    ui.notify(f"{count} interrupted job(s) marked failed — retry them from the project", type="warning")


def _clear_work() -> None:
    removed = 0
    for work in PROJECTS_DIR.glob("*/exports/work"):
        for file in work.rglob("*"):
            if file.is_file():
                file.unlink(missing_ok=True)
                removed += 1
    ui.notify(f"Removed {removed} temporary render files", type="info")


def _ffmpeg_version() -> str:
    import subprocess

    try:
        out = subprocess.run([settings.ffmpeg, "-version"], capture_output=True, text=True, timeout=10)
        return out.stdout.splitlines()[0].split("version")[1].strip().split(" ")[0]
    except Exception:  # noqa: BLE001
        return "not found"
