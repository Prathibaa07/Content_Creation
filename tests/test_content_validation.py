"""Deterministic editorial checks: claims, numbers, structure, style, consistency, missing info."""

from __future__ import annotations

import pytest

from content_campaign_agent.content import outlining, strategy
from content_campaign_agent.content.reviewing import (
    claim_issues,
    consistency_issues,
    deterministic_checks,
    structure_issues,
    style_issues,
)


def cats(issues):
    return {i.category for i in issues}


@pytest.mark.parametrize("text,category", [
    ("It's 100% leakproof.", "unsupported_claim"),
    ("A spill-proof lid.", "unsupported_claim"),
    ("Comes with a lifetime warranty.", "unsupported_claim"),
    ("Keeps ice for 36 hours.", "unsupported_number"),
    ("Hot for up to 12 hours.", "unsupported_number"),
    ("Just $35.", "unsupported_number"),
    ("A 32 oz bottle.", "unsupported_number"),
    ("Backed by a 5-year warranty.", "unsupported_number"),
    ("Airline-approved.", "unsupported_claim"),
    ("BPA-free lid.", "unsupported_claim"),
    ("Eco-friendly steel.", "unsupported_claim"),
    ("Better than other bottles.", "unsupported_claim"),
    ("Independently lab tested.", "unsupported_claim"),
    ("Launching Nov 24th.", "unconfirmed_date"),
    ("Try the NS-FAKE-1 lid.", "unknown_product"),
])
def test_claim_checker_flags(text, category, sb):
    assert category in cats(claim_issues(text, sb.knowledge, ["NS-TRN-20"], launch_date_confirmed=False))


@pytest.mark.parametrize("text", [
    "Leak-resistant when the lid is locked.",
    "Cold for up to 24 hours and hot for up to 10 hours.",
    "20 oz (591 ml), 12.3 oz empty, 9.6 in tall, $38.",
    "In our internal testing it passed 200 cycles with cold water.",
    "A 24-month limited warranty.",
    "In our 2026 survey of 312 subscribers, 41% had a bottle leak in a bag.",
    "The 2.9 in (74 mm) base fits most car cup holders.",
    "A 45-minute commute and a 3-hour flight.",  # durations unrelated to temperature are fine
])
def test_approved_statements_pass(text, sb):
    serious = [i for i in claim_issues(text, sb.knowledge, ["NS-TRN-20"], launch_date_confirmed=False)
               if i.severity != "minor"]
    assert serious == []


def test_negated_restricted_term_is_only_minor(sb):
    issues = claim_issues("It's leak-resistant, not leakproof.", sb.knowledge, ["NS-TRN-20"],
                          launch_date_confirmed=False)
    assert [i.severity for i in issues] == ["minor"]


def test_mentioned_product_numbers_are_allowed(sb):
    text = "The Trailhead Bottle holds 24 oz and stays hot for up to 12 hours."
    assert not [i for i in claim_issues(text, sb.knowledge, ["NS-TRN-20"], launch_date_confirmed=False)
                if i.category == "unsupported_number"]


def test_unattributed_statistic(sb):
    assert "unattributed_statistic" in cats(claim_issues("41% of commuters get leaks.", sb.knowledge,
                                                         ["NS-TRN-20"], launch_date_confirmed=False))


def test_testimonial_detection(sb):
    text = '"This bottle saved my laptop on day one." — Jordan P.'
    assert "invented_testimonial" in cats(claim_issues(text, sb.knowledge, ["NS-TRN-20"], launch_date_confirmed=False))


def test_dates_allowed_once_launch_confirmed(sb):
    assert not claim_issues("Available Nov 24.", sb.knowledge, ["NS-TRN-20"], launch_date_confirmed=True)


def test_structure_rules_per_channel(sb):
    assert "structure" in cats(structure_issues("Just a caption.", "instagram", sb.knowledge))
    email = "## Subject line options\n\n- One\n\n## Preview text\n\nHi\n\n## Body\n\nText\n\n## CTA\n\nGo"
    assert any("subject-line" in i.description for i in structure_issues(email, "email", sb.knowledge))
    blog = "# T\n\n## A\n\ntext\n"
    found = structure_issues(blog, "blog", sb.knowledge)
    assert any("'## ' sections" in i.description for i in found) and "length" in cats(found)


def test_style_rules(sb):
    text = "Look no further! It's seamless! Wow! It is good. It is cheap. It is here."
    found = style_issues(text, "facebook", sb.knowledge)
    assert {"banned_phrase", "enthusiasm", "repetitive_openings"} <= cats(found)
    tags = " ".join(f"#tag{i}" for i in range(7))
    assert "hashtags" in cats(style_issues(tags, "instagram", sb.knowledge))


def test_placeholder_is_flagged_for_humans(sb):
    found = deterministic_checks("## Post\n\nComing [LAUNCH DATE].\n\n## Visual direction\n\nx", "facebook",
                                 sb.knowledge, ["NS-TRN-20"], asset_id="a", launch_date_confirmed=False)
    assert any(i.category == "placeholder" and i.severity == "minor" for i in found)


def test_cross_asset_identical_openings(sb):
    same = "Your bag deserves better than a soggy notebook today."
    issues = consistency_issues({"a": same + "\n\nMore.", "b": "## Caption\n\n" + same, "c": "Different start here."})
    assert [i.asset_id for i in issues] == ["b"]


def test_replay_drafts_pass_structure_rules(sb, replay):
    for name, channel in [("draft-blog-article", "blog"), ("draft-social-instagram", "instagram"),
                          ("draft-social-facebook", "facebook"), ("draft-social-short-video", "short_video"),
                          ("draft-email-announcement", "email")]:
        issues = structure_issues(replay(name)["content_markdown"], channel, sb.knowledge)
        assert not [i for i in issues if i.category != "placeholder"], (name, issues)


def test_deterministic_gaps_for_incomplete_product(sb):
    state = sb.store.create(sb.brief("tumbler-teaser.json"))
    gaps, notes = strategy.deterministic_gaps(sb.knowledge, state)
    items = " ".join(g.item for g in gaps)
    assert "insulation_performance" in items and "warranty_months" in items and "launch date" in items.lower()
    assert all(g.detected_by == "deterministic" for g in gaps)
    assert any("retail-partner-note" in n for n in notes)


def test_research_validator(sb, replay):
    state = sb.store.create(sb.brief())
    v = strategy.make_validator(sb.knowledge, state)
    assert v(replay("research")) == []
    bad = replay("research")
    bad["product_facts"][0]["claim_id"] = "CLM-TRN-030"
    bad["sources_consulted"].append("src/made-up")
    bad["audience_insights"] = [i for i in bad["audience_insights"] if i["persona_id"] == "commuter"]
    errors = v(bad)
    assert any("prohibited" in e for e in errors) and any("made-up" in e for e in errors)
    assert any("traveler" in e for e in errors)


def test_outline_validator_requires_exact_deliverables(sb, replay):
    state = sb.start()
    from content_campaign_agent.workflows import approvals
    approvals.select_concepts(sb.store, state, ["3", "5"], actor_name="t")
    v = outlining.make_validator(sb.knowledge, state)
    good = replay("outline-v1")
    assert v(good) == []
    missing = dict(good, assets=good["assets"][:-1])
    assert any("assets must be exactly" in e for e in v(missing))
    bad_claim = replay("outline-v1")
    bad_claim["assets"][0]["claim_ids"].append("CLM-TRN-036")
    assert any("CLM-TRN-036" in e for e in v(bad_claim))


def test_knowledge_base_is_consistent(sb):
    assert sb.knowledge.validate() == []
