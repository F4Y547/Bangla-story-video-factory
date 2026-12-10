# Architecture

## Layers

1. **UI** (`app/ui/`): NiceGUI pages. `components.py` owns the shell and dark theme;
   `pages.py` owns the workspace tabs; `studios.py` owns the extra production studios.
2. **REST API** (`app/api/`): `routes.py` (production stages) and `management_routes.py`
   (editing/management). Both are thin: they validate input and call services.
3. **Services** (`app/services/`): the single source of truth for story/script/character/
   environment/project/asset/subtitle/export/system/Veo operations. Business rules live
   here, not duplicated in handlers.
4. **Engines** (`app/engines/`): deterministic and provider-backed creative work — story
   composition, script expansion, prompts, voice timing, subtitles, QC.
5. **Adapters** (`app/providers/`): `llm/` (offline/Gemini), `tts/` (Edge), `veo/`
   (optional official API). Swapping a provider does not touch the pipeline.
6. **Editor/pipeline** (`app/editor/`, `app/pipeline/`): media probing, clip import,
   timeline planning, FFmpeg rendering, Flow packaging, persistent job manager.
7. **Persistence** (`app/models.py`, `app/db.py`): SQLModel entities; structured documents
   are stored as validated JSON, so the database — not prose — is the source of truth.

## Data flow

```
StoryRequest → StoryEngine → Story rows
  → ScriptEngine → Script/Scene/Shot rows
  → CharacterEngine / StoryboardEngine / PromptEngine
  → Flow package (manual) → ClipManager (imported VideoAsset rows)
  → VoiceEngine (AudioAsset + measured durations)
  → SubtitleEngine (SRT + ASS)
  → Timeline (persisted plan)
  → FFmpeg renderer (RenderJob + log + probed output)
  → QualityEngine (QualityReport)
  → Export service (YouTube package)
```

## Safety rules enforced in code

- Every stored media path is resolved through `paths.resolve()` and constrained inside
  `projects/` or `assets/` (`paths.within()`). A poisoned DB row cannot read or delete
  another project's files.
- Project deletion/backup/restore validates `project_id` against the projects root.
- Destructive service calls require `confirm=True`.
- Subprocesses always use argument arrays (`shell=False`).
- Rendering writes logs, verifies output with ffprobe, and deletes partial files on cancel.
- Job execution is serialised per project; a global thread pool caps concurrency.
- Secrets are read only from the environment/`.env`, never stored in `ProviderSettings`.

## Why services are separate

Earlier UI and API handlers independently implemented approve/save/import, which drifted
(e.g. `approved_at` differed). All handlers now call services, so one rule applies to
both front ends and tests can exercise the rule directly.
