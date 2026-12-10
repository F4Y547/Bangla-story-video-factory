"""YouTube export enhancements: chapters, English title and production report."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlmodel import Session, select

from ..editor import export_manager
from ..models import AudioAsset, Project, QualityReport, Scene
from ..paths import ProjectPaths

log = logging.getLogger(__name__)


def chapters(session: Session, project: Project) -> list[dict]:
    """Chapters are only emitted when scene timings are measured from audio."""
    voiced = session.exec(
        select(AudioAsset).where(AudioAsset.project_id == project.id, AudioAsset.kind.in_(["narration", "dialogue"]))
    ).first()
    if voiced is None:
        return []
    scenes = session.exec(
        select(Scene).where(Scene.project_id == project.id).order_by(Scene.order_index)
    ).all()
    out, cursor = [], 0.0
    for scene in scenes:
        duration = float(scene.duration_seconds or 0)
        if duration <= 0:
            continue
        minutes, seconds = divmod(int(cursor), 60)
        hours, minutes = divmod(minutes, 60)
        stamp = f"{hours:02d}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"
        out.append({"start": round(cursor, 2), "timestamp": stamp, "title": scene.title or f"Scene {scene.order_index}"})
        cursor += duration
    return out


def production_report(session: Session, project: Project) -> dict:
    report = session.exec(
        select(QualityReport)
        .where(QualityReport.project_id == project.id)
        .order_by(QualityReport.created_at.desc())
    ).first()
    from ..models import Script, Story, VideoAsset
    story = session.exec(select(Story).where(Story.project_id == project.id)).first()
    script = session.exec(select(Script).where(Script.project_id == project.id)).first()
    return {
        "project_id": project.id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "title_bn": project.title or (story.title if story else ""),
        "title_en": (project.settings_json or {}).get("title_en", ""),
        "export_profile": project.export_profile,
        "scene_count": len((script.content_json or {}).get("scenes", [])) if script else 0,
        "shot_count": len(session.exec(
            select(VideoAsset).where(VideoAsset.project_id == project.id, VideoAsset.selected == True)  # noqa: E712
        ).all()),
        "quality": {
            "production_ready": report.production_ready if report else False,
            "passed": len(report.passed) if report else 0,
            "failed": len(report.failed) if report else 0,
            "warnings": len(report.warnings) if report else 0,
        } if report else {"production_ready": False, "passed": 0, "failed": 0, "warnings": 0},
        "note": "Automated technical QC only; creative approval remains a human review.",
    }


def build(session: Session, project: Project, video_path: Optional[Path] = None) -> dict:
    result = export_manager.export_bundle(session, project, video_path=video_path)
    export_dir = Path(result["export_dir"])
    chapter_list = chapters(session, project)
    title_en = (project.settings_json or {}).get("title_en", "")

    metadata_path = export_dir / "youtube_metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["title_en"] = title_en
    metadata["chapters"] = chapter_list
    metadata["chapter_note"] = "derived from measured scene timings" if chapter_list else "unavailable until voice timing exists"
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")

    chapter_lines = ["CHAPTERS", "--------"]
    chapter_lines += [f"{c['timestamp']} {c['title']}" for c in chapter_list] or [
        "Chapters are unavailable: generate voice and subtitles first."
    ]
    (export_dir / "chapters.txt").write_text("\n".join(chapter_lines) + "\n", encoding="utf-8")

    report = production_report(session, project)
    (export_dir / "production_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (export_dir / "production_report.md").write_text(
        "\n".join([
            f"# Production report — {report['title_bn']}", "",
            f"- Export profile: {report['export_profile']}",
            f"- Scenes: {report['scene_count']}",
            f"- Approved clips: {report['shot_count']}",
            f"- Production ready: {report['quality']['production_ready']}",
            f"- QC passed/failed/warnings: {report['quality']['passed']}/"
            f"{report['quality']['failed']}/{report['quality']['warnings']}", "",
            report["note"],
        ]),
        encoding="utf-8",
    )
    readme = export_dir / "README.txt"
    extra = "chapters.txt         YouTube chapter timestamps (when timings are reliable)\nproduction_report.*  automated QC and production summary\n"
    readme.write_text(readme.read_text(encoding="utf-8").replace("Upload checklist", extra + "\nUpload checklist"), encoding="utf-8")

    result["files"] = sorted(p.name for p in export_dir.iterdir() if p.is_file())
    result["chapters"] = chapter_list
    result["title_en"] = title_en
    if result.get("zip"):
        # Rebuild the ZIP so it matches the final directory instead of appending
        # stale duplicate entries.
        import zipfile
        zip_path = Path(result["zip"])
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for file in sorted(export_dir.rglob("*")):
                if file.is_file():
                    zf.write(file, file.relative_to(export_dir))
            project_json = ProjectPaths(project.id).root / "project.json"
            if project_json.exists():
                zf.write(project_json, "project.json")
    return result
