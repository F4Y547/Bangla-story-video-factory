"""Google Flow production package exporter.

Flow is a browser product with no public automation API, so the app does not
pretend to drive it. Instead it exports everything a human operator needs to work
through Flow shot by shot, then imports the downloaded clips back in.

The package is deliberately boring and offline-friendly: an HTML checklist, one
prompt file per shot, a CSV manifest, and the reference images.
"""
from __future__ import annotations

import csv
import html
import json
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlmodel import Session, select

from ..engines.character_engine import character_reference_prompt, environment_reference_prompt
from ..engines.prompt_engine import prompts_for_project
from ..models import ApprovalState, Character, CharacterAsset, Environment, Project, Script, Shot
from ..paths import ProjectPaths, resolve
from ..schemas import ScriptDoc


def _shot_rows(session: Session, project: Project, script: Script) -> list[dict]:
    doc = ScriptDoc.model_validate(script.content_json)
    prompts = {p.shot_key: p for p in prompts_for_project(session, project.id, "flow")}
    rows: list[dict] = []
    for scene in doc.scenes:
        for shot in scene.shots:
            prompt = prompts.get(shot.shot_id)
            rows.append(
                {
                    "scene": scene.scene_id,
                    "shot": shot.shot_id,
                    "scene_title": scene.title,
                    "location": shot.environment,
                    "time_of_day": scene.time_of_day,
                    "duration": shot.duration_seconds,
                    "camera": shot.camera.describe(),
                    "action": shot.action,
                    "narration_bn": shot.narration_bn,
                    "dialogue": " / ".join(f"{d.speaker}: {d.text_bn}" for d in shot.dialogue),
                    "characters": ", ".join(shot.characters),
                    "positive": prompt.positive if prompt else "",
                    "negative": prompt.negative if prompt else "",
                    "start_frame": prompt.start_frame if prompt else "",
                    "end_frame": prompt.end_frame if prompt else "",
                    "filename": f"{shot.shot_id}_take1.mp4",
                }
            )
    return rows


def export_package(session: Session, project: Project, script: Script) -> Path:
    paths = ProjectPaths(project.id).ensure()
    root = paths.flow_package
    from ..paths import PathSafetyError, within
    try:
        within(root, paths.root)
    except PathSafetyError as exc:
        raise RuntimeError("refusing to export a Flow package outside the project directory") from exc
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True, exist_ok=True)
    (root / "prompts").mkdir(exist_ok=True)
    (root / "character_refs").mkdir(exist_ok=True)
    (root / "environment_refs").mkdir(exist_ok=True)
    (root / "storyboard").mkdir(exist_ok=True)
    checklist_dir = root / "reference_checklist"
    checklist_dir.mkdir(exist_ok=True)

    rows = _shot_rows(session, project, script)
    chars = session.exec(select(Character).where(Character.project_id == project.id)).all()
    envs = session.exec(select(Environment).where(Environment.project_id == project.id)).all()

    # ---- per-shot reference checklist ---------------------------------
    # Transparent: shows exactly which approved references exist. It never claims
    # the generated frames will be identical.
    char_by_key = {c.char_key: c for c in chars}
    key_by_id = {c.id: c.char_key for c in chars}
    assets = session.exec(
        select(CharacterAsset).where(CharacterAsset.project_id == project.id)
    ).all()
    approved_refs: dict[str, set[str]] = {}
    for a in assets:
        if a.approval == ApprovalState.APPROVED.value and resolve(a.file_path).exists():
            key = key_by_id.get(a.character_id)
            if key:
                approved_refs.setdefault(key, set()).add(a.asset_type)
    essential = ("front", "side", "full_body", "expression")
    env_by_key = {e.env_key: e for e in envs}
    shot_rows = session.exec(select(Shot).where(Shot.project_id == project.id)).all()
    shot_by_key = {s.shot_key: s for s in shot_rows}
    prompts_by_shot = {p.shot_key: p for p in prompts_for_project(session, project.id, "flow")}
    for row in rows:
        keys = [k.strip() for k in row["characters"].split(",") if k.strip()]
        lines = [f"SHOT: {row['shot']}", f"SCENE: {row['scene']} - {row['scene_title']}", ""]
        lines.append("CHARACTER REFERENCES (approved images in character_refs/)")
        missing = []
        for key in keys:
            have = sorted(approved_refs.get(key, set()))
            need = [t for t in essential if t not in have]
            lines.append(f"  {key}: {'present: ' + ', '.join(have) if have else 'none'}")
            if need:
                lines.append(f"    MISSING: {', '.join(need)}")
                missing.append(key)
        env = env_by_key.get(row["location"])
        env_refs = [p for p in (env.reference_paths or []) if resolve(p).exists()] if env else []
        lines.append("")
        lines.append(f"ENVIRONMENT: {row['location']}")
        lines.append(f"  approved reference images: {len(env_refs)}" if env_refs else "  MISSING: no imported reference image")
        notes = prompts_by_shot.get(row["shot"]).validation_notes if prompts_by_shot.get(row["shot"]) else []
        if notes:
            lines.append("")
            lines.append("PROMPT VALIDATION NOTES:")
            lines += [f"  - {n}" for n in notes]
        lines += [
            "", "WARNING:",
            "  References improve continuity but do not guarantee frame-identical characters.",
            "  Generate references in Flow, import them, then re-export this package.",
        ]
        (checklist_dir / f"{row['shot']}.txt").write_text("\n".join(lines), encoding="utf-8")

    # ---- per-shot prompt files ---------------------------------------
    for row in rows:
        body = [
            f"SHOT: {row['shot']}",
            f"SCENE: {row['scene']} - {row['scene_title']}",
            f"DURATION: {row['duration']:.1f}s",
            f"LOCATION: {row['location']}  TIME: {row['time_of_day']}",
            f"CHARACTERS: {row['characters']}",
            "",
            "=" * 68,
            "POSITIVE PROMPT",
            "=" * 68,
            row["positive"],
            "",
            "=" * 68,
            "NEGATIVE PROMPT (paste into the AVOID / negative field)",
            "=" * 68,
            row["negative"],
            "",
            "=" * 68,
            "START FRAME PROMPT (use if Flow supports a first-frame image)",
            "=" * 68,
            row["start_frame"],
            "",
            "=" * 68,
            "END FRAME PROMPT",
            "=" * 68,
            row["end_frame"],
            "",
            "=" * 68,
            "BANGLA AUDIO (already recorded by this app - do not re-generate)",
            "=" * 68,
            f"NARRATION: {row['narration_bn'] or '-'}",
            f"DIALOGUE: {row['dialogue'] or '-'}",
            "",
            "=" * 68,
            "SAVE THE DOWNLOAD AS",
            "=" * 68,
            row["filename"],
        ]
        (root / "prompts" / f"{row['shot']}.txt").write_text("\n".join(body), encoding="utf-8")

    # ---- combined markdown -------------------------------------------
    md = [f"# {project.title or 'Bangla Story'} - Flow production script", ""]
    md.append(f"Total shots: {len(rows)} | Total duration: {sum(r['duration'] for r in rows):.0f}s")
    md.append("")
    for row in rows:
        md.append(f"## {row['shot']} - {row['scene_title']}")
        md.append(f"*{row['duration']:.1f}s | {row['camera']} | {row['location']} | {row['time_of_day']}*")
        md.append("")
        md.append(f"**Action:** {row['action']}")
        md.append("")
        md.append("```text")
        md.append(row["positive"])
        md.append("")
        md.append("AVOID: " + row["negative"])
        md.append("```")
        md.append("")
        md.append(f"**Save as:** `{row['filename']}`")
        md.append("")
    (root / "ALL_PROMPTS.md").write_text("\n".join(md), encoding="utf-8")

    # ---- storyboard panel prompts ------------------------------------
    from ..engines.storyboard_engine import panels_for_project

    panels = panels_for_project(session, project.id)
    for panel in panels:
        (root / "storyboard" / f"PANEL_{panel.panel_order:02d}_{panel.shot_key}.txt").write_text(
            "\n".join(
                [
                    f"PANEL {panel.panel_order:02d} - {panel.shot_key}",
                    f"DURATION: {panel.duration_seconds:.1f}s",
                    f"CAMERA: {panel.camera_angle} / {panel.camera_movement}",
                    f"CHARACTERS: {', '.join(panel.characters_present) or '-'}",
                    f"LIGHTING: {panel.lighting}",
                    "",
                    "COMPOSITION:",
                    panel.composition,
                    "",
                    "ACTION:",
                    panel.action,
                    "",
                    "IMAGE PROMPT (generate a still with this, then use it as the shot reference):",
                    panel.image_prompt,
                ]
            ),
            encoding="utf-8",
        )

    # ---- csv manifest -------------------------------------------------
    csv_path = root / "01_shot_list.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=[
                "scene", "shot", "scene_title", "location", "time_of_day", "duration",
                "camera", "characters", "filename", "action", "narration_bn", "dialogue",
            ],
            extrasaction="ignore",
        )
        writer.writeheader()
        writer.writerows(rows)

    # ---- character references ----------------------------------------
    for char in chars:
        cdir = root / "character_refs" / char.char_key
        cdir.mkdir(parents=True, exist_ok=True)
        assets = session.exec(
            select(CharacterAsset).where(CharacterAsset.character_id == char.id)
        ).all()
        for asset in assets:
            src = resolve(asset.file_path)
            if src.exists():
                shutil.copy2(src, cdir / f"{asset.asset_type}{src.suffix}")
        for atype in ("front", "side", "full_body", "expression"):
            (cdir / f"PROMPT_{atype}.txt").write_text(
                character_reference_prompt(char, atype), encoding="utf-8"
            )
        (cdir / "profile.json").write_text(
            json.dumps(
                {
                    "char_key": char.char_key,
                    "name": char.name,
                    "name_bn": char.name_bn,
                    "age": char.age_appearance,
                    "face": char.face,
                    "hair": char.hair,
                    "outfit": char.outfit,
                    "accessories": char.accessories,
                    "negative": char.negative,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    for env in envs:
        edir = root / "environment_refs" / env.env_key
        edir.mkdir(parents=True, exist_ok=True)
        (edir / "PROMPT.txt").write_text(
            environment_reference_prompt(env),
            encoding="utf-8",
        )
        (edir / "profile.json").write_text(
            json.dumps(
                {"env_key": env.env_key, "name": env.name, "props": env.props, "palette": env.palette},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    # ---- html checklist ----------------------------------------------
    (root / "00_START_HERE.html").write_text(
        _html_checklist(project, rows, chars), encoding="utf-8"
    )

    (root / "README.txt").write_text(_readme(project, len(rows)), encoding="utf-8")

    manifest = {
        "project_id": project.id,
        "title": project.title,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "shots": len(rows),
        "total_duration_seconds": round(sum(r["duration"] for r in rows), 2),
        "characters": [c.char_key for c in chars],
        "environments": [e.env_key for e in envs],
        "naming_convention": "SCENE_001_SHOT_001_take1.mp4",
    }
    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    zip_path = paths.exports / f"flow_package_{project.id}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for file in root.rglob("*"):
            if file.is_file():
                zf.write(file, file.relative_to(root))
    return root


def _readme(project: Project, shot_count: int) -> str:
    return f"""BANGLA STORY VIDEO FACTORY - GOOGLE FLOW PRODUCTION PACKAGE
================================================================
Project : {project.title}
Shots   : {shot_count}

WHAT THIS IS
------------
Google Flow is a browser filmmaking product and has no public automation API.
This package gives you everything you need to produce the {shot_count} shots by
hand in Flow, in the right order, with consistent characters.

HOW TO WORK THROUGH IT
----------------------
1. Open 00_START_HERE.html in a browser. Print it if you like.
2. Upload the character reference images from character_refs/ to Flow as assets.
   If a folder has no image yet, run its PROMPT_front.txt in Flow first, then
   save the result as front.png in that folder.
3. For each shot, open prompts/<SHOT_ID>.txt and paste the POSITIVE PROMPT.
   Paste the NEGATIVE PROMPT into the negative/avoid field.
4. Set the duration shown at the top of the file.
5. Generate, download, and RENAME the file exactly as the "SAVE THE DOWNLOAD AS"
   line says, for example: SCENE_001_SHOT_001_take1.mp4
6. Import the renamed files into the app (Flow Studio -> Import clips).
   The importer matches them to shots automatically by filename.

WHY THE NAMING MATTERS
----------------------
The importer reads SCENE_###_SHOT_### from the filename. Without it, the clip
cannot be matched and you will have to assign it by hand.

WHAT THE APP DOES NOT DO
------------------------
It does not log into your Google account, does not scrape Flow, and does not use
undocumented endpoints. Your Google account, credits and quota stay entirely
under your control.
"""


def _html_checklist(project: Project, rows: list[dict], chars: list[Character]) -> str:
    total = sum(r["duration"] for r in rows)
    char_rows = "".join(
        f"<tr><td><code>{html.escape(c.char_key)}</code></td><td>{html.escape(c.name)}</td>"
        f"<td>{html.escape(c.name_bn)}</td><td>{html.escape(c.outfit)}</td></tr>"
        for c in chars
    )
    shot_blocks = []
    for row in rows:
        shot_blocks.append(
            f"""
      <section class="shot">
        <header>
          <label><input type="checkbox"> <strong>{html.escape(row['shot'])}</strong></label>
          <span class="meta">{row['duration']:.1f}s &middot; {html.escape(row['camera'])}</span>
        </header>
        <p class="scene">{html.escape(row['scene_title'])} &middot; {html.escape(row['location'])} &middot; {html.escape(row['time_of_day'])}</p>
        <pre class="prompt">{html.escape(row['positive'])}</pre>
        <p class="neg"><strong>AVOID:</strong> {html.escape(row['negative'])}</p>
        <p class="save">Save as <code>{html.escape(row['filename'])}</code></p>
      </section>"""
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{html.escape(project.title or 'Flow production')} - shot checklist</title>
<style>
  :root {{ --ink:#1b1a17; --muted:#6b6558; --line:#dcd6c8; --bg:#faf7f0; --accent:#8a5a2b; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; padding:32px; background:var(--bg); color:var(--ink);
         font:15px/1.55 "Segoe UI", system-ui, sans-serif; }}
  h1 {{ font-size:26px; margin:0 0 4px; }}
  .sub {{ color:var(--muted); margin-bottom:24px; }}
  table {{ border-collapse:collapse; width:100%; margin-bottom:28px; font-size:13px; }}
  th,td {{ text-align:left; padding:7px 9px; border-bottom:1px solid var(--line); vertical-align:top; }}
  th {{ background:#f1ece0; font-weight:600; }}
  .shot {{ background:#fff; border:1px solid var(--line); border-radius:8px;
           padding:14px 16px; margin-bottom:14px; break-inside:avoid; }}
  .shot header {{ display:flex; justify-content:space-between; align-items:baseline; gap:12px; }}
  .meta {{ color:var(--muted); font-size:12px; }}
  .scene {{ color:var(--muted); font-size:13px; margin:4px 0 10px; }}
  pre.prompt {{ white-space:pre-wrap; background:#f7f4ec; border-left:3px solid var(--accent);
                padding:10px 12px; font-size:12px; margin:0 0 8px; border-radius:0 4px 4px 0; }}
  .neg {{ font-size:12px; color:#7a3b2e; margin:0 0 6px; }}
  .save {{ font-size:12px; color:var(--muted); margin:0; }}
  code {{ background:#efe9dc; padding:1px 5px; border-radius:3px; font-size:12px; }}
  @media print {{ body {{ background:#fff; padding:0; }} .shot {{ break-inside:avoid; }} }}
</style>
</head>
<body>
  <h1>{html.escape(project.title or 'Bangla story')}</h1>
  <p class="sub">{len(rows)} shots &middot; {total/60:.1f} minutes &middot; produce these in Google Flow, then import the downloads.</p>

  <h2>Characters</h2>
  <table>
    <tr><th>ID</th><th>Name</th><th>Bangla</th><th>Outfit</th></tr>
    {char_rows}
  </table>

  <h2>Shots</h2>
  {''.join(shot_blocks)}
</body>
</html>
"""
