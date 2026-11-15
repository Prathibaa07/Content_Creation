"""Claude Skill: valid front matter, generated references in sync, self-contained ZIP."""

from __future__ import annotations

import re
import zipfile

import pytest

from content_campaign_agent.skill_builder import (
    SkillBuildError,
    build_skill,
    generate_references,
    validate_front_matter,
)


@pytest.fixture(scope="module")
def built(base_settings):
    return build_skill(base_settings)


def test_front_matter_is_valid(base_settings):
    text = (base_settings.project_root / "claude-skill" / "content-campaign" / "SKILL.md").read_text()
    meta = validate_front_matter(text)
    assert meta["name"] == "content-campaign" and len(meta["description"]) <= 1024


@pytest.mark.parametrize("bad", [
    "no front matter",
    "---\nname: Content Campaign\ndescription: x\n---\n",
    "---\nname: content-campaign\ndescription: \n---\n",
    "---\nname: content-campaign\ndescription: uses <tags>\n---\n",
    "---\nname: claude-helper\ndescription: x\n---\n",
])
def test_front_matter_validation_rejects(bad):
    with pytest.raises(SkillBuildError):
        validate_front_matter(bad)


def test_zip_is_self_contained(built):
    with zipfile.ZipFile(built) as zf:
        names = set(zf.namelist())
        skill = zf.read("content-campaign/SKILL.md").decode()
    assert all(n.startswith("content-campaign/") for n in names)
    for ref in set(re.findall(r"references/[a-z0-9-]+\.md", skill)):
        assert f"content-campaign/{ref}" in names, ref
    for required in ("setup", "brand-guidelines", "personas", "products", "campaign-workflow", "concept-generation",
                     "editorial-review", "tool-configuration", "example-scenarios"):
        assert f"content-campaign/references/{required}.md" in names


def test_generated_references_match_knowledge_base(built, base_settings):
    refs = base_settings.project_root / "claude-skill" / "content-campaign" / "references"
    for name, text in generate_references(base_settings).items():
        assert (refs / name).read_text() == text, f"{name} is stale; run python run.py build-skill"
    products = (refs / "products.md").read_text()
    assert "CLM-TRN-030" in products and "HARBOR20" not in products  # injection doc kept out of facts


def test_skill_enforces_checkpoints(base_settings):
    text = (base_settings.project_root / "claude-skill" / "content-campaign" / "SKILL.md").read_text()
    assert text.count("CHECKPOINT") >= 3 and "Then stop." in text
    assert "never publish" in text.lower() and "not durable" in text.lower()
