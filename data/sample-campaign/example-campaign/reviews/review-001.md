# Editorial review R001

_Round 1 · 2026-11-15T23:16:58+00:00 · trace editorial-review-20261115T231658-2bfc71_

A coherent campaign: every asset expresses the bag-leak problem (B1-C03) and the blog and video carry the day-in-the-life structure (B1-C05). Openings are channel-specific and claims stay within the register. The Facebook post has a factual error on insulation hours (flagged by the checker). The Instagram caption's last paragraph tips into sales language. The email needs a confirmed launch date before it can go out.

## blog-article (v1) — no blocking issues

Useful before it's promotional: the timestamped day and the three packing habits give commuters something to keep even if they never buy. The product section is honest about the lock and about hot drinks.

**Strengths**

- Specific, story-led opening
- Attributed survey statistic
- Honest limits ('lock the lid every time', 'open hot drinks slowly')

| Severity | Source | Category | Issue | Rule / evidence | Proposed fix |
|---|---|---|---|---|---|
| minor | llm | persona_fit | The brief targets travelers too, but the blog is commuter-only. | Outline: blog persona is commuter (approved) | Optional: one sentence noting the same habits apply to a carry-on. |

## social-instagram (v1) — no blocking issues

Strong, recognizable hook and a clean visual idea. The third paragraph switches from showing to selling and reads like a generic ad.

**Strengths**

- Hook is specific and wry
- Visual direction is concrete

| Severity | Source | Category | Issue | Rule / evidence | Proposed fix |
|---|---|---|---|---|---|
| minor | llm | brand_voice | 'The bottle your bag has been waiting for' and 'Get on the launch list now so you don't miss it' are generic launch phrasing with invented urgency. | messaging-guidelines.md: never invent urgency; writing-style.md §1 | Replace with something useful (a packing tip) and keep the CTA to the link in bio. |

## social-facebook (v1) — ⚠ needs human attention

Good conversational format with a real question and an attributed statistic, but the insulation number is wrong.

**Strengths**

- Question invites replies
- Speaks to both commuters and travelers

| Severity | Source | Category | Issue | Rule / evidence | Proposed fix |
|---|---|---|---|---|---|
| critical | deterministic | unsupported_number | Insulation time '48 hours' does not match any approved product fact. | knowledge-base/products/product-catalog.json allowed_numbers | Use an approved value (10, 24) or remove the number. |

## social-short-video (v1) — no blocking issues

The upside-down bag is a strong three-second hook and fixes the slow-opening problem from past video. On-screen text carries the internal-testing qualifier.

**Strengths**

- Action in the first three seconds
- Qualifier on screen

| Severity | Source | Category | Issue | Rule / evidence | Proposed fix |
|---|---|---|---|---|---|
| minor | llm | channel_fit | On-screen text at 0:21 is long for a 4-second card. | channels.json short_video guidance | Split into two cards or shorten to 'Leak-resistant when locked · internal testing, cold water'. |

## email-announcement (v1) — ⚠ needs human attention

Clear, scannable and faithful to the previous email's 'one product, one problem, one CTA' lesson. Price is stated plainly.

**Strengths**

- Three distinct subject lines
- Bullets map one-to-one to approved claims

| Severity | Source | Category | Issue | Rule / evidence | Proposed fix |
|---|---|---|---|---|---|
| minor | deterministic | placeholder | Placeholder [LAUNCH DATE] must be filled in by a human before publishing. | CLM-TRN-022 |  |
| minor | llm | verification | Contains [LAUNCH DATE]; cannot be sent until Operations confirms the date. | CLM-TRN-022 | Fill in after confirmation, or replace with 'coming soon' if sending earlier. |

## Campaign-level issues

- **minor** consistency: Three assets reuse the 'Laptop, charger, lunch, bottle' line (Instagram hook, email opening, blog theme).
