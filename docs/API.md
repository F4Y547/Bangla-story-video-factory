# REST API

The API is mounted by `app/main.py` on the same server as the UI. Interactive docs are
at `/docs`. All endpoints are under `/api`. Management endpoints use a consistent error
shape: `{"detail": "..."}` with 400/404/409 for validation/not-found/conflict.

## Production routes (`routes.py`)

| Method | Path | Purpose |
|---|---|---|
| POST | `/projects` | Create project and its directory layout |
| GET | `/projects` | List projects |
| GET | `/projects/{id}` | Project detail, stages, story/script summary |
| POST | `/stories/generate` | Generate a story (inline) |
| POST | `/stories/{id}/approve` | Approve a story (optional `project_id` scope check) |
| POST | `/scripts/generate` | Generate a script |
| POST | `/scripts/{id}/approve` | Approve a script |
| POST | `/characters/generate`, `/storyboards/generate`, `/prompts/generate` | Generate stages |
| GET | `/shots/{id}/prompt` | Read one shot's prompt |
| POST | `/generation/submit?stage=` | Queue a Flow-package/prompt job |
| GET | `/generation/jobs`, `/generation/jobs/{id}` | Job list/status, elapsed time |
| POST | `/generation/jobs/{id}/cancel`, `/retry` | Cancel / retry with replayed request |
| POST | `/assets/import` | Upload and validate a Flow clip |
| GET | `/assets` | List video assets |
| POST | `/voice/generate`, `/subtitles/generate`, `/timeline/assemble` | Stage operations |
| POST | `/render`, GET `/render/{id}`, `/render-history/{project_id}` | Render + history |
| POST | `/quality/check`, GET `/projects/{id}/quality-report` | QC |
| GET | `/exports/{id}` | Export bundle |

## Management routes (`management_routes.py`)

| Group | Endpoints |
|---|---|
| Projects | `PATCH/DELETE /projects/{id}`, `POST /projects/{id}/duplicate`, `/archive`, `/unarchive`, `/backup`, `POST /backups/restore`, `GET /backups` |
| Story | `PATCH /stories/{id}`, `GET /stories/{id}/versions`, `POST /stories/{id}/restore`, `/reject`, `/regenerate`, `/rewrite`, `/expand`, `/shorten`, `/improve-dialogue` |
| Script | `PATCH /scripts/{id}/scenes/{scene_id}`, `/shots/{shot_id}`, `POST/DELETE` scene/shot CRUD, `/scenes/reorder`, `/shots/reorder`, `/shots/{id}/split`, `/merge`, `/scenes/{id}/regenerate`, `/shots/{id}/regenerate`, `/reject` |
| Characters | `GET/POST /projects/{id}/characters`, `PATCH/DELETE /characters/{id}`, `POST /characters/{id}/voice`, `GET /characters/{id}/reference-prompts`, `POST/DELETE` references, `GET /projects/{id}/character-consistency` |
| Environments | `GET/POST /projects/{id}/environments`, `PATCH/DELETE /environments/{id}`, `GET /environments/{id}/reference-prompt`, `POST/DELETE` references |
| Audio | `GET/POST /audio-library`, `PATCH/DELETE /audio-library/{kind}/{name}`, `POST /audio-library/license`, `GET/POST/DELETE /projects/{id}/audio-assignments`, `GET /projects/{id}/takes`, take select/approve/reject/delete |
| Subtitles | `GET /projects/{id}/subtitles`, `PATCH .../style`, `POST .../adjust`, `PATCH .../segments/{index}`, `POST .../regenerate`, `GET .../export` |
| Export/system | `POST /projects/{id}/export-package`, `GET /projects/{id}/production-report`, `GET /system/health`, `POST /projects/{id}/voice-settings` |
| Veo (optional) | `GET /video-provider/status`, `POST /projects/{id}/veo/start`, `POST /veo/jobs/{id}/poll` |

## Conventions

- Scene and shot identifiers accept either the database row id or the stable
  `SCENE_XXX` / `SCENE_XXX_SHOT_XXX` key.
- Destructive operations require `confirm=true` (or `confirm: true` in a service call).
- Uploads validate extension and size before writing; rejected uploads are removed.
- Endpoints that queue work validate the project exists and return a job id immediately.
