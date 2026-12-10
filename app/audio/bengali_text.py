"""Bengali text preparation that never rewrites the author's meaning."""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

_BN_DIGITS = {ord("0"): "০", ord("1"): "১", ord("2"): "২", ord("3"): "৩",
              ord("4"): "৪", ord("5"): "৫", ord("6"): "৬", ord("7"): "৭",
              ord("8"): "৮", ord("9"): "৯"}


@dataclass
class PreparedText:
    original: str
    prepared: str
    changes: list[str]


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[।!?])\s+", text.strip())
    return [p.strip() for p in parts if p.strip()]


def normalize_unicode(text: str) -> str:
    """NFC-normalise Bengali text and strip control characters."""
    text = unicodedata.normalize("NFC", text)
    return "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch)[0] != "C")


def _load_pronunciation(project_id: str | None, custom: dict | None) -> dict:
    result: dict[str, str] = {}
    if project_id:
        from ..config import PROJECTS_DIR
        path = PROJECTS_DIR / project_id / "audio" / "pronunciation.json"
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    result.update({str(k): str(v) for k, v in loaded.items()})
            except json.JSONDecodeError:
                pass
    if custom:
        result.update({str(k): str(v) for k, v in custom.items()})
    return result


def prepare_text(
    text: str,
    *,
    convert_numbers: bool = False,
    pronunciation: dict | None = None,
    project_id: str | None = None,
    pause_marker: str = "...",
) -> PreparedText:
    """Produce a model-facing copy while preserving the exact original text.

    Only reversible, explicitly enabled transformations are applied: Unicode NFC,
    whitespace cleanup, optional digit conversion and a user-controlled pronunciation
    dictionary. No sentence or phrase is silently rephrased.
    """
    changes: list[str] = []
    prepared = normalize_unicode(text)
    if prepared != text:
        changes.append("unicode_normalization")
    collapsed = re.sub(r"[ \t]+", " ", prepared).strip()
    if collapsed != prepared:
        changes.append("whitespace_cleanup")
    prepared = collapsed
    if convert_numbers:
        converted = prepared.translate(_BN_DIGITS)
        if converted != prepared:
            changes.append("digits_to_bengali")
        prepared = converted
    for source, replacement in _load_pronunciation(project_id, pronunciation).items():
        if source and source in prepared:
            prepared = prepared.replace(source, replacement)
            changes.append(f"pronunciation:{source}")
    if pause_marker and pause_marker in prepared:
        # A literal pause marker becomes a short punctuation pause, not invented words.
        prepared = prepared.replace(pause_marker, "।")
        changes.append("pause_marker_to_punctuation")
    return PreparedText(original=text, prepared=prepared, changes=changes)


def dialogue_chunks(text: str, max_chars: int = 320) -> list[str]:
    """Split long lines on sentence boundaries without dropping punctuation."""
    if len(text) <= max_chars:
        return [text]
    chunks, current = [], ""
    for sentence in split_sentences(text):
        if current and len(current) + len(sentence) + 1 > max_chars:
            chunks.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        chunks.append(current)
    return chunks
