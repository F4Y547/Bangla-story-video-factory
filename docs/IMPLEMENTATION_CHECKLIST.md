# Implementation Checklist — Production Readiness Upgrade

Baseline: 36 tests passing. Final: **62 tests passing** (`python -m pytest -q`).
Architecture preserved: Python + NiceGUI + FastAPI + SQLModel + provider adapters +
FFmpeg. No restart-from-template, no fabricated stats or fake media.

## Wave 1 — Shared service layer + API ✅
- [x] `app/services/` package: single source of truth shared by UI and API
- [x] Story service: version-safe edit, regenerate/rewrite/expand/shorten/improve dialogue, approve/reject, restore
- [x] Script service: scene/shot CRUD, stable-ID reorder, regenerate, split/merge, approve
- [x] Character service: full-field CRUD, 7 reference types, approve/lock, consistency warnings
- [x] Environment service: CRUD, reference prompts, image import
- [x] Project service: CRUD, rename/duplicate/archive/delete/search/filter/sort, backup/restore
- [x] Asset service: music/SFX library, take selection/approve/reject, validation
- [x] Subtitle service: style config, timing adjust, segments, regenerate
- [x] System service: real health checks (Python, ffmpeg/ffprobe, DB, disk, font, providers, network)
- [x] Export service: chapters, English title, production report
- [x] API endpoints for all of the above; upload validation + project isolation (71 management routes)
- [x] UI/API approve logic consolidated (no more divergent `approved_at`)

## Wave 2 — Engine & pipeline fixes ✅
- [x] Wire offline story knobs (humor, intensity, complexity, ending, culture, audience, language, tone, visual style, semantic idea)
- [x] Honor `num_characters` as a cap; existing-story mode honoured
- [x] Fix last-shot character continuity in script engine
- [x] Replace always-true QC "voice assignment"; real speaker/continuity checks; subtitle overlap/bounds/empty checks
- [x] Persist resolved dialogue voice; configurable narrator voice
- [x] Fix subtitle minimum-duration floor, overlap clamp, wrapping, `clean_bengali_text`
- [x] Clip import: fps validation, decode check, take-collision protection, approved-clip protection
- [x] Path containment validation in `paths.resolve`/`ProjectPaths`
- [x] Job manager: per-project lock, real cancellation (including before start), elapsed time, request replay for retry
- [x] Renderer: cooperative cancellation + safe process kill + partial-output cleanup
- [x] Flow package: `reference_checklist/` with per-shot asset status + validation notes
- [x] Export: chapters + English title + production report + rebuilt ZIP

## Wave 3 — Optional official Veo adapter ✅
- [x] `app/providers/veo/` documented-API adapter, lazy optional dependency, credential checks,
      operation polling, metadata, quotas/rate-limits, cancellation, usage recording
- [x] UI clearly labels it unavailable unless explicitly configured; Flow remains default

## Wave 4 — UI ✅
- [x] Dark cinematic theme; real `@font-face` for bundled Noto Sans Bengali (browser verified)
- [x] Dashboard: quick actions, real pipeline visualization, real system health, in-production stat
- [x] Job cancel/retry buttons and elapsed time; destructive action confirmations
- [x] New tabs wired to services: Environments, Subtitles, Music & SFX
- [x] Story revision tools, script editor, character studio, voice settings, Veo status
- [x] Project library management UI (search/filter/sort/rename/duplicate/archive/backup/restore/delete)
- [x] No console errors in browser smoke test

## Wave 5 — Tests & documentation ✅
- [x] Unit tests for services and engine fixes (`tests/test_services.py`)
- [x] API tests for new endpoints (`tests/test_api_management.py`)
- [x] Real FFmpeg render + QC integration tests (existing `tests/test_render.py`)
- [x] Fake-adapter Veo tests (no real provider claims)
- [x] README + docs/ARCHITECTURE, USER_GUIDE, FLOW_WORKFLOW, PROVIDERS, API,
      TROUBLESHOOTING, TESTING, SECURITY, ROADMAP
- [x] Final full-suite run + browser verification

See `ROADMAP.md` for features deliberately not faked (Flow automation, YouTube upload,
rendered transitions, per-clip volume automation, frame-level identity scoring).
