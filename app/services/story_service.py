"""Story editing, revision and approval — one source of truth for UI and API.

Version safety: an approved story is never mutated. Editing or restoring an
approved version creates a new DRAFT version, so the approved text remains
recoverable. Only draft/pending/rejected versions are edited in place.
"""
from __future__ import annotations

import logging
import re
from typing import Optional

from sqlmodel import Session, select

from ..engines import story_engine
from ..models import ApprovalState, Project, Story, utcnow
from ..providers.llm.base import LLMError, get_llm
from ..schemas import StoryRequest
from .errors import ConflictError, NotFoundError, ValidationError

log = logging.getLogger(__name__)

EDITABLE = (
    "title", "synopsis", "body_bn", "opening_hook", "main_conflict",
    "climax", "ending", "moral", "youtube_description",
)

# Deterministic, offline-safe Bengali expansion lines. These are appended only
# when an LLM provider is not configured, and only to paragraphs that need them.
_EXPANSIONS = (
    "চারপাশের পরিবেশ এক নতুন করে জীবন্ত হয়ে উঠল।",
    "এই ছোট্ট মুহূর্তটাই গল্পের মোড়কে নতুন দিক দিল।",
    "নীরবতার মাঝে একটা নতুন সম্ভাবনা জন্ম নিল।",
    "দর্শক যেন সেই দৃশ্যের ভেতরে দাঁড়িয়ে আছেন।",
)


def get(session: Session, story_id: str) -> Story:
    story = session.get(Story, story_id)
    if story is None:
        raise NotFoundError("story not found")
    return story


def latest(session: Session, project_id: str) -> Optional[Story]:
    return story_engine.latest_story(session, project_id)


def list_versions(session: Session, project_id: str) -> list[dict]:
    rows = session.exec(
        select(Story).where(Story.project_id == project_id).order_by(Story.version.desc())
    ).all()
    return [
        {
            "id": s.id, "version": s.version, "title": s.title,
            "approval": s.approval, "created_at": s.created_at.isoformat(),
            "body_length": len(s.body_bn or ""),
        }
        for s in rows
    ]


def _next_version(session: Session, project_id: str) -> int:
    return len(session.exec(select(Story).where(Story.project_id == project_id)).all()) + 1


def _clone(source: Story, project_id: str, version: int) -> Story:
    return Story(
        project_id=project_id,
        version=version,
        title=source.title, synopsis=source.synopsis, body_bn=source.body_bn,
        opening_hook=source.opening_hook, main_conflict=source.main_conflict,
        climax=source.climax, ending=source.ending, moral=source.moral,
        youtube_description=source.youtube_description,
        scene_outline=list(source.scene_outline or []),
        characters_json=list(source.characters_json or []),
        genre=source.genre, provider=source.provider, model=source.model,
        approval=ApprovalState.DRAFT.value,
    )


def edit(
    session: Session,
    story_id: str,
    changes: dict,
    expected_version: Optional[int] = None,
) -> Story:
    """Apply explicit field changes, creating a new version when approved.

    ``expected_version`` enables optimistic concurrency: pass the version the
    user saw in the editor to avoid silently overwriting a newer revision.
    """
    story = get(session, story_id)
    if expected_version is not None and story.version != expected_version:
        raise ConflictError(
            f"story was revised while editing (expected v{expected_version}, found v{story.version}); reload before saving"
        )
    if story.approval == ApprovalState.APPROVED.value:
        story = _clone(story, story.project_id, _next_version(session, story.project_id))
        session.add(story)
        session.flush()
    applied = 0
    for key in EDITABLE:
        if key in changes and changes[key] is not None:
            setattr(story, key, str(changes[key]))
            applied += 1
    if applied == 0:
        raise ValidationError("no editable story fields were supplied")
    story.approval = ApprovalState.DRAFT.value
    story.approved_at = None
    session.add(story)
    session.flush()
    return story


def approve(session: Session, story_id: str) -> Story:
    story = get(session, story_id)
    story.approval = ApprovalState.APPROVED.value
    story.approved_at = utcnow()
    session.add(story)
    session.flush()
    return story


def reject(session: Session, story_id: str, reason: str = "") -> Story:
    story = get(session, story_id)
    story.approval = ApprovalState.REJECTED.value
    if reason:
        story.main_conflict = f"{story.main_conflict}\n[পুনরায় পর্যালোচনা: {reason}]".strip()
    session.add(story)
    session.flush()
    return story


def restore_version(session: Session, story_id: str) -> Story:
    """Clone an older story as a fresh DRAFT version; never overwrite the approved one."""
    source = get(session, story_id)
    clone = _clone(source, source.project_id, _next_version(session, source.project_id))
    session.add(clone)
    session.flush()
    return clone


def regenerate(
    session: Session, project: Project, req: Optional[StoryRequest] = None
) -> Story:
    """Generate a new story version. Previously approved versions are untouched."""
    if req is None:
        req = StoryRequest(
            idea=project.idea, genre=project.genre, target_minutes=project.target_minutes,
            num_characters=3, moral="",
        )
    return story_engine.StoryEngine(session).generate(project, req)


# ----------------------------------------------------------------------
# Assisted rewrites
# ----------------------------------------------------------------------
def _paragraphs(story: Story) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", story.body_bn or "") if p.strip()]


def _save_paragraphs(story: Story, paragraphs: list[str]) -> None:
    story.body_bn = "\n\n".join(p.strip() for p in paragraphs if p.strip())


def _llm_text(system: str, prompt: str, fallback: str) -> str:
    llm = get_llm()
    if llm is None:
        return fallback
    try:
        text = (llm.generate_text(system, prompt) or "").strip()
        return text or fallback
    except (LLMError, ValueError, TypeError) as exc:
        log.warning("story rewrite provider failed (%s); used local rewrite", exc)
        return fallback


def _vary_sentences(paragraph: str) -> str:
    """Light deterministic sentence-variety pass used when no LLM is configured."""
    sentences = [s.strip() for s in re.split(r"(?<=[।?!])\s+", paragraph) if s.strip()]
    if len(sentences) < 2:
        return paragraph
    out: list[str] = []
    for i, sentence in enumerate(sentences):
        # Break an overlong sentence at its first comma into two natural sentences.
        if len(sentence) > 110 and "," in sentence:
            head, tail = sentence.split(",", 1)
            out.extend([head.strip() + "।", tail.strip().rstrip("।") + "।"])
        else:
            out.append(sentence)
        # Merge a very short follow-up sentence with its predecessor.
        if i + 1 < len(sentences) and len(sentences[i + 1]) < 18 and out:
            nxt = sentences[i + 1].rstrip("।")
            out[-1] = out[-1].rstrip("।") + " আর " + nxt + "।"
            sentences[i + 1] = ""
    return " ".join(s for s in out if s)


def rewrite_paragraph(session: Session, story_id: str, index: int, instruction: str = "") -> Story:
    story = _revision_base(session, story_id)
    paras = _paragraphs(story)
    if not 0 <= index < len(paras):
        raise ValidationError(f"paragraph index {index} out of range (0-{len(paras) - 1})")
    fallback = _vary_sentences(paras[index])
    prompt = (
        f"Rewrite this Bangla story paragraph in natural Bangladeshi Bangla. "
        f"Keep the same meaning and characters. Instruction: {instruction or 'improve flow and vividness'}\n\n"
        f"{paras[index]}"
    )
    paras[index] = _llm_text(
        "You are a Bengali story editor. Return only the rewritten paragraph, no commentary.",
        prompt, fallback,
    )
    _save_paragraphs(story, paras)
    session.add(story)
    session.flush()
    return story


def expand(session: Session, story_id: str) -> Story:
    story = _revision_base(session, story_id)
    paras = _paragraphs(story)
    if not paras:
        raise ValidationError("story has no paragraphs to expand")
    fallback = list(paras)
    for i, para in enumerate(paras):
        if len(para) < 240:
            fallback[i] = para.rstrip("। ") + "। " + _EXPANSIONS[i % len(_EXPANSIONS)]
    prompt = (
        "Expand this Bengali story by adding vivid, relevant detail without inventing "
        "new plot events. Return only the full story with paragraphs separated by blank lines.\n\n"
        + story.body_bn
    )
    expanded = _llm_text("You are a Bengali story writer.", prompt, "\n\n".join(fallback))
    story.body_bn = expanded
    session.add(story)
    session.flush()
    return story


def shorten(session: Session, story_id: str) -> Story:
    story = _revision_base(session, story_id)
    paras = _paragraphs(story)
    if not paras:
        raise ValidationError("story has no paragraphs to shorten")
    shortened: list[str] = []
    for para in paras:
        sentences = [s.strip() for s in re.split(r"(?<=[।?!])\s+", para) if s.strip()]
        if len(sentences) > 3:
            # Drop the shortest sentence; the remaining beats keep the plot intact.
            sentences.remove(min(sentences, key=len))
        shortened.append(" ".join(sentences))
    story.body_bn = "\n\n".join(shortened)
    session.add(story)
    session.flush()
    return story


def improve_dialogue(session: Session, story_id: str) -> Story:
    story = _revision_base(session, story_id)
    outline = list(story.scene_outline or [])
    changed = 0
    for scene in outline:
        for line in scene.get("dialogue", []) or []:
            text = str(line.get("text_bn", "")).strip()
            if not text:
                continue
            if not line.get("emotion") or line.get("emotion") == "neutral":
                line["emotion"] = "expressive"
                changed += 1
            if not text.endswith(("।", "?", "!", "…")):
                line["text_bn"] = text + "।"
                changed += 1
    story.scene_outline = outline
    session.add(story)
    session.flush()
    log.info("improved %s dialogue line(s) in story %s", changed, story.id)
    return story


def _revision_base(session: Session, story_id: str) -> Story:
    """Return a story safe to edit: clone it when it was approved."""
    story = get(session, story_id)
    if story.approval == ApprovalState.APPROVED.value:
        story = _clone(story, story.project_id, _next_version(session, story.project_id))
        session.add(story)
        session.flush()
    return story
