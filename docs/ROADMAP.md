# Roadmap / known limitations

## Implemented in this upgrade

- Shared service layer used by both UI and REST endpoints (no duplicated business rules).
- Version-safe story editing with rewrite/expand/shorten/improve-dialogue/regenerate.
- Full scene/shot editing with stable IDs, split/merge, regenerate and reorder.
- Character and environment studios with 7 reference types, locking, voice assignment,
  imports and a transparent consistency checklist.
- Subtitle styling, timing adjustment, segment editing and SRT/ASS export.
- Music/SFX library upload, search, licence tracking and project assignment.
- Project library management: rename, duplicate, archive, backup, restore, delete.
- Real system health, dashboard quick actions, pipeline visualisation, job cancel/retry.
- Flow package `reference_checklist/`; export chapters, English title, production report.
- Official Veo adapter (optional, opt-in, documented SDK only).
- Dark cinematic theme with the bundled Bengali font actually loaded.
- 61 automated tests.

## Deliberately not implemented (do not fake)

- **Google Flow automation.** No public API; manual workflow only.
- **YouTube upload.** No automatic publishing; export package is complete instead.
- **Authentication / multi-user tenancy.** Local single-user tool bound to 127.0.0.1.
- **Redis/Celery.** The in-process persistent job manager covers local production.

## Not yet reliable enough to expose as a control

- Rendered cross-dissolve/fade/wipe transitions: transitions are persisted and shown,
  but the renderer still uses plain concat. Exposed as data, not as a fake effect toggle.
- Per-clip volume automation and fade handles in the timeline: the data model stores
  volume/fade for music/SFX, not per video clip.
- Drag-and-drop storyboard reordering: the script editor reorders by stable IDs instead.
- Black/freeze detection is ffmpeg-filter based; it is reported as detected segments,
  not as a creative judgement.
- Frame-level character identity scoring: intentionally absent; advisory warning only.

## Future work

1. Render transitions with xfade while preserving measured timing.
2. Optional Celery/Redis backend behind the existing `JobManager` interface.
3. Auth and per-user project isolation before any non-local deployment.
4. Pluggable TTS adapters beyond Edge.
5. Live Veo integration test against a sandbox/credentialed account (user-supplied).
