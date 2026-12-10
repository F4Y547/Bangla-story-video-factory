# Troubleshooting

## Port 8080 already in use

Another instance is running, or another app owns the port. Either stop it, or:

```bash
$env:BSVF_PORT="8099"; python run.py   # PowerShell
BSVF_PORT=8099 python run.py           # Linux/macOS
```

## FFmpeg / FFprobe not found

Check the Dashboard → System health, or `ffmpeg -version` / `ffprobe -version` in a
terminal. Install FFmpeg (on Windows, `winget install Gyan.FFmpeg`) or set
`BSVF_FFMPEG` / `BSVF_FFPROBE` to the full executable paths in `.env`, then restart.

## TTS fails

Edge voices need network access. Check `BSVF_TTS_PROVIDER`. Set it to `none` to work
offline; existing audio files are preserved and can be imported from the Voice tab.

## A clip is rejected on import

The error names the reason: unsupported container, too small/large, no video stream,
too short, resolution below 320×240, unexpected fps, or failed decode check. Re-export
from Flow. Filenames must contain `SCENE_001_SHOT_001` or be assigned manually.

## Subtitles look wrong

- Overlapping matras: increase Outline or reduce font size in the Subtitles tab; wrapped
  lines are positioned manually, but extremely large fonts can still clip at small heights.
- Out of sync: regenerate subtitles after regenerating voice. Timing is derived from
  measured audio, never entered independently.
- Missing lines: ensure every voice line has measurable duration. QC reports coverage.

## Render fails or hangs

Open the project's render history and the FFmpeg log in `projects/<id>/exports/work/`.
Partial files are deleted on cancellation. Lower the resolution or use a draft preset if
the machine is slow. Misconfigured 4K exports with 720p sources are upscaled, not improved.

## QC says not production-ready

Read the failed checks in the Quality tab. Critical failures block readiness: missing
clips, broken media, missing narration/subtitles, wrong resolution, or timeline drift.
Warnings (including character-consistency advisory notes) require human review.

## A project disappeared

Check the Story Library status filter — archived projects are hidden by default when a
status filter is active. Restore from `storage/backups/*.zip` using **Restore a backup**.

## Secrets safety

If a key was accidentally committed, rotate it immediately and remove it from history.
The app never writes API keys to the database or displays them after saving.
