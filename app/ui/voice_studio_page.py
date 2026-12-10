"""Bangla Cartoon Voice Studio — dedicated NiceGUI page.

Every control is connected to a service that writes real files. Long operations are
submitted to the persistent job manager; nothing expensive runs in a UI handler.
"""
from __future__ import annotations

import time
from pathlib import Path

from nicegui import ui
from sqlmodel import select
from starlette.requests import Request

from ..db import get_session
from ..models import Project, VoiceProfile
from ..pipeline.job_manager import get_job_manager
from ..providers.tts.base import TTSError
from ..services import ServiceError, voice_studio_service as vs
from .components import INK, MUTED, shell, section, start_job
from .components import page_title


def register_voice_page() -> None:
    @ui.page("/voice-studio")
    def voice_studio(request: Request) -> None:
        active_tab = request.query_params.get("tab", "dashboard")
        with shell("/voice-studio"):
            page_title(
                "Bangla Cartoon Voice Studio",
                "Local open-source Bengali TTS with real reference conditioning and FFmpeg voice effects.",
            )
            with get_session() as s:
                projects = s.exec(select(Project).order_by(Project.updated_at.desc())).all()
            project_id = projects[0].id if projects else ""
            project_sel = ui.select(
                {p.id: (p.title or p.idea[:40] or p.id) for p in projects},
                value=project_id, label="Project",
            ).classes("w-80").props("outlined dense")

            with ui.tabs().classes("w-full") as tabs:
                ui.tab("dashboard", "Dashboard")
                ui.tab("profiles", "Voice characters")
                ui.tab("dialogue", "Dialogue & batches")
                ui.tab("editing", "Take editor")
                ui.tab("model", "Model & settings")

            with ui.tab_panels(tabs, value=active_tab if active_tab in {"dashboard", "profiles", "dialogue", "editing", "model"} else "dashboard").classes("w-full bg-transparent"):
                with ui.tab_panel("dashboard"):
                    _dashboard(lambda: project_sel.value)
                with ui.tab_panel("profiles"):
                    _profiles(lambda: project_sel.value)
                with ui.tab_panel("dialogue"):
                    _dialogue(lambda: project_sel.value)
                with ui.tab_panel("editing"):
                    _editing(lambda: project_sel.value)
                with ui.tab_panel("model"):
                    _model_panel()


def _reload(tab: str = "dashboard") -> None:
    ui.navigate.to(f"/voice-studio?tab={tab}&t={int(time.time())}")


def _error(exc: Exception) -> None:
    ui.notify(str(exc), type="negative", timeout=9000, position="bottom-right")


def _project_id(getter) -> str:
    value = getter()
    if not value:
        ui.notify("Create a project first", type="warning")
    return value or ""


# ----------------------------------------------------------------------
def _dashboard(getter) -> None:
    providers = vs.providers()
    model = vs.model_status()
    hardware = vs.hardware()
    section("Voice dashboard", "all numbers come from the database and the audio files")
    with ui.row().classes("w-full gap-3 flex-wrap"):
        for item in providers["providers"]:
            ui.badge(f"{item['name']}: {'available' if item['available'] else 'not installed'}",
                     color="positive" if item["available"] else "orange-9").props("outline")
    with ui.row().classes("w-full gap-3 flex-wrap"):
        pid = _project_id(getter)
        if pid:
            with get_session() as s:
                stats = vs.stats(s, pid)
                jobs = stats["recent_jobs"]
            for label, value in (
                ("Profiles", stats["profiles"]), ("Dialogue lines", stats["lines"]),
                ("Approved lines", stats["approved_lines"]), ("Takes", stats["takes"]),
                ("Generated seconds", stats["generated_duration"]),
                ("Storage MB", round(stats["storage_bytes"] / 1048576, 2)),
            ):
                with ui.card().classes("studio-card p-4 gap-1 min-w-[150px]"):
                    ui.label(label).classes("text-[11px] uppercase").style(f"color:{MUTED}")
                    ui.label(str(value)).classes("text-xl font-semibold").style(f"color:{INK}")
    section("Model & hardware")
    ui.label(
        f"Model: {model['model']} · loaded: {model['loaded']} · device: {model['device']} · "
        f"CUDA: {hardware.get('cuda_available')} · RAM: {hardware.get('ram_gb')} GB · CPUs: {hardware.get('cpu_count')}"
    ).classes("text-xs").style(f"color:{MUTED}")
    ui.label(hardware.get("recommendation", "")).classes("text-xs").style(f"color:{MUTED}")
    section("Recent generation jobs")
    for job in jobs if pid else []:
        with ui.row().classes("w-full gap-3 border-b py-1").style("border-color:#2b3848"):
            ui.label(job["kind"]).classes("text-xs w-24").style(f"color:{INK}")
            ui.label(job["status"]).classes("text-xs w-24").style(f"color:{MUTED}")
            ui.linear_progress(value=job["progress"] / 100, show_value=False).props("rounded color=amber-8")


# ----------------------------------------------------------------------
def _profiles(getter) -> None:
    pid = _project_id(getter)
    section("Voice character library", "profiles with an empty project id are reusable across projects")
    with get_session() as s:
        profiles = vs.list_profiles(s, pid)
    with ui.row().classes("w-full gap-2 flex-wrap items-end"):
        name = ui.input("Profile name", placeholder="Narrator").classes("w-48").props("outlined dense")
        char = ui.input("Character name", placeholder="Hero").classes("w-48").props("outlined dense")
        identity = ui.input("Voice identity", placeholder="warm storyteller").classes("w-56").props("outlined dense")
        preset = ui.select({k: v["label"] for k, v in __import__("app.audio", fromlist=["PRESETS"]).PRESETS.items()},
                           value="normal_narrator", label="Processing preset").classes("w-52").props("outlined dense")
        ui.button("Create profile", icon="person_add",
                  on_click=lambda: _create_profile(pid, name.value, char.value, identity.value, preset.value)).props("flat dense")

    for profile in profiles:
        with ui.expansion(f"{profile['name']} · {profile['preset']}").classes("w-full studio-card"):
            with ui.row().classes("w-full gap-3 flex-wrap items-end"):
                voice_id = ui.input("Voice identity", value=profile["voice_identity"]).classes("w-56").props("outlined dense")
                preset_in = ui.select(
                    {k: v["label"] for k, v in __import__("app.audio", fromlist=["PRESETS"]).PRESETS.items()},
                    value=profile["preset"], label="Preset",
                ).classes("w-48").props("outlined dense")
                speed = ui.number("Speed", value=profile["speed"], min=0.5, max=2.0, step=0.05).classes("w-28").props("outlined dense")
                pitch = ui.number("Pitch (semitones)", value=profile["pitch_semitones"], min=-12, max=12, step=0.5).classes("w-36").props("outlined dense")
                vol = ui.number("Volume", value=profile["volume"], min=0.1, max=2.0, step=0.05).classes("w-28").props("outlined dense")
                active = ui.checkbox("Active", value=profile["is_active"])
                ui.button("Save", icon="save", dense=True,
                          on_click=lambda p=profile["id"], v=voice_id, pr=preset_in, sp=speed, pi=pitch, vo=vol, ac=active:
                          _update_profile(p, {"voice_identity": v.value, "preset": pr.value, "speed": sp.value,
                                              "pitch_semitones": pi.value, "volume": vo.value, "is_active": ac.value})).props("flat dense")
            transcript = ui.input("Exact reference transcript", value=profile["reference_transcript"],
                                  placeholder="The exact words spoken in the reference audio").classes("w-full").props("outlined dense")
            ui.upload(
                label="Upload reference audio (WAV/MP3/FLAC)", auto_upload=True,
                on_upload=lambda e, p=profile["id"], t=transcript: _upload_reference(e, p, t.value),
            ).props("accept=.wav,.mp3,.flac,.ogg,.m4a max-files=1")
            ui.label(
                f"Reference: {'attached · ' + str(round(profile['reference_duration'], 2)) + 's' if profile['reference_path'] else 'missing — IndicF5 requires one'}"
            ).classes("text-xs").style(f"color:{MUTED}")
            with ui.row().classes("w-full gap-2"):
                ui.button("Generate test sample", icon="graphic_eq",
                          on_click=lambda p=profile["id"]: _test_sample(pid, p)).props("flat dense")
                ui.button("Delete profile", icon="delete",
                          on_click=lambda p=profile["id"]: _delete_profile(p)).props("flat dense color=negative")
            ui.label(profile["notes"] or "Voice direction notes are descriptive, not model guarantees.").classes("text-xs").style(f"color:{MUTED}")


def _create_profile(pid, name, char, identity, preset) -> None:
    try:
        with get_session() as s:
            vs.create_profile(s, pid, name=name or "", character_name=char or "", voice_identity=identity or "", preset=preset)
    except ServiceError as exc:
        _error(exc)
        return
    ui.notify("Voice profile created", type="positive")
    _reload("profiles")


def _update_profile(profile_id, changes) -> None:
    try:
        with get_session() as s:
            vs.update_profile(s, profile_id, changes)
    except ServiceError as exc:
        _error(exc)
        return
    ui.notify("Saved", type="positive")


async def _upload_reference(e, profile_id, transcript) -> None:
    import tempfile
    for file in e.files:
        suffix = Path(file.name).suffix.lower()
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            tmp.write(await file.read())
            path = Path(tmp.name)
        try:
            with get_session() as s:
                vs.upload_reference(s, profile_id, path, transcript)
        except ServiceError as exc:
            _error(exc)
        finally:
            path.unlink(missing_ok=True)
    ui.notify("Reference attached", type="positive")
    _reload("profiles")


def _test_sample(pid, profile_id) -> None:
    def job_fn(progress):
        from ..audio import apply_effects
        from ..editor.media import wav_duration
        from ..paths import ProjectPaths, resolve
        from ..providers.tts.base import configured_tts_or_error
        from ..providers.tts.base import TTSSpec
        provider = configured_tts_or_error()
        with get_session() as s:
            profile = s.get(VoiceProfile, profile_id)
            ref, text = vs._reference_for(s, profile)
        paths = ProjectPaths(pid).ensure()
        raw = paths.audio / f"test_{profile_id}_raw.wav"
        out = paths.audio / f"test_{profile_id}.wav"
        spec = TTSSpec(text="একদিন এক গ্রামে এক অদ্ভুত ঘটনা ঘটল।", out_path=raw,
                       reference_audio=str(ref), reference_text=text,
                       metadata={"reference_audio": str(ref), "reference_text": text})
        provider.synthesize_many([spec], progress=lambda n, total: progress(n / max(1, total) * 100, "testing"))
        apply_effects(raw, out, normalize=True)
        raw.unlink(missing_ok=True)
        return {"path": str(out), "duration": round(wav_duration(out), 3)}
    get_job_manager().submit(pid, "voice_test", job_fn, kind="voice_test")
    ui.notify("Test sample queued", type="info")


def _delete_profile(profile_id) -> None:
    with ui.dialog() as dialog, ui.card().classes("studio-card p-5 gap-3"):
        ui.label("Delete this voice profile and its reference?").classes("text-sm")
        with ui.row().classes("justify-end gap-2"):
            ui.button("Cancel", on_click=dialog.close).props("flat dense")
            ui.button("Delete", color="negative", on_click=lambda: (_do_delete(profile_id), dialog.close())).props("flat dense")
    dialog.open()


def _do_delete(profile_id) -> None:
    try:
        with get_session() as s:
            vs.delete_profile(s, profile_id, confirm=True)
    except ServiceError as exc:
        _error(exc)
        return
    _reload("profiles")


# ----------------------------------------------------------------------
def _dialogue(getter) -> None:
    pid = _project_id(getter)
    section("Dialogue generation", "extracted from the project's script; originals are never rewritten")
    ui.button("Import dialogue from script", icon="import_contacts",
              on_click=lambda: _extract(pid)).props("flat dense color=amber-8")
    ui.button("Generate all missing", icon="bolt",
              on_click=lambda: _batch(pid, all_missing=True)).props("flat dense")
    ui.button("Assemble project audio", icon="graphic_eq",
              on_click=lambda: _assemble(pid)).props("flat dense")
    ui.button("Sync subtitles to voice", icon="subtitles",
              on_click=lambda: _sync(pid)).props("flat dense")

    with get_session() as s:
        profiles = vs.list_profiles(s, pid)
        lines = vs.list_lines(s, pid)
    options = {p["id"]: p["name"] for p in profiles if p["is_active"]}
    for line in lines:
        with ui.card().classes("studio-card p-3 w-full gap-2"):
            with ui.row().classes("w-full items-center justify-between gap-3"):
                ui.label(f"{line['line_key']} · {line['character']}").classes("text-xs font-mono").style(f"color:{MUTED}")
                ui.badge(line["status"], color="positive" if line["status"] == "APPROVED" else "amber-8").props("outline")
            ui.label(line["text_original"]).classes("bn text-sm").style(f"color:{INK}")
            if line["text_prepared"] != line["text_original"]:
                ui.label(f"prepared: {line['text_prepared']}").classes("bn text-[11px]").style(f"color:{MUTED}")
            with ui.row().classes("w-full gap-2 flex-wrap items-end"):
                sel = ui.select(options, value=line["profile_id"] or None, label="Voice profile",
                                with_input=False).classes("w-56").props("outlined dense")
                ui.button("Assign", icon="person", dense=True,
                          on_click=lambda l=line["id"], s=sel: _assign(l, s.value)).props("flat dense size=sm")
                ui.button("Generate", icon="graphic_eq", dense=True,
                          on_click=lambda l=line["id"]: _generate(pid, l)).props("flat dense size=sm")
            for take in line["takes"]:
                with ui.row().classes("w-full gap-2 items-center border-t py-1").style("border-color:#2b3848"):
                    ui.label(f"take {take['take']} · {take['duration']:.2f}s").classes("text-xs w-40").style(f"color:{MUTED}")
                    ui.audio(f"/api/voice-studio/takes/{take['id']}/audio").classes("h-8 flex-1")
                    ui.badge(take["approval"], color="positive" if take["approval"] == "APPROVED" else "grey-8").props("outline")
                    ui.button("Approve", icon="check", dense=True,
                              on_click=lambda t=take["id"]: _approve(t)).props("flat dense size=sm")
                    ui.button("Reject", icon="close", dense=True,
                              on_click=lambda t=take["id"]: _reject(t)).props("flat dense size=sm")
                    ui.button("Download", icon="download", dense=True,
                              on_click=lambda t=take["id"]: ui.download(f"/api/voice-studio/takes/{t}/audio")).props("flat dense size=sm")


def _extract(pid) -> None:
    try:
        with get_session() as s:
            result = vs.extract_dialogue(s, pid)
        ui.notify(f"Imported {result['created']} lines ({result['skipped_existing']} already existed)", type="positive")
    except ServiceError as exc:
        _error(exc)
        return
    _reload("dialogue")


def _assign(line_id, profile_id) -> None:
    if not profile_id:
        ui.notify("Choose a profile first", type="warning")
        return
    try:
        with get_session() as s:
            vs.assign_profile(s, line_id, profile_id)
    except ServiceError as exc:
        _error(exc)
        return
    ui.notify("Voice assigned", type="positive")


def _generate(pid, line_id) -> None:
    try:
        with get_session() as s:
            result = vs.queue_generation(s, pid, [line_id])
        ui.notify("Generation queued", type="info")
    except ServiceError as exc:
        _error(exc)


def _batch(pid, all_missing=False) -> None:
    try:
        with get_session() as s:
            rows = vs.list_lines(s, pid, status="PENDING") + vs.list_lines(s, pid, status="FAILED")
            ids = [r["id"] for r in rows]
            result = vs.queue_generation(s, pid, ids)
        ui.notify(f"Queued {len(ids)} lines", type="info")
    except ServiceError as exc:
        _error(exc)


def _approve(take_id) -> None:
    try:
        with get_session() as s:
            vs.approve_take(s, take_id, confirm=True)
    except ServiceError as exc:
        _error(exc)
        return
    ui.notify("Take approved", type="positive")
    _reload("dialogue")


def _reject(take_id) -> None:
    try:
        with get_session() as s:
            vs.reject_take(s, take_id)
    except ServiceError as exc:
        _error(exc)
        return
    _reload("dialogue")


def _assemble(pid) -> None:
    try:
        with get_session() as s:
            result = vs.assemble_project(s, pid)
        ui.notify(f"Project audio assembled: {result['duration']:.1f}s", type="positive")
    except ServiceError as exc:
        _error(exc)


def _sync(pid) -> None:
    try:
        with get_session() as s:
            result = vs.sync_subtitles(s, pid)
        ui.notify(f"Subtitles rebuilt: {result['segments']} segments", type="positive")
    except ServiceError as exc:
        _error(exc)


# ----------------------------------------------------------------------
def _editing(getter) -> None:
    pid = _project_id(getter)
    section("Take editor", "each edit creates a new real take so A/B comparison is possible")
    with get_session() as s:
        takes = vs.list_takes(s, pid)
    if not takes:
        ui.label("Generate dialogue first.").classes("text-xs").style(f"color:{MUTED}")
        return
    for take in takes[:60]:
        with ui.expansion(f"take {take['take']} · {take['duration']:.2f}s · {take['line_id'][:8]}").classes("w-full studio-card"):
            ui.audio(f"/api/voice-studio/takes/{take['id']}/audio").classes("w-full")
            try:
                from ..audio import waveform_peaks
                from ..paths import PROJECTS_DIR, within
                peaks = waveform_peaks(within(PROJECTS_DIR / take["path"], PROJECTS_DIR))
                ui.label("▁▂▃▄▅▆▇█ waveform: " + "".join("▁▂▃▄▅▆▇█"[min(7, int(p * 12))] for p in peaks[:60])).classes(
                    "text-[10px] font-mono"
                ).style(f"color:{MUTED}")
            except Exception:  # noqa: BLE001 - preview only
                pass
            with ui.row().classes("w-full gap-2 flex-wrap items-end"):
                preset = ui.select(
                    {k: v["label"] for k, v in __import__("app.audio", fromlist=["PRESETS"]).PRESETS.items()},
                    value="normal_narrator", label="Preset",
                ).classes("w-48").props("outlined dense")
                speed = ui.number("Speed", value=1.0, min=0.5, max=2.0, step=0.05).classes("w-24").props("outlined dense")
                pitch = ui.number("Pitch", value=0, min=-12, max=12, step=0.5).classes("w-24").props("outlined dense")
                vol = ui.number("Volume", value=1.0, min=0.1, max=2.0, step=0.05).classes("w-24").props("outlined dense")
                fade = ui.number("Fade in (s)", value=0.0, min=0, max=2, step=0.05).classes("w-28").props("outlined dense")
                ui.button("Create processed take", icon="tune",
                          on_click=lambda t=take["id"], pr=preset, sp=speed, pi=pitch, vo=vol, fd=fade:
                          _reprocess(t, pr.value, {"speed": sp.value, "pitch_semitones": pi.value,
                                                   "volume": vo.value, "fade_in": fd.value})).props("flat dense")


def _reprocess(take_id, preset, overrides) -> None:
    try:
        with get_session() as s:
            vs.reprocess_take(s, take_id, preset=preset, overrides=overrides)
    except ServiceError as exc:
        _error(exc)
        return
    ui.notify("Processed take created", type="positive")
    _reload("editing")


# ----------------------------------------------------------------------
def _model_panel() -> None:
    from ..config import settings
    section("Model management", "no model is downloaded at application startup")
    model = vs.model_status()
    with ui.row().classes("w-full gap-3 flex-wrap"):
        ui.badge(f"model: {model['model']}", color="grey-8").props("outline")
        ui.badge(f"dependencies: {'ok' if model['available'] else 'missing'}",
                 color="positive" if model["available"] else "negative").props("outline")
        ui.badge(f"loaded: {model['loaded']}", color="positive" if model["loaded"] else "grey-8").props("outline")
    ui.label(f"Cache: {model['cache_dir']} · {round(model['cache_bytes']/1048576, 1)} MB").classes("text-xs").style(f"color:{MUTED}")
    ui.label(model["license"]).classes("text-xs").style(f"color:{MUTED}")
    with ui.row().classes("w-full gap-2"):
        ui.button("Load model", icon="download", on_click=_load_model).props("flat dense")
        ui.button("Unload model", icon="eject", on_click=lambda: (vs.unload_model(), ui.notify("Unloaded"))).props("flat dense")
    section("Voice configuration", "edit .env for these values, then restart the app")
    ui.code(
        f"BSVF_TTS_PROVIDER={settings.tts_provider}\n"
        f"BSVF_INDICF5_MODEL={settings.indicf5_model}\n"
        f"BSVF_INDICF5_DEVICE={settings.indicf5_device}\n"
        f"BSVF_INDICF5_CACHE_DIR={model['cache_dir']}\n"
        f"BSVF_VOICE_SAMPLE_RATE={settings.voice_sample_rate}\n"
        f"BSVF_VOICE_BATCH_SIZE={settings.voice_batch_size}",
        language="bash",
    ).classes("w-full text-xs")


def _load_model() -> None:
    def job_fn(progress):
        progress(10, "loading model")
        result = vs.load_model()
        progress(100, "loaded")
        return result
    get_job_manager().submit("voice-studio", "model_load", job_fn, kind="model")
    ui.notify("Model load queued", type="info")
