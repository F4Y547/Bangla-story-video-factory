# Security and data safety

## Defaults

- The server binds to `127.0.0.1`. Keep it there. There is **no authentication**; do not
  expose it to a network, and do not use a public reverse proxy without adding auth.
- Secrets live only in `.env` / environment variables. `ProviderSettings` stores
  non-secret settings and environment-variable *names*, never values.
- `.env`, credentials and private media are git-ignored.

## Path safety

`app/paths.py::resolve()` accepts only paths inside `projects/` or `assets/`. Absolute
paths outside those roots are rejected with `PathSafetyError`; relative traversal such as
`../../secrets.txt` is rejected. `ProjectPaths` validates project ids, and all destructive
project operations call `_safe_root()` before deleting or archiving files.

## Input validation

- Uploads: extension allow-list, size limits (500 MB clips, 60 MB library audio),
  sanitised filenames (`Path(name).name`), and ffprobe/decode validation for clips.
- Story/script inputs are validated by Pydantic models and service-level checks.
- Scene/shot/project ids are checked for project ownership before modification.
- Unknown stages and profiles are rejected before jobs are queued.

## Subprocesses

All FFmpeg/FFprobe calls use argument arrays with `shell=False`. No user string is
interpolated into a shell command.

## Destructive operations

Delete actions require explicit confirmation (`confirm=true`). Approved story versions
are never overwritten; edits create new versions. Approved/rejected clip takes cannot be
silently replaced. Render cancellation removes partial output.

## Database

WAL mode with foreign keys enabled. Sessions are short-lived and roll back on error.
Job execution is serialised per project to avoid concurrent writes to the same files.
Backups contain only the requested project's rows and files.

## Known gaps

- No authentication, CSRF protection or multi-user isolation. Local single-user use only.
- Static `/media` and `/assets` routes serve files read-only but are unauthenticated;
  another local process on the same machine could read them.
- The optional Veo adapter handles credentials via the environment; never paste a key
  into a prompt or a story field.
