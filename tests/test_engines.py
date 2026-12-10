"""Story, script and prompt engine tests (no network, no API key)."""
from __future__ import annotations

import re

import pytest

from app.db import get_session
from app.engines import script_engine, story_engine
from app.engines.offline_brain import compose
from app.engines.prompt_engine import PromptEngine, build_negative, build_positive
from app.models import Project
from app.schemas import ScriptDoc, StoryRequest

BENGALI = re.compile(r"[\u0980-\u09FF]")


def test_offline_composer_produces_bengali_story():
    req = StoryRequest(idea="এক গ্রামের বুদ্ধিমান ছেলে", genre="folk_comedy", target_minutes=4, num_characters=4)
    plan = compose(req)
    assert plan.title
    assert len(plan.beats) >= 6
    assert BENGALI.search(plan.title)
    assert len(plan.characters) >= 4
    assert all(BENGALI.search(c["name_bn"]) for c in plan.characters)
    # every referenced role must exist in the cast
    cast = {c["role"] for c in plan.characters}
    for beat in plan.beats:
        for role in beat.roles:
            assert role in cast, f"{beat.kind} references missing role {role}"


def test_offline_composer_is_deterministic():
    req = StoryRequest(idea="নদীর ধারে এক সত্যি কথা", genre="moral", target_minutes=3)
    first, second = compose(req), compose(req)
    assert first.title == second.title
    assert [b.narration_bn for b in first.beats] == [b.narration_bn for b in second.beats]


def test_different_ideas_produce_different_stories():
    a = compose(StoryRequest(idea="জমিদার আর কৃষক", genre="folk_comedy", target_minutes=4))
    b = compose(StoryRequest(idea="হারানো সোনার হার", genre="mystery", target_minutes=4))
    assert a.title != b.title
    assert a.genre != b.genre


@pytest.mark.parametrize("genre", ["folk_comedy", "moral", "adventure", "mystery", "fantasy", "horror"])
def test_all_genres_compose(genre: str):
    plan = compose(StoryRequest(idea="গল্প", genre=genre, target_minutes=3, num_characters=3))
    assert len(plan.beats) >= 5
    assert plan.moral


def test_story_engine_persists_structured_data(project: Project):
    req = StoryRequest(idea="বুদ্ধিমান ছেলে", genre="folk_comedy", target_minutes=4, num_characters=4)
    with get_session() as session:
        p = session.get(Project, project.id)
        story = story_engine.StoryEngine(session).generate(p, req)
        assert story.provider == "offline_composer"
        assert story.body_bn
        assert story.scene_outline and story.scene_outline[0]["narration_bn"]
        assert story.characters_json
        assert story.approval == "PENDING"

        from app.models import Character

        chars = session.exec(
            __import__("sqlmodel", fromlist=["select"]).select(Character).where(Character.project_id == p.id)
        ).all()
        assert len(chars) >= 3


def test_script_engine_produces_shots(with_script: str):
    with get_session() as session:
        script = script_engine.latest_script(session, with_script)
        assert script is not None
        doc = ScriptDoc.model_validate(script.content_json)

    assert len(doc.scenes) >= 5
    shots = doc.all_shots()
    assert len(shots) >= len(doc.scenes)
    for shot in shots:
        assert re.match(r"^SCENE_\d{3}_SHOT_\d{3}$", shot.shot_id)
        assert shot.duration_seconds >= 3.0
        assert shot.action
    assert doc.total_duration > 30
    # narration must actually be distributed, not dumped into one shot
    narrated = [s for s in shots if s.narration_bn]
    assert len(narrated) >= len(doc.scenes)


def test_prompts_cover_every_shot(with_script: str):
    with get_session() as session:
        project = session.get(Project, with_script)
        script = script_engine.latest_script(session, with_script)
        prompts = PromptEngine(session).generate_for_script(project, script, "flow")
        doc = ScriptDoc.model_validate(script.content_json)

    assert len(prompts) == len(doc.all_shots())
    sample = prompts[0]
    for section in ("SCENE ID", "VISUAL STYLE", "CHARACTER", "ENVIRONMENT", "ACTION", "CAMERA", "LIGHTING", "ANIMATION", "CONTINUITY"):
        assert section in sample.positive
    assert sample.negative
    # no reference images exist yet, so the prompt must say so honestly
    assert any("reference" in note for note in sample.validation_notes)


def test_prompt_builders_include_identity_and_negatives():
    plan = compose(StoryRequest(idea="গল্প", genre="folk_comedy", target_minutes=3, num_characters=3))
    from app.schemas import CharacterDoc

    from app.engines.offline_brain import plan_character_docs

    chars = [CharacterDoc.model_validate(c) for c in plan_character_docs(plan)]
    negative = build_negative(chars, "flow")
    assert "character redesign" in negative.lower()
    assert build_positive  # callable exists


def test_veo_prompt_is_compact():
    from app.schemas import Camera, CharacterDoc, EnvironmentDoc, ShotDoc

    plan = compose(StoryRequest(idea="গল্প", genre="mystery", target_minutes=3, num_characters=3))
    from app.engines.offline_brain import plan_character_docs

    chars = [CharacterDoc.model_validate(c) for c in plan_character_docs(plan)]
    env = EnvironmentDoc.model_validate(
        {"env_key": "ENV_BAZAAR", "name": "Village market", "description": "open air market", "props": ["pots"]}
    )
    shot = ShotDoc(
        shot_id="SCENE_001_SHOT_001",
        action="The hero steps through the market crowd.",
        characters=[chars[0].char_key],
        environment="ENV_BAZAAR",
        camera=Camera(shot="wide", movement="tracking"),
        duration_seconds=6,
    )
    flow = build_positive(shot, chars, env, {}, "flow")
    veo = build_positive(shot, chars, env, {}, "veo")
    assert len(veo) < len(flow)
    assert len(veo) < 1000
    assert "SCENE ID" not in veo  # compact form has no section headers
    assert "SCENE ID" in flow
