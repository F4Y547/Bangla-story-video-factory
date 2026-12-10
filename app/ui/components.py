"""Shared UI building blocks for the studio shell."""
from __future__ import annotations

import time
from contextlib import contextmanager
from typing import Callable, Optional

from nicegui import ui

from ..db import get_session
from ..models import GenerationJob, JobStatus, Project
from ..pipeline.job_manager import get_job_manager
from ..pipeline.production import ProductionPipeline

NAV = [
    ("/", "Dashboard", "space_dashboard"),
    ("/new", "New Story", "auto_awesome"),
    ("/projects", "Story Library", "library_books"),
    ("/voice-studio", "Voice Studio", "graphic_eq"),
    ("/settings", "Settings", "settings"),
]

# Dark cinematic studio palette. INK is the light foreground text colour used by
# inline styles throughout the pages; PANEL is the deep navy surface colour.
INK = "#e8edf4"
PANEL = "#121a26"
PANEL_DEEP = "#0d131c"
CREAM = "#0e141d"
LINE = "#2b3848"
ACCENT = "#f0a44a"
MUTED = "#9db0c4"

STYLE = """
<style>
  @font-face {
    font-family: 'Noto Sans Bengali Local';
    src: url('/assets/fonts/NotoSansBengali-Regular.ttf') format('truetype');
    font-display: swap;
  }
  body {
    font-family: 'Inter','Segoe UI',system-ui,sans-serif;
    background: radial-gradient(1200px 620px at 85%% -10%%, #1b2b3d 0%%, %(cream)s 55%%);
    color: %(ink)s;
  }
  .bn { font-family: 'Noto Sans Bengali Local','Noto Sans Bengali','Nirmala UI','Vrinda',sans-serif; line-height:1.9; }
  .mono, .prompt-box { font-family: ui-monospace,'Cascadia Mono','Consolas',monospace; }
  .prompt-box {
    white-space: pre-wrap; font-size: 12px; line-height: 1.6;
    background: %(panel_deep)s; border: 1px solid %(line)s; border-radius: 10px; padding: 12px;
  }
  .q-card { border-radius: 14px !important; }
  .studio-card {
    background: linear-gradient(160deg, rgba(33,46,63,.96), rgba(18,26,38,.96));
    border: 1px solid %(line)s; border-radius: 14px;
    box-shadow: 0 8px 26px rgba(0,0,0,.22); color: %(ink)s;
  }
  .studio-card:hover { border-color: rgba(240,164,74,.45); transition: border-color .18s ease; }
  .nav-active { background: rgba(240,164,74,.14) !important; border-left:3px solid %(accent)s; }
  .stage-dot { width:9px; height:9px; border-radius:50%%; display:inline-block; }
  .tab-active { color: %(accent)s !important; }
  .studio-label { color: %(muted)s; }
  .studio-input input, .studio-input textarea { color: %(ink)s !important; }
  ::-webkit-scrollbar { width:10px; height:10px; }
  ::-webkit-scrollbar-thumb { background:#34445a; border-radius:6px; }
</style>
""" % {"cream": CREAM, "line": LINE, "accent": ACCENT, "ink": INK,
       "panel_deep": PANEL_DEEP, "muted": MUTED}


@contextmanager
def shell(active: str = "/"):
    ui.add_head_html(STYLE)
    with ui.header().classes("items-center justify-between px-6 py-3").style(f"background:{PANEL}"):
        with ui.row().classes("items-center gap-3"):
            ui.icon("movie_filter").classes("text-2xl").style("color:#e9b872")
            with ui.column().classes("gap-0"):
                ui.label("Bangla Story Video Factory").classes("text-white text-base font-semibold leading-tight")
                ui.label("স্টোরি থেকে সম্পূর্ণ ভিডিও").classes("bn text-[11px] leading-tight").style("color:#9fb0c3")
        with ui.row().classes("items-center gap-2"):
            ui.badge("MVP", color="amber-8").props("outline")
            ui.button("New Story", icon="add", on_click=lambda: ui.navigate.to("/new")).props("flat dense").classes("text-white")

    with ui.left_drawer(value=True, bordered=False).classes("p-2").style(f"background:{PANEL}"):
        for target, label, icon in NAV:
            is_active = target == active
            with ui.row().classes(
                f"items-center gap-3 w-full px-3 py-2 rounded-lg cursor-pointer "
                f"{'nav-active' if is_active else ''}"
            ).on("click", lambda t=target: ui.navigate.to(t)):
                ui.icon(icon).style("color:#e9b872" if is_active else "color:#8fa1b5")
                ui.label(label).classes("text-sm " + ("text-white font-medium" if is_active else "")).style(
                    "" if is_active else "color:#c3cfdb"
                )

    with ui.column().classes("w-full p-6 gap-5").style(f"max-width:1400px;margin:0 auto;"):
        yield


def page_title(title: str, subtitle: str = "", actions: Optional[Callable] = None) -> None:
    with ui.row().classes("w-full items-end justify-between gap-4"):
        with ui.column().classes("gap-1"):
            ui.label(title).classes("text-2xl font-semibold").style(f"color:{INK}")
            if subtitle:
                ui.label(subtitle).classes("text-sm").style(f"color:{MUTED}")
        if actions:
            with ui.row().classes("gap-2"):
                actions()


def stat_card(label: str, value: str, icon: str, hint: str = "") -> None:
    with ui.card().classes("studio-card p-4 gap-1 flex-1 min-w-[150px]"):
        with ui.row().classes("items-center justify-between w-full"):
            ui.label(label).classes("text-[11px] uppercase tracking-wide").style(f"color:{MUTED}")
            ui.icon(icon).classes("text-lg").style(f"color:{ACCENT}")
        ui.label(str(value)).classes("text-2xl font-semibold").style(f"color:{INK}")
        if hint:
            ui.label(hint).classes("text-[11px]").style(f"color:{MUTED}")


def section(title: str, hint: str = ""):
    with ui.row().classes("items-center gap-2 mt-2"):
        ui.label(title).classes("text-base font-semibold").style(f"color:{INK}")
        if hint:
            ui.label(hint).classes("text-xs").style(f"color:{MUTED}")


def stage_color(status: str) -> str:
    return {
        "COMPLETED": "#3f7d4e",
        "RUNNING": "#c98a2b",
        "FAILED": "#b0442f",
        "QUEUED": "#7a6ea8",
        "WAITING_FOR_APPROVAL": "#b07a2b",
    }.get(status, "#b8b0a0")


STAGE_LABELS = {
    "story": "Story",
    "script": "Script",
    "characters": "Characters",
    "storyboard": "Storyboard",
    "prompts": "Prompts",
    "flow_package": "Flow package",
    "voice": "Voice",
    "subtitles": "Subtitles",
    "timeline": "Timeline",
    "render": "Render",
    "qc": "Quality control",
}


def stage_row(name: str, status: str, detail: str = "") -> None:
    with ui.row().classes("items-center gap-3 w-full py-1.5 border-b").style(f"border-color:{LINE}"):
        ui.element("span").classes("stage-dot").style(f"background:{stage_color(status)}")
        ui.label(STAGE_LABELS.get(name, name.replace("_", " ").title())).classes("text-sm w-32").style(f"color:{INK}")
        ui.label(status or "PENDING").classes("text-[11px] font-mono").style(f"color:{stage_color(status)}")
        ui.label(detail).classes("text-xs ml-auto").style(f"color:{MUTED}")


def _cancel_job(job_id: str) -> None:
    from ..pipeline.job_manager import get_job_manager
    ok = get_job_manager().cancel(job_id)
    ui.notify("Cancellation requested" if ok else "Job is no longer running",
              type="warning" if ok else "info", position="bottom-right")


def retry_job_button(project_id: str, job_id: str, stage: str) -> None:
    """A real retry that re-submits through the shared job manager."""
    from ..pipeline.production import ProductionPipeline, PipelineError

    def do_retry() -> None:
        def job_fn(progress):
            with get_session() as session:
                project = session.get(Project, project_id)
                if project is None:
                    raise RuntimeError("project not found")
                pipe = ProductionPipeline(session, progress=progress)
                fn = getattr(pipe, f"stage_{stage}", None)
                if fn is None:
                    raise PipelineError(f"stage {stage} cannot be retried here")
                return fn(project)
        get_job_manager().submit(project_id, stage, job_fn)
        ui.notify("Retry queued", type="info", position="bottom-right")

    ui.button("Retry", icon="restart_alt", on_click=do_retry).props("flat dense size=sm")


def start_job(
    project_id: str,
    stage: str,
    runner: Callable[[ProductionPipeline, Project], dict],
    label: str = "",
    tab: str = "overview",
    notify_only: bool = False,
) -> Optional[str]:
    """Submit a pipeline stage and reload the workspace when it finishes."""
    label = label or stage.replace("_", " ")

    def job_fn(progress):
        with get_session() as session:
            project = session.get(Project, project_id)
            if project is None:
                raise RuntimeError("project not found")
            return runner(ProductionPipeline(session, progress=progress), project)

    row = get_job_manager().submit(project_id, stage, job_fn)
    ui.notify(f"{label} started", type="info", position="bottom-right")

    holder: dict = {}

    def poll() -> None:
        with get_session() as session:
            job = session.get(GenerationJob, row.id)
            status = job.status if job else JobStatus.FAILED.value
            pct = job.progress if job else 0
            message = job.message if job else ""
            error = job.error if job else "job row missing"
            elapsed = round((job.updated_at - job.created_at).total_seconds(), 1) if job else 0
        if status in (
            JobStatus.COMPLETED.value,
            JobStatus.FAILED.value,
            JobStatus.CANCELLED.value,
        ):
            timer = holder.get("timer")
            if timer is not None:
                timer.cancel()
            if status == JobStatus.COMPLETED.value:
                ui.notify(f"{label} complete", type="positive", position="bottom-right")
                if not notify_only:
                    ui.navigate.to(f"/project/{project_id}?tab={tab}&t={int(time.time())}")
            else:
                ui.notify(f"{label} failed: {error}", type="negative", timeout=15000, position="bottom-right")
        else:
            holder.get("bar").set_value(pct / 100 if pct else 0.02)
            holder.get("caption").set_text(f"{message or 'working'} — {pct:.0f}% · {elapsed:.0f}s elapsed")

    with ui.dialog().props("persistent") as dialog, ui.card().classes("w-[420px] p-5 gap-3"):
        ui.label(f"{label}…").classes("text-sm font-medium").style(f"color:{INK}")
        holder["bar"] = ui.linear_progress(value=0.02, show_value=False).props("rounded color=amber-8")
        holder["caption"] = ui.label("queued").classes("text-xs").style(f"color:{MUTED}")
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Cancel job", icon="cancel", on_click=lambda: _cancel_job(row.id)).props("flat dense color=negative")
            ui.button("Run in background", on_click=dialog.close).props("flat dense")
    dialog.open()
    holder["timer"] = ui.timer(1.0, poll)
    return row.id


def project_media_url(rel_path: str) -> str:
    if not rel_path:
        return ""
    return "/media/" + rel_path.replace("\\", "/").lstrip("/")


def copy_button(text: str, label: str = "Copy") -> None:
    import json

    def do_copy() -> None:
        ui.run_javascript(f"navigator.clipboard.writeText({json.dumps(text)})")
        ui.notify("Copied", type="positive", position="bottom-right")

    ui.button(label, icon="content_copy", on_click=do_copy).props("flat dense size=sm")


def empty_state(message: str, hint: str = "") -> None:
    with ui.card().classes("studio-card w-full p-8 items-center gap-2"):
        ui.icon("inbox").classes("text-3xl").style("color:#c9c0ad")
        ui.label(message).classes("text-sm").style(f"color:{INK}")
        if hint:
            ui.label(hint).classes("text-xs text-center").style(f"color:{MUTED}")
