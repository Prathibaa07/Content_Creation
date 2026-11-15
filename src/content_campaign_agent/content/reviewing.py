"""Editorial review: deterministic checks + LLM editorial judgment.

**Deterministic (Python)** — things with a right answer:

* prohibited / unverified claim language (from style-rules.json, mapped to claim IDs)
* numbers with units that don't match approved product facts ("48 hours", "$29")
* invented testimonials, ratings, offers, unconfirmed dates, unknown product IDs
* required sections, word count, hashtag / emoji / exclamation limits
* banned phrases, repetitive sentence openings, identical openings across assets

**LLM** — things that need judgment: tone, clarity, persona relevance,
channel fit, consistency with the selected concepts, generic language.

Neither can approve anything. The review informs the human; the human decides.
"""

from __future__ import annotations

import json
import re
from typing import Any

from ..agent import TaskSpec
from ..knowledge import Knowledge
from ..models import CampaignState, ReviewIssue
from .schema import ISSUE, arr, obj, s

NEGATION_RE = re.compile(r"\b(?:not|never|no|isn't|aren't|don't|doesn't|won't|without)\b[^.!?\n]{0,25}$", re.I)
HASHTAG_RE = re.compile(r"(?<![\w#&])#[A-Za-z][\w]*")
PRODUCT_ID_RE = re.compile(r"\bNS-[A-Z0-9]{2,}(?:-[A-Z0-9]+)*\b")
PLACEHOLDER_RE = re.compile(r"\[[A-Z][A-Z0-9 _/-]{2,40}\]")
TEMP_CONTEXT = re.compile(r"cold|hot|ice|iced|warm|insulat|temperature|cool|coffee|tea", re.I)


def _issue(severity: str, category: str, description: str, *, rule: str = "", fix: str = "", excerpt: str = "",
           asset_id: str = "") -> ReviewIssue:
    return ReviewIssue(asset_id=asset_id, severity=severity, category=category, description=description,  # type: ignore[arg-type]
                       rule_or_evidence=rule, proposed_fix=fix, excerpt=excerpt[:160], source="deterministic")


def _context(text: str, start: int, end: int, width: int = 60) -> str:
    return text[max(0, start - width):end + width]


# -------------------------------------------------------------- claims
def _number_checks(text: str, allowed: dict[str, set[float]]) -> list[ReviewIssue]:
    issues: list[ReviewIssue] = []

    def check(pattern: str, keys: list[str], label: str, *, context: re.Pattern[str] | None = None,
              flags: int = re.I) -> None:
        values = set().union(*(allowed.get(k, set()) for k in keys)) if keys else set()
        for m in re.finditer(pattern, text, flags):
            if context is not None and not context.search(_context(text, m.start(), m.end())):
                continue
            try:
                value = float(m.group(1).replace(",", ""))
            except (ValueError, IndexError):
                continue
            if value not in values:
                issues.append(_issue("critical", "unsupported_number",
                                     f"{label} '{m.group(0).strip()}' does not match any approved product fact.",
                                     rule="knowledge-base/products/product-catalog.json allowed_numbers",
                                     fix=f"Use an approved value ({', '.join(f'{v:g}' for v in sorted(values)) or 'none'}) "
                                         "or remove the number.", excerpt=_context(text, m.start(), m.end(), 30)))

    check(r"\b(\d+(?:\.\d+)?)\s?(?:-\s?)?(?:oz|ounces?|fl\.? oz)\b", ["capacity_oz", "weight_oz"], "Capacity/weight")
    check(r"\b(\d+(?:\.\d+)?)\s?(?:ml|milliliters?)\b", ["capacity_ml"], "Capacity")
    check(r"\b(\d+(?:\.\d+)?)\s?(?:g|grams)\b", ["weight_g"], "Weight")
    check(r"\b(\d+(?:\.\d+)?)[\s-]?(?:hours?|hrs?)\b", ["hours"], "Insulation time", context=TEMP_CONTEXT)
    check(r"\$\s?(\d+(?:\.\d{1,2})?)", ["price_usd"], "Price")
    check(r"\b(\d+)[\s-]?months?\b(?=[^.\n]{0,30}warrant)", ["warranty_months"], "Warranty")
    check(r"\b(\d+)[\s-]?years?\b(?=[^.\n]{0,30}warrant)", ["warranty_years"], "Warranty")
    check(r"\b(\d+(?:\.\d+)?)\s?%", ["percent"], "Percentage")
    check(r"\b(\d+(?:\.\d+)?)\s?(?:inches|inch|in\.)", ["inches"], "Dimension")
    check(r"\b(\d+\.\d+)\s?in\b", ["inches"], "Dimension")
    check(r"\b(\d+(?:\.\d+)?)\s?mm\b", ["mm"], "Dimension")
    check(r"\b(\d+)[\s-]?(?:cycles?|rounds?)\b", ["test_cycles"], "Test count")
    check(r"\b(\d[\d,]*)\s+(?:respondents|people surveyed|subscribers surveyed)\b", ["respondents"], "Survey size")

    for m in re.finditer(r"\b41\s?%", text):
        if not re.search(r"survey|respondent|subscriber", _context(text, m.start(), m.end(), 200), re.I):
            issues.append(_issue("major", "unattributed_statistic",
                                 "The 41% figure must be attributed to Northstar's subscriber survey (CLM-RES-001).",
                                 rule="CLM-RES-001", fix="Mention the 2026 subscriber survey and its 312 respondents.",
                                 excerpt=_context(text, m.start(), m.end(), 30)))
    return issues


def claim_issues(text: str, knowledge: Knowledge, product_ids: list[str], *,
                 launch_date_confirmed: bool) -> list[ReviewIssue]:
    """Claim-level checks that apply to any text (concept hooks, outlines, drafts)."""
    rules = knowledge.style_rules
    issues: list[ReviewIssue] = []
    for rule in rules.get("claim_patterns", []):
        for m in re.finditer(rule["pattern"], text, re.I):
            claim = knowledge.claims.get(rule["claim_id"], {})
            negated = bool(NEGATION_RE.search(text[max(0, m.start() - 40):m.start()]))
            if negated:
                issues.append(_issue("minor", "negated_restricted_term",
                                     f"Mentions '{m.group(0)}' in a negated way. Usually fine, but confirm the wording "
                                     "can't be misread as a claim.", rule=rule["claim_id"],
                                     excerpt=_context(text, m.start(), m.end(), 30)))
                continue
            severity = "critical" if claim.get("status") in ("prohibited", "needs_substantiation") else "major"
            issues.append(_issue(severity, "unsupported_claim", rule["message"], rule=rule["claim_id"],
                                 fix=claim.get("qualifier") or "Remove or rephrase using an approved claim.",
                                 excerpt=_context(text, m.start(), m.end(), 30)))
    # Products named in the text (e.g. a mention of the Trailhead Bottle) contribute their approved numbers too.
    mentioned = [pid for pid, p in knowledge.products.items() if p.get("short_name", "\0").lower() in text.lower()]
    issues += _number_checks(text, knowledge.allowed_numbers(list(dict.fromkeys([*product_ids, *mentioned]))))
    if re.search(rules.get("testimonial_pattern", r"$^"), text):
        m = re.search(rules["testimonial_pattern"], text)
        issues.append(_issue("critical", "invented_testimonial",
                             "Looks like a customer quote/testimonial. None are approved (CLM-TRN-035).",
                             rule="CLM-TRN-035", fix="Remove the quote.", excerpt=m.group(0) if m else ""))
    if not launch_date_confirmed:
        for m in re.finditer(rules.get("date_pattern", r"$^"), text, re.I):
            issues.append(_issue("major", "unconfirmed_date",
                                 f"Specific date '{m.group(0)}' but the launch date is not confirmed (CLM-TRN-022).",
                                 rule="CLM-TRN-022", fix="Use 'coming soon' or the placeholder [LAUNCH DATE].",
                                 excerpt=_context(text, m.start(), m.end(), 30)))
    for m in PRODUCT_ID_RE.finditer(text):
        if m.group(0) not in knowledge.products:
            issues.append(_issue("critical", "unknown_product", f"Unknown product identifier {m.group(0)}.",
                                 rule="product-catalog.json", fix="Use a real product ID or remove it."))
    return issues


# -------------------------------------------------------------- structure
def sections(markdown: str) -> dict[str, str]:
    out: dict[str, str] = {}
    current = None
    for line in markdown.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m and not line.startswith("###"):
            current = m.group(1).strip().lower()
            out[current] = ""
        elif current is not None:
            out[current] += line + "\n"
    return out


def _find_section(secs: dict[str, str], name: str) -> str | None:
    name = name.lower()
    return next((v for k, v in secs.items() if k.startswith(name)), None)


def word_count(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9][A-Za-z0-9'’-]*", text))


def _sentences(text: str) -> list[str]:
    plain = re.sub(r"^#+ .*$|^\s*[-*] |\*\*|__", "", text, flags=re.M)
    return [p.strip() for p in re.split(r"(?<=[.!?])\s+|\n{2,}", plain) if len(p.strip().split()) >= 3]


def style_issues(text: str, channel: str, knowledge: Knowledge) -> list[ReviewIssue]:
    rules = knowledge.style_rules
    spec = knowledge.channel(channel)
    issues: list[ReviewIssue] = []
    lower = text.lower()
    for banned in rules.get("banned_phrases", []):
        idx = lower.find(banned["phrase"])
        if idx >= 0:
            issues.append(_issue("major", "banned_phrase", f"Banned phrase '{banned['phrase']}': {banned['reason']}",
                                 rule="writing-style.md / style-rules.json", fix="Rewrite with a concrete detail.",
                                 excerpt=_context(text, idx, idx + len(banned["phrase"]), 30)))
    exclamations = text.count("!")
    if exclamations > spec.get("max_exclamations", 1):
        issues.append(_issue("minor", "enthusiasm", f"{exclamations} exclamation marks (max "
                             f"{spec.get('max_exclamations', 1)}).", rule="tone-of-voice.md: enthusiasm 3/10",
                             fix="Let the facts carry the energy."))
    emoji = len(re.findall(rules.get("emoji_pattern", r"$^"), text))
    if emoji > spec.get("max_emoji", 2):
        issues.append(_issue("minor", "emoji", f"{emoji} emoji (max {spec.get('max_emoji', 2)} for {channel}).",
                             rule="brand-guidelines.md: visual and format notes"))
    hashtags = HASHTAG_RE.findall(text)
    if len(hashtags) > spec.get("max_hashtags", 0):
        issues.append(_issue("minor", "hashtags", f"{len(hashtags)} hashtags (max {spec.get('max_hashtags', 0)} for "
                             f"{channel}).", rule="brand-guidelines.md: visual and format notes"))
    run_limit = rules.get("repeated_opening_run", 3)
    sentences = _sentences(text)
    run, prev = 1, None
    for sentence in sentences:
        first = sentence.split()[0].lower().strip("\"'“”")
        run = run + 1 if first == prev else 1
        prev = first
        if run == run_limit:
            issues.append(_issue("minor", "repetitive_openings", f"{run_limit} sentences in a row start with "
                                 f"'{first}'.", rule="writing-style.md §2", fix="Vary the sentence openings.",
                                 excerpt=sentence))
    return issues


def structure_issues(text: str, channel: str, knowledge: Knowledge) -> list[ReviewIssue]:
    spec = knowledge.channel(channel)
    issues: list[ReviewIssue] = []
    secs = sections(text)
    for required in spec.get("required_sections", []):
        if _find_section(secs, required) is None:
            issues.append(_issue("major", "structure", f"Missing required section '## {required}' for {channel}.",
                                 rule="knowledge-base/channels.json", fix=f"Add a '## {required}' section."))
    if spec.get("requires_h1") and not re.search(r"^# \S", text, re.M):
        issues.append(_issue("major", "structure", "Blog article needs an H1 title ('# Title').",
                             rule="knowledge-base/channels.json"))
    min_h2 = spec.get("min_h2_sections", 0)
    if min_h2 and len(secs) < min_h2:
        issues.append(_issue("major", "structure", f"Needs at least {min_h2} '## ' sections (found {len(secs)}).",
                             rule="knowledge-base/channels.json"))
    low, high = spec.get("word_range", [0, 10**6])
    words = word_count(text)
    if not low <= words <= high:
        far = words < low * 0.85 or words > high * 1.15
        issues.append(_issue("major" if far else "minor", "length", f"{words} words; {channel} target is "
                             f"{low}-{high}.", rule="knowledge-base/channels.json",
                             fix="Tighten." if words > high else "Develop the key points further."))
    if channel == "email":
        subjects = _find_section(secs, "subject line options") or ""
        count = len([ln for ln in subjects.splitlines() if re.match(r"^\s*(?:[-*]|\d+[.)])\s+\S", ln)])
        if count < spec.get("min_subject_lines", 3):
            issues.append(_issue("major", "structure", f"Email needs at least {spec.get('min_subject_lines', 3)} "
                                 f"subject-line options (found {count}).", rule="knowledge-base/channels.json"))
        if re.search(knowledge.style_rules.get("emoji_pattern", r"$^"), subjects):
            issues.append(_issue("minor", "emoji", "No emoji in email subject lines.", rule="brand-guidelines.md"))
        preview = (_find_section(secs, "preview text") or "").strip()
        if len(preview) > spec.get("max_preview_chars", 90):
            issues.append(_issue("minor", "length", f"Preview text is {len(preview)} characters (max "
                                 f"{spec.get('max_preview_chars', 90)}).", rule="knowledge-base/channels.json"))
    if channel == "instagram":
        caption = _find_section(secs, "caption") or ""
        if len(caption) > spec.get("max_caption_chars", 2200):
            issues.append(_issue("major", "length", "Instagram caption exceeds 2,200 characters.",
                                 rule="knowledge-base/channels.json"))
    for m in PLACEHOLDER_RE.finditer(text):
        issues.append(_issue("minor", "placeholder", f"Placeholder {m.group(0)} must be filled in by a human before "
                             "publishing.", rule="CLM-TRN-022" if "DATE" in m.group(0) else "",
                             excerpt=m.group(0)))
    return issues


def deterministic_checks(text: str, channel: str, knowledge: Knowledge, product_ids: list[str], *, asset_id: str,
                         launch_date_confirmed: bool) -> list[ReviewIssue]:
    issues = [*claim_issues(text, knowledge, product_ids, launch_date_confirmed=launch_date_confirmed),
              *structure_issues(text, channel, knowledge), *style_issues(text, channel, knowledge)]
    for issue in issues:
        issue.asset_id = asset_id
    return issues


def first_sentence(text: str) -> str:
    sentences = _sentences(re.sub(r"^#+ .*$", "", text, flags=re.M))
    for sentence in sentences:
        if not sentence.lower().startswith(("visual", "hook", "subject")):
            return re.sub(r"\W+", " ", sentence.lower()).strip()
    return ""


def consistency_issues(texts: dict[str, str]) -> list[ReviewIssue]:
    """Cross-asset checks: the same opening sentence pasted into several channels."""
    issues: list[ReviewIssue] = []
    openings: dict[str, list[str]] = {}
    for asset_id, text in texts.items():
        opening = first_sentence(text)
        if opening:
            openings.setdefault(opening, []).append(asset_id)
    for opening, ids in openings.items():
        if len(ids) > 1:
            for asset_id in ids[1:]:
                issues.append(_issue("major", "consistency", f"Same opening sentence as {ids[0]}. Adapt each channel.",
                                     rule="writing-style.md §9", fix="Write a channel-specific opening.",
                                     excerpt=opening, asset_id=asset_id))
    return issues


# ------------------------------------------------------------- LLM review
SUBMIT = obj({
    "summary": s("2-4 sentences on the campaign as a whole"),
    "asset_reviews": arr(obj({
        "asset_id": s(),
        "overall_assessment": s("2-3 sentences, specific"),
        "strengths": arr(s()),
        "issues": arr(ISSUE),
    })),
    "campaign_issues": arr(ISSUE, "Cross-asset issues: inconsistent message, repeated hooks/CTAs, gaps"),
})


def build_review_task(knowledge: Knowledge, state: CampaignState, texts: dict[str, str],
                      deterministic: dict[str, list[ReviewIssue]], other_texts: dict[str, str]) -> TaskSpec:
    outline = state.approved_outline
    plans = {a.asset_id: a.model_dump() for a in outline.assets} if outline else {}
    blocks = []
    for asset_id, text in texts.items():
        found = [f"{i.severity}: {i.description}" for i in deterministic.get(asset_id, [])]
        blocks.append(f"=== ASSET {asset_id} (channel: {state.assets[asset_id].channel}) ===\nPlan: "
                      f"{json.dumps(plans.get(asset_id, {}))}\nDeterministic checker already found: "
                      f"{json.dumps(found)}\n--- content ---\n{text}\n")
    context = "\n".join(f"- {aid}: {first_sentence(t)[:140]}" for aid, t in other_texts.items())
    message = (
        "TASK: Editorial review. You are the editor, not the writer, and you cannot approve anything.\n\n"
        f"Selected concepts (human choice): {json.dumps([c.model_dump() for c in state.selected_concepts])}\n\n"
        f"Core message: {outline.core_message if outline else ''}\n\n"
        f"Assets to review:\n\n{''.join(blocks)}\n"
        f"Opening lines of the other campaign assets (for consistency):\n{context or '- none'}\n\n"
        "Check each asset against brand guidelines, writing style, the target persona, approved claims, the channel "
        "requirements and the selected concepts. Use tools to look anything up. Don't repeat the deterministic "
        "findings; add what needs judgment. Be specific and quote the problem text. Call submit_review."
    )
    expected = set(texts)

    def validate(sub: dict[str, Any]) -> list[str]:
        got = [r.get("asset_id") for r in sub.get("asset_reviews", [])]
        errors = []
        if set(got) != expected or len(got) != len(expected):
            errors.append(f"Review exactly these assets once each: {sorted(expected)} (got {got}).")
        return errors

    replay_key = "review-" + "-".join(sorted(texts)) if len(texts) < len(state.assets) else "review-all"
    return TaskSpec(name="editorial_review", workflows=["editorial-review.md", "final-approval.md"], message=message,
                    submit_name="submit_review", submit_description="Submit the structured editorial review.",
                    submit_parameters=SUBMIT, replay_key=replay_key, validate=validate)


def llm_issues_from(sub: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], list[ReviewIssue]]:
    per_asset: dict[str, dict[str, Any]] = {}
    for review in sub.get("asset_reviews", []):
        issues = [ReviewIssue(asset_id=review["asset_id"], source="llm", **i) for i in review.get("issues", [])]
        per_asset[review["asset_id"]] = {"assessment": review.get("overall_assessment", ""),
                                         "strengths": review.get("strengths", []), "issues": issues}
    campaign = [ReviewIssue(asset_id="campaign", source="llm", **i) for i in sub.get("campaign_issues", [])]
    return per_asset, campaign
