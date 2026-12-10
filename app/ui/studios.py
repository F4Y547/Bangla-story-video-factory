"""Additional production studios, all backed by the shared service layer.

These panels are intentionally explicit about what is real: reference images are
uploaded by the operator, Veo is optional, and no control is rendered for a
feature that has no working backend.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from nicegui import ui
from sqlmodel import select

from ..config import MUSIC_DIR, SFX_DIR
from ..db import get_session
from ..models import Project, VideoAsset
from ..paths import resolve
from ..services import (
    ServiceError, ValidationError, asset_service, character_service,
    environment_service, project_service, script_service, story_service,
    subtitle_service, system_service, veo_service,
)
from .components import INK, MUTED, copy_button, empty_state, section

REF_TYPES = ("front", "side", "full_body", "back", "expression", "outfit", "pose")


def _notify_error(exc: Exception) -> None:
    ui.notify(str(exc), type="negative", position="bottom-right", timeout=8000)


def _refresh(tab: str = "overview") -> None:
    import time
    ui.navigate.to(f"?tab={tab}&t={int(time.time())}")


def _guard(fn, *args, tab: str = "story", **kwargs):
    try:
        fn(*args, **kwargs)
    except ServiceError as exc:
        _notify_error(exc)
        return
    ui.notify("Saved", type="positive", position="bottom-right")
    _refresh(tab)


# ----------------------------------------------------------------------
# Story actions
# ----------------------------------------------------------------------
def story_actions_with_project(project_id: str) -> None:
    """Story tools that need the current project row for regeneration."""
    with get_session() as s:
        project = s.get(Project, project_id)
        story = story_service.latest(s, project_id)
        versions = story_service.list_versions(s, project_id)
    if story is None or project is None:
        empty_state("No story yet", "Generate one from the Overview tab.")
        return
    from ..schemas import StoryRequest
    req = StoryRequest(
        idea=project.idea, genre=story.genre or project.genre,
        target_minutes=project.target_minutes, num_characters=3, moral=story.moral,
    )
    section("Story revision tools", "approved versions are never overwritten")
    with ui.row().classes("w-full gap-2 flex-wrap"):
        ui.button("Regenerate story", icon="auto_awesome",
                  on_click=lambda: _guard(story_service.regenerate, project, req, tab="story")).props("flat dense")
        ui.button("Rewrite first paragraph", icon="edit_note",
                  on_click=lambda: _guard(story_service.rewrite_paragraph, story.id, 0, "more vivid natural Bangla", tab="story")).props("flat dense")
        ui.button("Expand story", icon="expand_more",
                  on_click=lambda: _guard(story_service.expand, story.id, tab="story")).props("flat dense")
        ui.button("Shorten story", icon="expand_less",
                  on_click=lambda: _guard(story_service.shorten, story.id, tab="story")).props("flat dense")
        ui.button("Improve dialogue", icon="forum",
                  on_click=lambda: _guard(story_service.improve_dialogue, story.id, tab="story")).props("flat dense")
        ui.button("Reject story", icon="thumb_down",
                  on_click=lambda: _guard(story_service.reject, story.id, "needs another pass", tab="story")).props("flat dense color=negative")
    ui.label(f"Current version: v{story.version} · {story.approval}").classes("text-xs").style(f"color:{MUTED}")
    if len(versions) > 1:
        with ui.expansion("Version history").classes("w-full"):
            for v in versions:
                with ui.row().classes("w-full items-center justify-between"):
                    ui.label(f"v{v['version']} · {v['approval']} · {v['created_at'][:19]}").classes("text-xs")
                    ui.button("Restore as new draft", icon="restore",
                              on_click=lambda vid=v["id"]: _guard(story_service.restore_version, vid, tab="story")).props("flat dense size=sm")


# ----------------------------------------------------------------------
# Script editing
# ----------------------------------------------------------------------
def script_editor(project_id: str) -> None:
    with get_session() as s:
        script = script_service.latest(s, project_id)
        doc = script_service.load_doc(script) if script else None
    if doc is None:
        empty_state("No script yet", "Generate one from the Overview tab.")
        return
    scenes = doc.scenes
    section("Scene & shot editor", "stable IDs are preserved when reordering")
    with ui.row().classes("w-full gap-2 flex-wrap items-end"):
        scene_sel = ui.select(
            {sc.scene_id: f"{sc.scene_id} · {sc.title}" for sc in scenes},
            value=scenes[0].scene_id, label="Scene",
        ).classes("w-64").props("outlined dense")
        shot_sel = ui.select({}, label="Shot").classes("w-64").props("outlined dense")
        action_in = ui.input("Shot action", placeholder="Describe the on-screen action").classes("w-80").props("outlined dense")

    def _shot_options():
        with get_session() as s:
            current = script_service.load_doc(script_service.get(s, script.id))
        sc = next((x for x in current.scenes if x.scene_id == scene_sel.value), None)
        return {sh.shot_id: sh.shot_id for sh in sc.shots} if sc else {}

    def load_shots() -> None:
        shot_sel.set_options(_shot_options())
        opts = _shot_options()
        if opts:
            shot_sel.value = list(opts)[0]
            with get_session() as s:
                current = script_service.load_doc(script_service.get(s, script.id))
                sc = next((x for x in current.scenes if x.scene_id == scene_sel.value), None)
                sh = next((x for x in sc.shots if x.shot_id == shot_sel.value), None) if sc else None
                action_in.value = sh.action if sh else ""

    scene_sel.on_value_change(lambda e: load_shots())
    load_shots()

    def save_action() -> None:
        if shot_sel.value:
            _guard(script_service.update_shot, script.id, shot_sel.value, {"action": action_in.value}, tab="script")

    with ui.row().classes("w-full gap-2 flex-wrap"):
        ui.button("Save shot action", icon="save", on_click=save_action).props("flat dense")
        ui.button("Add scene", icon="add", on_click=lambda: _guard(script_service.add_scene, script.id, scene_sel.value, tab="script")).props("flat dense")
        ui.button("Duplicate scene", icon="content_copy",
                  on_click=lambda: _guard(script_service.duplicate_scene, script.id, scene_sel.value, tab="script")).props("flat dense")
        ui.button("Delete scene", icon="delete",
                  on_click=lambda: _guard(script_service.delete_scene, script.id, scene_sel.value, True, tab="script")).props("flat dense color=negative")
        ui.button("Add shot", icon="add_circle",
                  on_click=lambda: _guard(script_service.add_shot, script.id, scene_sel.value, tab="script")).props("flat dense")
        ui.button("Duplicate shot", icon="content_copy",
                  on_click=lambda: (_guard(script_service.duplicate_shot, script.id, shot_sel.value, tab="script") if shot_sel.value else None)).props("flat dense")
        ui.button("Delete shot", icon="delete_sweep",
                  on_click=lambda: (_guard(script_service.delete_shot, script.id, shot_sel.value, True, tab="script") if shot_sel.value else None)).props("flat dense color=negative")
        ui.button("Regenerate scene", icon="restart_alt",
                  on_click=lambda: _guard(script_service.regenerate_scene, script.id, scene_sel.value, tab="script")).props("flat dense")
        ui.button("Regenerate shot", icon="restart_alt",
                  on_click=lambda: (_guard(script_service.regenerate_shot, script.id, shot_sel.value, tab="script") if shot_sel.value else None)).props("flat dense")
        ui.button("Split shot", icon="call_split",
                  on_click=lambda: (_guard(script_service.split_shot, script.id, shot_sel.value, tab="script") if shot_sel.value else None)).props("flat dense")
        ui.button("Merge with next", icon="merge",
                  on_click=lambda: _merge_next(script.id, scene_sel.value, shot_sel.value)).props("flat dense")

    with ui.expansion("Reorder scenes (stable IDs)").classes("w-full"):
        ids = [sc.scene_id for sc in scenes]
        order_in = ui.input("Comma-separated scene IDs", value=", ".join(ids)).classes("w-full")
        ui.button("Apply scene order", icon="reorder",
                  on_click=lambda: _guard(script_service.reorder_scenes, script.id,
                                          [x.strip() for x in order_in.value.split(",") if x.strip()], tab="script")).props("flat dense")


def _merge_next(script_id: str, scene_id: str, shot_id: str) -> None:
    with get_session() as s:
        doc = script_service.load_doc(script_service.get(s, script_id))
        scene = next((x for x in doc.scenes if x.scene_id == scene_id), None)
        if not scene:
            _notify_error(ValidationError("scene not found"))
            return
        ids = [x.shot_id for x in scene.shots]
    idx = ids.index(shot_id) if shot_id in ids else -1
    if idx < 0 or idx + 1 >= len(ids):
        _notify_error(ValidationError("select a shot that has a following shot"))
        return
    _guard(script_service.merge_shots, script_id, shot_id, ids[idx + 1], tab="script")


# ----------------------------------------------------------------------
# Characters & environments
# ----------------------------------------------------------------------
def character_studio(project_id: str) -> None:
    with get_session() as s:
        chars = character_service.list_characters(s, project_id)
        report = character_service.consistency_report(s, project_id)
    if not chars:
        empty_state("No characters yet", "Generate a story to create the cast.")
        return
    ui.label(report["warning"]).classes("text-xs").style(f"color:#e9a23b")
    ui.label(f"{report['shots_without_references']} shot(s) have characters without approved references.").classes("text-xs").style(f"color:{MUTED}")
    for item in chars:
        with ui.expansion(f"{item['name_bn'] or item['name']} · {item['char_key']}").classes("w-full"):
            with ui.row().classes("w-full gap-3 flex-wrap items-end"):
                outfit = ui.input("Outfit", value=item["fields"]["outfit"]).classes("w-64").props("outlined dense")
                voice = ui.input("Voice (Edge voice id or male/female/child)",
                                 value=(item["voice_profile"] or {}).get("voice", "male")).classes("w-72").props("outlined dense")
                locked = ui.checkbox("Lock identity", value=item["locked"])
                ui.button("Save", icon="save", on_click=lambda cid=item["id"], o=outfit, v=voice, l=locked: _save_character(cid, o.value, v.value, l.value)).props("flat dense")
            with ui.row().classes("w-full gap-2 flex-wrap"):
                for ref in item["references"]:
                    color = "positive" if ref["approval"] == "APPROVED" and ref["exists"] else "negative"
                    ui.badge(f"{ref['type']} v{ref['version']} · {ref['approval']}", color=color).props("outline")
            with ui.row().classes("w-full gap-2 flex-wrap items-end"):
                ref_type = ui.select({t: t for t in REF_TYPES}, value="front", label="Reference type").classes("w-48").props("outlined dense")
                ref_upload = ui.upload(on_upload=lambda e, cid=item["id"], rt=ref_type: _upload_reference(e, cid, rt.value),
                                       auto_upload=True, label="Upload reference").props("accept=.png,.jpg,.jpeg,.webp max-files=1")
                ui.button("Copy all reference prompts", icon="content_copy",
                          on_click=lambda cid=item["id"]: _copy_ref_prompts(cid)).props("flat dense")


def _save_character(char_id: str, outfit: str, voice: str, locked: bool) -> None:
    try:
        with get_session() as s:
            character_service.update_character(s, char_id, {"outfit": outfit, "locked": locked})
            character_service.assign_voice(s, char_id, voice)
    except ServiceError as exc:
        _notify_error(exc)
        return
    ui.notify("Character saved", type="positive", position="bottom-right")


async def _upload_reference(e, char_id: str, asset_type: str) -> None:
    import tempfile
    from pathlib import Path
    for file in e.files:
        suffix = Path(file.name).suffix.lower()
        if suffix not in {".png", ".jpg", ".jpeg", ".webp"}:
            ui.notify("Use PNG, JPEG or WEBP", type="negative")
            continue
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            tmp.write(await file.read())
            path = Path(tmp.name)
        try:
            with get_session() as s:
                character_service.attach_reference(s, char_id, asset_type, path)
        except ServiceError as exc:
            _notify_error(exc)
        finally:
            path.unlink(missing_ok=True)
    ui.notify("Reference imported", type="positive")
    _refresh("characters")


def _copy_ref_prompts(char_id: str) -> None:
    with get_session() as s:
        prompts = character_service.reference_prompts(s, char_id)
    copy_button("\n\n".join(f"=== {k} ===\n{v}" for k, v in prompts.items()), "Copy prompts (click)")


def environment_studio(project_id: str) -> None:
    with get_session() as s:
        envs = environment_service.list_environments(s, project_id)
    section("Environment design studio", "reusable locations with importable references")
    name_in = ui.input("New environment name", placeholder="নদীর পাড়").classes("w-64").props("outlined dense")
    ui.button("Add environment", icon="add", on_click=lambda: _create_env(project_id, name_in.value)).props("flat dense")
    for env in envs:
        with ui.expansion(f"{env['name_bn'] or env['name']} · {env['env_key']}").classes("w-full"):
            ui.label(env["description"] or "—").classes("text-xs").style(f"color:{MUTED}")
            with ui.row().classes("w-full gap-2 flex-wrap items-end"):
                arch = ui.input("Architecture", value=env["architecture"]).classes("w-72").props("outlined dense")
                props_in = ui.input("Props (comma separated)", value=", ".join(env["props"])).classes("w-72").props("outlined dense")
                ui.button("Save", icon="save", on_click=lambda eid=env["id"], a=arch, p=props_in: _save_env(eid, a.value, p.value)).props("flat dense")
            ui.button("Copy reference prompt", icon="content_copy",
                      on_click=lambda eid=env["id"]: _copy_env_prompt(eid)).props("flat dense")
            for ref in env["references"]:
                ui.badge("reference present" if ref["exists"] else "reference missing",
                         color="positive" if ref["exists"] else "negative").props("outline")


def _create_env(project_id: str, name: str) -> None:
    try:
        with get_session() as s:
            project = s.get(Project, project_id)
            if project:
                environment_service.create_environment(s, project, name, name)
    except ServiceError as exc:
        _notify_error(exc)
        return
    _refresh("environments")


def _save_env(env_id: str, arch: str, props: str) -> None:
    try:
        with get_session() as s:
            environment_service.update_environment(s, env_id, {
                "architecture": arch,
                "props": [x.strip() for x in props.split(",") if x.strip()],
            })
    except ServiceError as exc:
        _notify_error(exc)
        return
    ui.notify("Environment saved", type="positive")


def _copy_env_prompt(env_id: str) -> None:
    with get_session() as s:
        prompt = environment_service.reference_prompt(s, env_id)
    copy_button(prompt, "Copy reference prompt (click)")


# ----------------------------------------------------------------------
# Subtitles
# ----------------------------------------------------------------------
def subtitle_studio(project_id: str) -> None:
    with get_session() as s:
        try:
            style = subtitle_service.get_style(s, project_id)
            segs = subtitle_service.segments(s, project_id)
        except ServiceError as exc:
            empty_state(str(exc), "Generate voice, then subtitles from the Overview tab.")
            return
    section("Bengali subtitle studio", "timings are rebuilt from measured voice audio")
    with ui.row().classes("w-full gap-3 flex-wrap items-end"):
        size = ui.number("Font size", value=style["font_size"], min=12, max=160).classes("w-32").props("outlined dense")
        outline = ui.number("Outline", value=style["outline"], min=0, max=8).classes("w-28").props("outlined dense")
        align = ui.select({2: "Bottom centre", 8: "Top centre", 1: "Bottom left"}, value=style["alignment"], label="Position").classes("w-40").props("outlined dense")
        labels = ui.checkbox("Speaker labels", value=style["speaker_labels"])
        maxchars = ui.number("Max chars / line", value=style["max_chars"], min=12, max=80).classes("w-36").props("outlined dense")
        ui.button("Apply style", icon="palette", on_click=lambda: _apply_subtitle_style(project_id, size.value, outline.value, align.value, labels.value, maxchars.value)).props("flat dense")

    with ui.row().classes("w-full gap-3 flex-wrap items-end"):
        offset = ui.number("Timing offset (s)", value=0.0, step=0.1).classes("w-40").props("outlined dense")
        ui.button("Shift all subtitles", icon="access_time",
                  on_click=lambda: _adjust_subs(project_id, offset.value, 1.0)).props("flat dense")
        ui.button("Regenerate from voice", icon="restart_alt",
                  on_click=lambda: _guard(subtitle_service.regenerate, project_id, tab="subtitles")).props("flat dense")

    with get_session() as s:
        paths = subtitle_service.export_paths(s, project_id)
    with ui.row().classes("w-full gap-2"):
        ui.button("Download SRT", icon="download", on_click=lambda: ui.download(paths["srt"])).props("flat dense")
        ui.button("Download ASS", icon="download", on_click=lambda: ui.download(paths["ass"])).props("flat dense")

    section("Preview & edit", f"{len(segs)} segments")
    for seg in segs[:200]:
        with ui.row().classes("w-full items-start gap-3 border-b py-2").style(f"border-color:#2b3848"):
            ui.label(f"#{seg['index']}  {seg['start']:.2f}–{seg['end']:.2f}s").classes("text-[11px] font-mono w-48").style(f"color:{MUTED}")
            ui.column().classes("gap-0 flex-1 bn text-sm").style(f"color:{INK}")
            with ui.column().classes("gap-0 flex-1"):
                for line in seg.get("wrapped", [seg["text"]]):
                    ui.label(line).classes("bn text-sm").style(f"color:{INK}")
            text_in = ui.input("Edit text", value=seg["text"]).classes("w-64").props("outlined dense")
            ui.button("Save", icon="save", dense=True,
                      on_click=lambda idx=seg["index"], t=text_in: _guard(subtitle_service.edit_segment, project_id, idx, None, None, t.value, tab="subtitles")).props("flat dense size=sm")


def _apply_subtitle_style(project_id, size, outline, align, labels, maxchars) -> None:
    try:
        with get_session() as s:
            subtitle_service.set_style(s, project_id, {
                "font_size": int(size or 48), "outline": int(outline or 3),
                "alignment": int(align or 2), "speaker_labels": bool(labels),
                "max_chars": int(maxchars or 42),
            })
    except ServiceError as exc:
        _notify_error(exc)
        return
    ui.notify("Subtitle style applied", type="positive")
    _refresh("subtitles")


def _adjust_subs(project_id, offset, scale) -> None:
    try:
        with get_session() as s:
            subtitle_service.adjust_timing(s, project_id, float(offset or 0), float(scale or 1))
    except ServiceError as exc:
        _notify_error(exc)
        return
    ui.notify("Timing updated", type="positive")
    _refresh("subtitles")


# ----------------------------------------------------------------------
# Music / SFX library
# ----------------------------------------------------------------------
def audio_library_studio(project_id: str) -> None:
    section("Music & sound effects library", "unknown licences are never labelled royalty-free")
    kind = ui.toggle({"music": "Music", "sfx": "SFX"}, value="music")
    search = ui.input("Search files").classes("w-64").props("outlined dense")
    holder = ui.column().classes("w-full gap-2")

    def render() -> None:
        holder.clear()
        with holder:
            for item in asset_service.list_library(kind.value, search.value):
                with ui.row().classes("w-full items-center gap-3 border-b py-1").style("border-color:#2b3848"):
                    ui.icon("audiotrack").style(f"color:{INK}")
                    ui.label(item["name"]).classes("text-sm flex-1").style(f"color:{INK}")
                    ui.badge(item["license"], color="positive" if item["licensing_verified"] else "orange-9").props("outline")
                    ui.button("Assign", icon="add", dense=True,
                              on_click=lambda n=item["name"], k=kind.value: _assign_audio(project_id, k, n)).props("flat dense size=sm")
                    ui.button("Delete", icon="delete", dense=True,
                              on_click=lambda n=item["name"], k=kind.value: _delete_audio(k, n)).props("flat dense size=sm color=negative")

    search.on_value_change(lambda e: render())
    kind.on_value_change(lambda e: render())
    render()
    ui.upload(on_upload=lambda e: _upload_audio(e, kind.value), auto_upload=True,
              label="Upload audio (MP3/WAV/OGG/M4A/FLAC)").props("accept=.mp3,.wav,.ogg,.m4a,.flac,.aac max-files=1")


async def _upload_audio(e, kind: str) -> None:
    for file in e.files:
        try:
            asset_service.upload_library(kind, file.name, await file.read())
        except ServiceError as exc:
            _notify_error(exc)
            return
    ui.notify("Uploaded — set a verified licence before publishing", type="warning")
    _refresh("audio")


def _assign_audio(project_id: str, kind: str, name: str) -> None:
    try:
        with get_session() as s:
            asset_service.assign(s, project_id, kind, name)
    except ServiceError as exc:
        _notify_error(exc)
        return
    ui.notify("Assigned to project", type="positive")


def _delete_audio(kind: str, name: str) -> None:
    try:
        asset_service.delete_library(kind, name, confirm=True)
    except ServiceError as exc:
        _notify_error(exc)
        return
    _refresh("audio")


# ----------------------------------------------------------------------
# Project library management
# ----------------------------------------------------------------------
def library_controls(refresh) -> None:
    search = ui.input("Search projects", placeholder="title or idea").classes("w-64").props("outlined dense")
    status = ui.select({"": "All", "PENDING": "Pending", "RUNNING": "Running", "COMPLETED": "Completed", "ARCHIVED": "Archived"},
                       value="", label="Status").classes("w-40").props("outlined dense")
    sort = ui.select({"updated_at": "Modified", "created_at": "Created", "title": "Title"},
                     value="updated_at", label="Sort by").classes("w-40").props("outlined dense")
    ui.button("Apply filters", icon="filter_alt", on_click=lambda: refresh(search.value, status.value, sort.value)).props("flat dense")


def project_row_actions(project: dict, refresh) -> None:
    with ui.row().classes("gap-1"):
        ui.button("Open", icon="open_in_new", dense=True,
                  on_click=lambda: ui.navigate.to(f"/project/{project['id']}")).props("flat dense size=sm")
        ui.button("Rename", icon="edit", dense=True, on_click=lambda: _rename_project(project)).props("flat dense size=sm")
        ui.button("Duplicate", icon="content_copy", dense=True,
                  on_click=lambda: _project_action(project_service.duplicate, project["id"])).props("flat dense size=sm")
        ui.button("Archive", icon="archive", dense=True,
                  on_click=lambda: _project_action(project_service.archive, project["id"])).props("flat dense size=sm")
        ui.button("Backup", icon="backup", dense=True,
                  on_click=lambda: _project_action(project_service.backup, project["id"])).props("flat dense size=sm")
        ui.button("Delete", icon="delete", dense=True,
                  on_click=lambda: _project_action(project_service.delete, project["id"], True)).props("flat dense size=sm color=negative")


def _rename_project(project: dict) -> None:
    with ui.dialog() as dialog, ui.card().classes("studio-card p-5 gap-3"):
        name = ui.input("Project title", value=project["title"]).classes("w-72")
        with ui.row().classes("justify-end gap-2"):
            ui.button("Cancel", on_click=dialog.close).props("flat dense")
            ui.button("Save", on_click=lambda: (_project_action(project_service.rename, project["id"], name.value), dialog.close())).props("flat dense color=positive")
    dialog.open()


def _project_action(fn, project_id, *args) -> None:
    try:
        with get_session() as s:
            result = fn(s, project_id, *args)
        if fn is project_service.backup:
            ui.notify(f"Backup created: {Path(result).name}", type="positive")
            return
        ui.notify("Done", type="positive")
    except ServiceError as exc:
        _notify_error(exc)
        return
    import time
    ui.navigate.to(f"/projects?t={int(time.time())}")


def restore_controls() -> None:
    section("Restore a backup")
    with get_session() as s:
        backups = project_service.list_backups()
    if not backups:
        ui.label("No backups yet.").classes("text-xs").style(f"color:{MUTED}")
        return
    choice = ui.select({b["name"]: b["name"] for b in backups}, label="Backup").classes("w-80")
    with get_session() as s:
        from ..config import STORAGE_DIR
    ui.button("Restore as new project", icon="restore",
              on_click=lambda: _restore_backup(choice.value)).props("flat dense")


def _restore_backup(name: str) -> None:
    from ..config import STORAGE_DIR
    try:
        with get_session() as s:
            project = project_service.restore(s, STORAGE_DIR / "backups" / name)
        ui.notify(f"Restored as {project.title}", type="positive")
    except ServiceError as exc:
        _notify_error(exc)
        return
    import time
    ui.navigate.to(f"/projects?t={int(time.time())}")


# ----------------------------------------------------------------------
# Voice & Veo settings
# ----------------------------------------------------------------------
def voice_settings(project_id: str) -> None:
    with get_session() as s:
        project = s.get(Project, project_id)
        prefs = dict(project.settings_json or {}) if project else {}
    section("Narrator voice", "character voices are assigned in the Characters tab")
    with ui.row().classes("w-full gap-3 items-end flex-wrap"):
        voice = ui.input("Narrator Edge voice", value=prefs.get("narrator_voice", "") or "bn-BD-PradeepNeural").classes("w-72")
        rate = ui.input("Rate (e.g. -6%)", value=prefs.get("narrator_rate", "") or "-6%").classes("w-40")
        ui.button("Save voice settings", icon="save",
                  on_click=lambda: _save_voice(project_id, voice.value, rate.value)).props("flat dense")


def _save_voice(project_id, voice, rate) -> None:
    try:
        with get_session() as s:
            project = s.get(Project, project_id)
            prefs = dict(project.settings_json or {})
            prefs["narrator_voice"] = voice
            prefs["narrator_rate"] = rate
            project.settings_json = prefs
            s.add(project)
    except Exception as exc:  # noqa: BLE001
        _notify_error(exc)
        return
    ui.notify("Voice settings saved", type="positive")


def veo_status_panel(project_id: str) -> None:
    status = veo_service.status()
    section("Official Veo API (optional)", status["note"])
    ui.badge("mode: " + status["mode"], color="positive" if status["enabled"] else "grey-8").props("outline")
    if not status["enabled"]:
        ui.label("Enable with: pip install google-genai · GEMINI_API_KEY=… · BSVF_VIDEO_PROVIDER=veo").classes("text-xs").style(f"color:{MUTED}")


def health_panel() -> None:
    with get_session() as s:
        health = system_service.health(s)
    section("System health")
    for check in health["checks"]:
        with ui.row().classes("w-full items-center justify-between border-b py-1").style("border-color:#2b3848"):
            ui.label(check["name"]).classes("text-sm").style(f"color:{INK}")
            ui.label(f"{'OK' if check['ok'] else 'Unavailable'} · {check['detail'][:80]}").classes("text-xs").style(f"color:{MUTED}")
