"""Bengali subtitle editing, styling, timing and export."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from sqlmodel import Session, select

from ..config import EXPORT_PROFILES, settings
from ..engines import subtitle_engine
from ..models import Project, Subtitle, utcnow
from ..paths import ProjectPaths, resolve
from .errors import NotFoundError, ValidationError

log = logging.getLogger(__name__)

DEFAULT_STYLE = {
    "font": settings.subtitle_font,
    "font_size": 48,
    "primary_colour": "&H00FFFFFF",
    "outline_colour": "&H00141414",
    "back_colour": "&H80000000",
    "outline": 3,
    "shadow": 1,
    "alignment": 2,          # 2 = bottom centre; 8 = top centre
    "margin_v": 60,
    "max_chars": subtitle_engine.MAX_CHARS_PER_LINE,
    "max_lines": subtitle_engine.MAX_LINES,
    "speaker_labels": False,
}


def get_style(session: Session, project_id: str) -> dict:
    project = session.get(Project, project_id)
    if project is None:
        raise NotFoundError("project not found")
    return {**DEFAULT_STYLE, **(project.settings_json or {}).get("subtitle_style", {})}


def set_style(session: Session, project_id: str, changes: dict) -> dict:
    project = session.get(Project, project_id)
    if project is None:
        raise NotFoundError("project not found")
    style = {**DEFAULT_STYLE, **(project.settings_json or {}).get("subtitle_style", {})}
    for key in ("font", "primary_colour", "outline_colour", "back_colour"):
        if key in changes:
            style[key] = str(changes[key])
    for key in ("font_size", "outline", "shadow", "alignment", "margin_v", "max_chars", "max_lines"):
        if key in changes:
            try:
                style[key] = int(changes[key])
            except (TypeError, ValueError) as exc:
                raise ValidationError(f"{key} must be an integer") from exc
    if "speaker_labels" in changes:
        style["speaker_labels"] = bool(changes["speaker_labels"])
    if not 1 <= style["font_size"] <= 160:
        raise ValidationError("font_size must be between 1 and 160")
    if not 1 <= style["max_lines"] <= 3:
        raise ValidationError("max_lines must be between 1 and 3")
    if style["alignment"] not in {1, 2, 3, 5, 6, 7, 8, 9}:
        raise ValidationError("alignment must be a valid libass alignment number")
    settings_json = dict(project.settings_json or {})
    settings_json["subtitle_style"] = style
    project.settings_json = settings_json
    session.add(project)
    session.flush()
    _rewrite_files(session, project_id, style)
    return style


def _latest(session: Session, project_id: str) -> Subtitle:
    row = session.exec(
        select(Subtitle).where(Subtitle.project_id == project_id).order_by(Subtitle.created_at.desc())
    ).first()
    if row is None:
        raise NotFoundError("no subtitles generated yet")
    return row


def segments(session: Session, project_id: str, preview: bool = True) -> list[dict]:
    row = _latest(session, project_id)
    style = get_style(session, project_id)
    out = []
    for seg in row.segments_json or []:
        text = str(seg.get("text", ""))
        if style.get("speaker_labels") and seg.get("speaker"):
            text = f"{seg['speaker']}: {text}"
        item = {
            "index": seg.get("index"), "start": seg.get("start"), "end": seg.get("end"),
            "text": text, "speaker": seg.get("speaker", ""),
        }
        if preview:
            item["wrapped"] = subtitle_engine.wrap_bengali(
                text, int(style["max_chars"]), int(style["max_lines"])
            )
        out.append(item)
    return out


def regenerate(session: Session, project_id: str, width: int = 1920, height: int = 1080) -> Subtitle:
    project = session.get(Project, project_id)
    if project is None:
        raise NotFoundError("project not found")
    row = subtitle_engine.SubtitleEngine(session).generate(project, width, height)
    _rewrite_files(session, project_id, get_style(session, project_id), width, height)
    return row


def adjust_timing(
    session: Session, project_id: str, offset: float = 0.0, scale: float = 1.0
) -> Subtitle:
    source = _latest(session, project_id)
    if scale <= 0:
        raise ValidationError("scale must be positive")
    updated = []
    for seg in source.segments_json or []:
        start = max(0.0, float(seg.get("start", 0)) * scale + offset)
        end = max(start + 0.2, float(seg.get("end", 0)) * scale + offset)
        updated.append({**seg, "start": round(start, 3), "end": round(end, 3)})
    _resolve_overlaps(updated)
    return _new_version(session, source, updated)


def edit_segment(
    session: Session, project_id: str, index: int,
    start: Optional[float] = None, end: Optional[float] = None, text: Optional[str] = None,
) -> Subtitle:
    source = _latest(session, project_id)
    segs = [dict(s) for s in (source.segments_json or [])]
    target = next((s for s in segs if s.get("index") == index), None)
    if target is None:
        raise NotFoundError(f"subtitle segment {index} not found")
    if start is not None:
        target["start"] = round(max(0.0, float(start)), 3)
    if end is not None:
        target["end"] = round(max(0.0, float(end)), 3)
    if text is not None:
        target["text"] = subtitle_engine.clean_bengali_text(str(text))
    if target["end"] <= target["start"]:
        raise ValidationError("segment end must be after start")
    _resolve_overlaps(segs)
    return _new_version(session, source, segs)


def _resolve_overlaps(segs: list[dict]) -> None:
    segs.sort(key=lambda s: float(s.get("start", 0)))
    for prev, cur in zip(segs, segs[1:]):
        if float(prev["end"]) > float(cur["start"]):
            prev["end"] = round(max(float(prev["start"]) + 0.2, float(cur["start"]) - 0.02), 3)
    for i, seg in enumerate(segs, start=1):
        seg["index"] = i


def _new_version(session: Session, source: Subtitle, segs: list[dict]) -> Subtitle:
    row = Subtitle(
        project_id=source.project_id, language=source.language,
        segments_json=segs, srt_path=source.srt_path, ass_path=source.ass_path,
        created_at=utcnow(),
    )
    session.add(row)
    session.flush()
    _rewrite_files(session, source.project_id, get_style(session, source.project_id))
    return row


def _rewrite_files(
    session: Session, project_id: str, style: dict, width: int = 1920, height: int = 1080
) -> None:
    row = _latest(session, project_id)
    segs = []
    for s in row.segments_json or []:
        text = str(s.get("text", ""))
        if style.get("speaker_labels") and s.get("speaker"):
            text = f"{s['speaker']}: {text}"
        segs.append(subtitle_engine.SubtitleSegment(
            index=int(s.get("index", 0)), start=float(s.get("start", 0)),
            end=float(s.get("end", 0)), text=text, speaker=s.get("speaker", ""),
        ))
    paths = ProjectPaths(project_id).ensure()
    srt = subtitle_engine.write_srt(segs, paths.subtitles / "subtitles_bn.srt")
    ass = _write_styled_ass(segs, paths.subtitles / "subtitles_bn.ass", style, width, height)
    row.srt_path = paths.rel(srt)
    row.ass_path = paths.rel(ass)
    session.add(row)
    session.flush()


def _write_styled_ass(
    segments: list[subtitle_engine.SubtitleSegment], path: Path,
    style: dict, width: int, height: int,
) -> Path:
    """Write an ASS file honouring the user's subtitle styling."""
    font = str(style["font"])
    size = int(style["font_size"])
    margin_v = int(style["margin_v"])
    margin_h = int(width * 0.06)
    line_h = max(int(size * subtitle_engine.BENGALI_LINE_HEIGHT), size + 6)
    header = f"""[Script Info]
; Generated by Bangla Story Video Factory
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Bengali,{font},{size},{style['primary_colour']},&H000000FF,{style['outline_colour']},{style['back_colour']},0,0,0,0,100,100,0,0,1,{style['outline']},{style['shadow']},{style['alignment']},{margin_h},{margin_h},{margin_v},1
Style: Title,{font},{int(size * 1.45)},&H00FFFFFF,&H000000FF,&H00202020,&H90000000,-1,0,0,0,100,100,0,0,1,4,2,8,80,80,{int(height * 0.10)},1
Style: Channel,{font},{int(size * 0.55)},&H00D8D8D8,&H000000FF,&H00101010,&H90000000,0,0,0,0,100,100,0,0,1,2,1,8,80,80,{int(height * 0.075) + int(size * 1.45)},1
Style: Credit,{font},{int(size * 0.72)},&H00E8E8E8,&H000000FF,&H00101010,&H90000000,0,0,0,0,100,100,0,0,1,2,1,5,80,80,80,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    max_chars, max_lines = int(style["max_chars"]), int(style["max_lines"])
    for seg in segments:
        wrapped = subtitle_engine.wrap_bengali(seg.text, max_chars, max_lines) or [seg.text.strip()]
        body = r"\N".join(w.replace("{", "(").replace("}", ")") for w in wrapped)
        start = subtitle_engine._ass_time(seg.start)
        end = subtitle_engine._ass_time(seg.end)
        if len(wrapped) == 1:
            lines.append(f"Dialogue: 0,{start},{end},Bengali,{seg.speaker},0,0,0,,{body}")
            continue
        cx = width // 2
        bottom = height - margin_v
        for i, line in enumerate(wrapped):
            y = bottom - (len(wrapped) - 1 - i) * line_h
            lines.append(
                f"Dialogue: 0,{start},{end},Bengali,{seg.speaker},0,0,0,,"
                f"{{\\an{style['alignment']}\\pos({cx},{y})}}{line.replace('{', '(').replace('}', ')')}"
            )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def export_paths(session: Session, project_id: str) -> dict:
    row = _latest(session, project_id)
    return {
        "srt": str(resolve(row.srt_path)),
        "ass": str(resolve(row.ass_path)),
        "srt_exists": resolve(row.srt_path).exists(),
        "ass_exists": resolve(row.ass_path).exists(),
        "profile": get_style(session, project_id),
    }
