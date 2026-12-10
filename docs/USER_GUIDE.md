# User Guide

## First project

1. Open <http://127.0.0.1:8080> → **New Story**.
2. Enter a Bangla or English idea. Every field has a real effect on the offline composer:
   genre, duration, cast size, humor, emotional intensity, complexity, ending, cultural
   setting, audience, language, visual style and moral.
3. **Generate story**. On the Story tab, edit freely, then **Approve story**.
   Editing an approved story automatically creates a new draft version; the approved
   text is still available in Version history.
4. Use **Rewrite first paragraph / Expand / Shorten / Improve dialogue / Regenerate**
   as needed. With Gemini configured these use the provider; offline they apply
   deterministic Bengali text transformations.

## Script

On the Script tab, each scene lists its shots. The **Scene & shot editor** below the
read-only view lets you save a shot action, add/duplicate/delete scenes and shots,
regenerate one scene or shot, split a shot with two narration sentences, merge adjacent
shots and reorder scenes via comma-separated stable IDs. Deletes require an explicit
confirmation. IDs never change when reordering.

## Characters and environments

- Characters: edit name, outfit and other fields, assign an Edge voice id (or
  `male`/`female`/`child`), lock identity, upload any of 7 reference types, copy all
  reference prompts. The consistency panel lists shots whose characters lack approved
  references. References improve continuity but do **not** guarantee identical faces.
- Environments: add/edit locations, copy a reference prompt, and attach reference images.
  Reuse the same environment key across related shots.

## Flow clips

Generate clips manually in Google Flow using the exported package. Name downloads
`SCENE_001_SHOT_001_take1.mp4`; the importer detects the shot and take from the filename,
probes the file, checks fps/resolution and decodes a short sample. Multiple takes per
shot are supported. Use **Use this take** to select and approve one; rejected takes
cannot be selected and approved takes are never silently overwritten.

## Voice and subtitles

- Voice tab: set the narrator voice/rate, generate all audio, preview per-line files.
  Character voices stay consistent because assignments are stored on the character.
- Subtitles tab: set font size, outline, position, speaker labels and max line length;
  shift all timings; edit a segment's text; download SRT/ASS. Subtitles are rebuilt from
  measured voice timing before every render, so they stay synchronised.

## Music & SFX

Upload local audio, search/filter, assign to the project, and record a verified licence.
Anything without a verified licence is explicitly flagged as unknown — the app never
calls it royalty-free.

## Render and export

Assemble the timeline, choose a profile and quality preset, then render. The job dialog
shows real FFmpeg progress, elapsed time and a working **Cancel** button. A render is
successful only after FFmpeg exits 0 and ffprobe validates the output.

On Export, generate the package: final MP4, `youtube_metadata.json` (Bangla title,
optional English title, chapters derived from measured scene timings), description, tags,
subtitles, thumbnail, QC summary, production report and a ZIP. Upload is manual.

## Project library

Search, filter by status, sort, rename, duplicate, archive, back up and restore projects.
Backups are ZIPs in `storage/backups/` containing every DB row for the project and all of
its files; restore creates a new project with new IDs. Deletion requires confirmation.
