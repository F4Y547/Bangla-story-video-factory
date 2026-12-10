# Bangla Story Video Factory

A Python production pipeline that turns a Bangla story idea into a finished, subtitled,
music-mixed MP4 — with Google Flow as the video-generation stage.

It is a real pipeline, not a prompt generator. Story, script, shot breakdown, prompts,
Bengali voice, subtitles, timeline, render and quality control all run actual code and
write actual files. What it will **not** do is pretend.

---

## What is real, and what needs you

| Stage | Status |
|---|---|
| Bangla story + script + shot breakdown | Real. Deterministic local composer by default; Gemini if you add a key. |
| Character / environment reference prompts | Real, written to disk as ready-to-paste prompt files. |
| Shot-by-shot Flow prompts + printable checklist | Real. |
| Video clips | **You** generate them in Google Flow (no public API exists) and import them. |
| Bengali narration + dialogue | Real. Edge neural TTS (`bn-BD-PradeepNeural` / `bn-BD-NabanitaNeural`). |
| Subtitles (SRT + burned ASS) | Real, timed from measured audio. |
| Timeline, trimming, padding, mixing, titles, credits | Real, FFmpeg. |
| Final MP4 + QC report + YouTube package | Real. |

The app never invents a clip, a job status, or a finished video. If shots are missing,
the timeline builder refuses and tells you which ones.

---

## Requirements

- Python 3.12+
- FFmpeg + FFprobe on `PATH` (tested with FFmpeg 9.0)
- Internet for the TTS stage (Edge neural voices). Everything else works offline.

## Install

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate     Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # optional
```

## Run

```bash
python run.py
```

Open <http://127.0.0.1:8080>.

REST API lives under the same server: <http://127.0.0.1:8080/api/projects>.

---

## The workflow

1. **New Story** — type an idea, pick genre/duration, generate.
2. **Story** tab — read and edit the Bangla story, then **Approve**.
3. **Script** tab — scenes and shots with cameras and durations. Approve when happy.
4. **Characters** tab — reference prompts per character (front, side, full body, expression).
5. **Prompts** tab — one production prompt per shot, positive + negative + first/last frame.
6. **Flow Studio**
   - **Export package** → `projects/<id>/flow_package/`
     - `00_START_HERE.html` — printable checklist with every prompt inline
     - `prompts/SCENE_001_SHOT_001.txt` — one file per shot
     - `01_shot_list.csv`, `ALL_PROMPTS.md`, `manifest.json`
     - `character_refs/`, `environment_refs/`
   - In Google Flow: upload references, paste prompts, generate, download.
   - Rename each download to `SCENE_001_SHOT_001_take1.mp4`.
   - **Import** them in Flow Studio. Files are probed first; broken or audio-only files are rejected.
7. **Voice** — generate Bengali narration and dialogue.
8. **Timeline** — build the timeline, pick a music bed, render.
9. **Quality** — run the automated report.
10. **Export** — play/download the MP4, get `youtube_metadata.json`, `subtitles_bn.srt`, `thumbnail.jpg`.

**Run complete production** on the Overview tab does 1–8 in one job and stops cleanly,
telling you what to do next, if clips are missing.

---

## Providers

Everything provider-specific sits behind an adapter, so swapping one does not touch the
pipeline.

| Concern | Adapter | Configure |
|---|---|---|
| Story / script text | `offline` (default), `gemini` | `BSVF_LLM_PROVIDER`, `GEMINI_API_KEY` |
| Voice | `edge` (bn-BD neural) | `BSVF_TTS_PROVIDER`, `BSVF_TTS_VOICE_*` |
| Video | Flow assisted (human) | none |
| Render | FFmpeg | `BSVF_FFMPEG`, `BSVF_FFPROBE` |

The Gemini adapter uses only the documented `models/{model}:generateContent` endpoint.
If a call fails, the engine logs it and falls back to the local composer — a failed
provider never breaks the app.

---

## Timing correctness

The one thing that silently ruins AI video pipelines is drift. Here:

- Every voiced line is measured with FFprobe, not estimated.
- A shot's duration is `max(planned, spoken content + padding)`.
- The **same** numbers place the audio, build the subtitles and trim the clips.
- Short clips are last-frame padded; long clips are trimmed.
- QC compares final duration against the timeline and fails if they diverge.

Subtitles are treated as a projection of the voice track, never as an independent
artifact. Before a render, the stored subtitle snapshot is compared against the
live audio layout and rebuilt if the voice moved — a stale snapshot would desync
text from speech for the whole video. Coverage is then verified in time (does
every spoken line have a subtitle under it), not by counting segments, because
consecutive lines are deliberately merged onto one screen.

Wrapped Bengali lines are positioned individually rather than joined with `\N`.
Bengali matras sit above and below the glyph base, and libass spaces `\N` lines
from font metrics that are tight enough for this script to make two lines overlap
into an unreadable smear.

---

## Architecture

```
app/
  config.py            settings, export profiles, style constants
  models.py            SQLModel entities (all 18 from the spec + checkpoints)
  schemas.py           Pydantic production documents (Scene/Shot/Script/Story)
  db.py                engine, sessions, provider seed
  paths.py             per-project filesystem layout
  engines/
    offline_brain.py   deterministic Bangla story composer (beat-sheet based)
    story_engine.py    story + characters + environments
    script_engine.py   scenes -> shots, narration/dialogue distribution
    character_engine.py reference prompts, asset attachment
    prompt_engine.py   Flow/Veo prompts, validation
    voice_engine.py    TTS batch, measured timing, voice track
    subtitle_engine.py SRT + ASS, Bengali wrapping
    quality_engine.py  media/story/audio QC
  providers/
    llm/               base, gemini
    tts/               base, edge
  editor/
    media.py           ffprobe/ffmpeg wrappers, wav assembly
    clip_manager.py    import, validate, shot matching, take selection
    timeline.py        plan building and persistence
    ffmpeg_renderer.py render with progress
    export_manager.py  metadata, thumbnail, archives
  pipeline/
    job_manager.py     persistent background jobs
    production.py      stage orchestration + checkpoints
    flow_package.py    Flow export package
  api/routes.py        REST endpoints
  ui/                  NiceGUI studio
projects/<id>/         all project assets (story, clips, audio, subs, exports)
storage/               SQLite database + logs
```

Database: SQLite via SQLModel. Production path is PostgreSQL + Celery/Redis; the job
manager is behind an interface so the swap is local.

---

## Tests

```bash
pytest -q
```

Covers the composer, script expansion, prompt structure, subtitle timing and wrapping,
clip import validation, timeline refusal on missing clips, a real FFmpeg render, and the
QC engine. The render tests produce genuine MP4s and probe them.

Also covered, because each of these was a real failure seen during development: ffprobe
surviving a transient Windows share lock on a freshly written MP4, a render being kept
rather than discarded when inspection fails, subtitles rebuilding when the voice track
moves, and wrapped Bengali lines landing on separate y coordinates.

---

## Honest limitations

- **Character identity is not guaranteed.** Reference images improve continuity; no
  current model guarantees frame-identical characters. QC says so rather than scoring it.
- **Flow is manual by design.** No browser automation, no private endpoints, no account
  scraping. Your Google account, credits and quota stay under your control.
- **Veo API mode is not implemented.** The prompt builder supports the `veo` target, but
  no request is sent — that needs official Vertex/Gemini API access. Wiring it in is one
  adapter file.
- **Music and SFX libraries are empty by default.** `assets/music/generated_ambient_bed.wav`
  is synthesised by FFmpeg for testing and is free to use. Add your own licensed tracks to
  `assets/music` and `assets/sfx`; SFX are matched by filename stem to the script's
  sound-effect names (`birds.wav`, `crowd_cheer.wav`, …).
- **YouTube upload is not automated.** You get a complete package instead.
- **No authentication.** Bind to 127.0.0.1. Add auth before exposing it.

---

## Licence notes

Generated stories are original to this engine. Bundled font: Noto Sans Bengali (SIL OFL).
Do not feed copyrighted scripts, character designs or lyrics into the story stage.
