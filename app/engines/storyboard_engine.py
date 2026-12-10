"""Storyboard generator (PRD Module 05).

A panel is a planning document: composition, camera, action, timing and the
image prompt that produces the frame. Panels are generated from validated shot
data, not from prose.

Panel images are optional. If you render them in Flow or an image model, drop the
file in and it is attached to the panel. The app never invents an image.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from sqlmodel import Session, select

from ..models import ApprovalState, Character, CharacterAsset, Project, Prompt, Script, Shot, StoryboardPanel
from ..paths import ProjectPaths, resolve
from ..schemas import ScriptDoc
from .prompt_engine import build_start_frame

log = logging.getLogger(__name__)


class StoryboardEngine:
    def __init__(self, session: Session):
        self.session = session

    def generate(self, project: Project, script: Script) -> list[StoryboardPanel]:
        doc = ScriptDoc.model_validate(script.content_json)
        paths = ProjectPaths(project.id).ensure()
        shot_rows = {
            s.shot_key: s
            for s in self.session.exec(select(Shot).where(Shot.project_id == project.id)).all()
        }
        refs = self._reference_flags(project.id)

        # A storyboard pass replaces the previous draft panels, but approved
        # panels with an attached image are preserved.
        existing = self.session.exec(
            select(StoryboardPanel).where(StoryboardPanel.project_id == project.id)
        ).all()
        keep = {p.shot_key: p for p in existing if p.approval == ApprovalState.APPROVED.value and p.image_path}
        for panel in existing:
            if panel.shot_key not in keep:
                self.session.delete(panel)
        self.session.flush()

        panels: list[StoryboardPanel] = []
        for order, shot in enumerate(doc.all_shots(), start=1):
            shot_row = shot_rows.get(shot.shot_id)
            chars = [c for c in doc.characters if c.char_key in shot.characters]
            env = doc.environment(shot.environment)
            image_prompt = build_start_frame(shot, chars, env)

            panel = keep.get(shot.shot_id) or StoryboardPanel(
                project_id=project.id,
                shot_id=shot_row.id if shot_row else "",
                shot_key=shot.shot_id,
            )
            panel.panel_order = order
            panel.composition = self._composition(shot)
            panel.characters_present = list(shot.characters)
            panel.camera_angle = f"{shot.camera.angle}, {shot.camera.shot}"
            panel.camera_movement = shot.camera.movement
            panel.action = shot.action
            panel.duration_seconds = shot.duration_seconds
            panel.lighting = shot.lighting
            panel.image_prompt = image_prompt
            if panel.approval != ApprovalState.APPROVED.value:
                panel.approval = ApprovalState.PENDING.value
            self.session.add(panel)
            panels.append(panel)
        self.session.flush()

        self._write_panel_sheet(paths, doc, panels)
        return panels

    # ------------------------------------------------------------------
    @staticmethod
    def _composition(shot) -> str:
        framing = {
            "establishing": "subject small in frame, environment dominant, strong leading lines",
            "wide": "subject left of centre, environment readable behind",
            "medium": "subject fills half the frame, hands visible",
            "medium_close": "head and shoulders, background softly defocused",
            "close_up": "face fills the frame, eyes on the upper third",
            "extreme_close_up": "single detail, texture prominent",
            "over_shoulder": "foreground shoulder frames the listener",
            "pov": "first person, hands or eyeline into the scene",
            "two_shot": "two subjects balanced left and right",
            "insert": "object isolated, shallow depth of field",
        }.get(shot.camera.shot, "subject centred, environment readable")
        chars = ", ".join(shot.characters) or "no characters"
        return f"{framing}. Characters: {chars}. Movement: {shot.camera.movement}."

    def _reference_flags(self, project_id: str) -> dict[str, bool]:
        rows = self.session.exec(select(Character).where(Character.project_id == project_id)).all()
        out: dict[str, bool] = {}
        for char in rows:
            count = len(
                self.session.exec(
                    select(CharacterAsset).where(CharacterAsset.character_id == char.id)
                ).all()
            )
            out[char.char_key] = count > 0
        return out

    @staticmethod
    def _write_panel_sheet(paths: ProjectPaths, doc: ScriptDoc, panels: list[StoryboardPanel]) -> Path:
        lines = [f"# Storyboard - {doc.title}", "", f"{len(panels)} panels", ""]
        for panel in panels:
            lines += [
                f"## Panel {panel.panel_order:02d} - {panel.shot_key}",
                f"- duration: {panel.duration_seconds:.1f}s",
                f"- camera: {panel.camera_angle} / {panel.camera_movement}",
                f"- characters: {', '.join(panel.characters_present) or '-'}",
                f"- lighting: {panel.lighting}",
                f"- composition: {panel.composition}",
                f"- action: {panel.action}",
                "",
                "```text",
                panel.image_prompt,
                "```",
                "",
            ]
        target = paths.storyboard / "STORYBOARD.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(lines), encoding="utf-8")
        return target

    def attach_image(self, panel: StoryboardPanel, image: Path, source: str = "flow") -> StoryboardPanel:
        paths = ProjectPaths(panel.project_id).ensure()
        dest = paths.storyboard / f"{panel.shot_key}{image.suffix.lower()}"
        if image.resolve() != dest.resolve():
            dest.write_bytes(image.read_bytes())
        panel.image_path = paths.rel(dest)
        panel.approval = ApprovalState.APPROVED.value
        self.session.add(panel)
        self.session.flush()
        return panel


def panels_for_project(session: Session, project_id: str) -> list[StoryboardPanel]:
    return list(
        session.exec(
            select(StoryboardPanel)
            .where(StoryboardPanel.project_id == project_id)
            .order_by(StoryboardPanel.panel_order)
        ).all()
    )
