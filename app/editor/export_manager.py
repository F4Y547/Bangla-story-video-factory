"""Export packaging: YouTube metadata, thumbnail, and a portable project archive."""
from __future__ import annotations

import json
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlmodel import Session, select

from ..config import EXPORT_PROFILES
from ..editor.media import MediaError, make_thumbnail, probe
from ..engines import script_engine, story_engine
from ..models import AudioAsset, Project, QualityReport, RenderJob, Subtitle, VideoAsset
from ..paths import ProjectPaths, resolve


def build_metadata(session: Session, project: Project) -> dict:
    story = story_engine.latest_story(session, project.id)
    script = script_engine.latest_script(session, project.id)
    title_bn = project.title or (story.title if story else "")
    description = story.youtube_description if story else ""
    if not description and story:
        description = f"{story.title}\n\n{story.synopsis}"
    tags = ["বাংলা গল্প", "Bangla Story", "Bangla Cartoon", "গোপাল ভার", "Bangla Golpo"]
    if story and story.genre:
        tags.append(story.genre.replace("_", " "))
    return {
        "title_bn": title_bn,
        "title_en": str((project.settings_json or {}).get("title_en", "")),
        "description": description,
        "tags": tags,
        "hashtags": ["#BanglaStory", "#বাংলাগল্প", "#BanglaCartoon"],
        "playlist": "Bangla Moral Stories",
        "language": "bn-BD",
        "category": "Film & Animation",
        "made_for_kids": False,
        "duration_seconds": _total_duration(session, project),
        "scene_count": len(script.content_json.get("scenes", [])) if script else 0,
        "export_profile": project.export_profile,
    }


def _transliterate_hint(title_bn: str) -> str:
    """The English title is left for the operator to confirm; never auto-mangled."""
    return ""


def _total_duration(session: Session, project: Project) -> float:
    from ..models import Shot

    shots = session.exec(select(Shot).where(Shot.project_id == project.id)).all()
    return round(sum(float(s.duration_seconds or 0) for s in shots), 2)


def export_bundle(
    session: Session,
    project: Project,
    video_path: Optional[Path] = None,
    make_zip: bool = True,
) -> dict:
    paths = ProjectPaths(project.id).ensure()
    export_dir = paths.exports / "package"
    export_dir.mkdir(parents=True, exist_ok=True)

    if video_path is None:
        last = session.exec(
            select(RenderJob)
            .where(RenderJob.project_id == project.id, RenderJob.status == "COMPLETED")
            .order_by(RenderJob.created_at.desc())
        ).first()
        video_path = resolve(last.output_path) if last and last.output_path else None

    metadata = build_metadata(session, project)
    (export_dir / "youtube_metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (export_dir / "youtube_description.txt").write_text(
        f"{metadata['title_bn']}\n\n{metadata['description']}\n\n{' '.join(metadata['hashtags'])}\n",
        encoding="utf-8",
    )
    (export_dir / "tags.txt").write_text("\n".join(metadata["tags"]), encoding="utf-8")

    # Subtitles for upload
    sub = session.exec(
        select(Subtitle).where(Subtitle.project_id == project.id).order_by(Subtitle.created_at.desc())
    ).first()
    if sub and sub.srt_path:
        srt = resolve(sub.srt_path)
        if srt.exists():
            shutil.copy2(srt, export_dir / "subtitles_bn.srt")

    # Thumbnail from the rendered video
    if video_path and Path(video_path).exists():
        try:
            info = probe(video_path)
            at = min(max(3.0, info.duration * 0.1), max(3.0, info.duration - 1))
            make_thumbnail(Path(video_path), export_dir / "thumbnail.jpg", at)
        except MediaError:
            pass
        shutil.copy2(video_path, export_dir / Path(video_path).name)

    # QC summary
    report = session.exec(
        select(QualityReport).where(QualityReport.project_id == project.id).order_by(QualityReport.created_at.desc())
    ).first()
    if report:
        (export_dir / "quality_report.json").write_text(
            json.dumps(
                {
                    "production_ready": report.production_ready,
                    "needs_review": report.needs_review,
                    "passed": report.passed,
                    "failed": report.failed,
                    "warnings": report.warnings,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    (export_dir / "README.txt").write_text(
        f"""EXPORT PACKAGE - {project.title}
Generated {datetime.now(timezone.utc).isoformat()}

Contents
--------
youtube_metadata.json  title, description, tags, hashtags
youtube_description.txt  paste-ready description
tags.txt               one tag per line
subtitles_bn.srt       Bengali subtitles for upload
thumbnail.jpg          frame extracted from the final video
quality_report.json    automated QC results
*.mp4                  the rendered video (if available)

Upload checklist
----------------
1. Upload the MP4.
2. Paste youtube_description.txt.
3. Upload subtitles_bn.srt as Bengali subtitles.
4. Set thumbnail.jpg.
5. Set the video language to Bengali (Bangladesh).
""",
        encoding="utf-8",
    )

    result = {
        "export_dir": str(export_dir),
        "files": sorted(p.name for p in export_dir.iterdir() if p.is_file()),
        "metadata": metadata,
    }

    if make_zip:
        zip_path = paths.exports / f"{project.slug or project.id}_package.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for file in export_dir.rglob("*"):
                if file.is_file():
                    zf.write(file, file.relative_to(export_dir))
            manifest = paths.root / "project.json"
            if manifest.exists():
                zf.write(manifest, "project.json")
        result["zip"] = str(zip_path)
    return result


def archive_project(session: Session, project: Project) -> Path:
    """Full portable archive: DB rows as JSON plus every asset file."""
    paths = ProjectPaths(project.id).ensure()
    dump_dir = paths.exports / "db_dump"
    dump_dir.mkdir(parents=True, exist_ok=True)

    payload: dict[str, list] = {"project": [project.model_dump(mode="json")]}
    for name, model in _dump_targets().items():
        rows = session.exec(select(model).where(model.project_id == project.id)).all()  # type: ignore[attr-defined]
        payload[name] = [r.model_dump(mode="json") for r in rows]
    (dump_dir / "project_data.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )

    zip_path = paths.exports / f"{project.slug or project.id}_full_archive.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for file in paths.root.rglob("*"):
            if file.is_file() and file != zip_path:
                zf.write(file, file.relative_to(paths.root))
    return zip_path


def _dump_targets() -> dict:
    from ..models import (
        AudioAsset as AA,
        Character,
        CharacterAsset,
        Environment,
        PipelineCheckpoint,
        Prompt,
        QualityReport as QR,
        RenderJob,
        Scene,
        Script,
        Shot,
        Story,
        Subtitle,
        Timeline,
        VideoAsset as VA,
    )

    return {
        "stories": Story, "scripts": Script, "scenes": Scene, "shots": Shot,
        "characters": Character, "character_assets": CharacterAsset,
        "environments": Environment, "prompts": Prompt, "video_assets": VA,
        "audio_assets": AA, "subtitles": Subtitle, "timelines": Timeline,
        "render_jobs": RenderJob, "quality_reports": QR, "checkpoints": PipelineCheckpoint,
    }


def profile_label(profile: str) -> str:
    return EXPORT_PROFILES.get(profile, {}).get("label", profile)
