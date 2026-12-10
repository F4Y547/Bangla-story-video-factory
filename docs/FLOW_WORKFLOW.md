# Google Flow workflow (manual by design)

Google Flow is a browser product with no public automation API. This application does
not use undocumented endpoints, private APIs, account scraping or browser automation.
It prepares a complete production package and imports the files you download.

## Export package

`projects/<id>/flow_package/` contains:

```
00_START_HERE.html      printable checklist with all prompts inline
ALL_PROMPTS.md          all positive/negative prompts with save-as names
01_shot_list.csv        machine-readable shot list
manifest.json           package metadata
prompts/                SCENE_001_SHOT_001.txt … (positive, negative, first/last frame,
                        Bangla narration/dialogue, save-as filename)
character_refs/         one folder per character: prompts, profile, imported images
environment_refs/       prompts and imported images for each location
storyboard/             one still-image prompt per shot
reference_checklist/    per-shot list of approved/missing references + validation notes
```

Open the folder from Flow Studio, or download the ZIP.

## Recommended operator steps

1. Create character reference sheets from `character_refs/<KEY>/PROMPT_*.txt` (front,
   side, full-body, expression, pose, outfit, back). Upload the finished images back in
   the Characters tab so the app can track which references exist.
2. Do the same for environments in `environment_refs/`.
3. For each shot, paste the positive prompt into Flow, paste the negative text into the
   AVOID field, and attach the relevant reference images. Use the first/last-frame
   prompts if your Flow mode supports frame conditioning.
4. Download each clip and rename it `SCENE_001_SHOT_001_take1.mp4`. Additional takes:
   `_take2.mp4`, `_take3.mp4`, …
5. In Flow Studio, **Import** the clips. Every file is probed; unsupported containers,
   audio-only files, very short clips, low resolution, unexpected fps and files that
   fail a decode check are rejected with a specific message.
6. Select and approve the preferred take per shot. Rejected takes cannot be selected.

## Consistency warning

The `reference_checklist/` shows exactly which approved references exist and which are
missing. It is intentionally honest: reference images improve continuity but no current
model guarantees frame-identical characters. QC reports the same warning rather than
claiming a consistency score.

## Naming convention

- Shot id: `SCENE_\d{3}_SHOT_\d{3}` anywhere in the filename (case-insensitive).
- Take: `take1`, `_t2`, `v3`, or `take-4`; otherwise the next free take number is used.
- Containers: `.mp4`, `.mov`, `.m4v`, `.webm`, `.mkv` (max 500 MB each).
