# Workflow: Content drafting (one asset at a time)

Goal: a finished, channel-native draft of ONE asset that follows the approved
outline, the persona, the brand voice and the claims register.

## Before writing

1. `get_channel_requirements` for this channel (sections, length, limits).
2. `get_persona` for the asset's persona.
3. `get_writing_style` and `get_brand_voice`.
4. `get_previous_content` for the channel (voice reference; don't copy).
5. `get_approved_product_claims` if you need wording or qualifiers.

## Write

- Follow the asset plan: purpose, key points, concepts, CTA.
- Open with something specific to this channel and persona — never the same
  opening as another asset in the campaign.
- Use the required `## ` sections for the channel. Blog: `# Title` plus at
  least three `## ` sections, useful before it's promotional. Instagram:
  `## Visual direction`, `## Caption`, `## Hashtags`. Facebook: `## Post`,
  `## Visual direction`. Short video: `## Hook`, `## Shot list` (with
  timings, 15–45 s total), `## On-screen text`, `## Voiceover`, `## Caption`.
  Email: `## Subject line options` (3 bullets), `## Preview text`,
  `## Body`, `## CTA`. LinkedIn: `## Post`.
- Every product statement must match an approved claim and its qualifier.
  List the claim IDs you used in `claim_ids`.
- Unknown launch date → "coming soon" or `[LAUNCH DATE]`, and list it in
  `open_questions`. No offers, no testimonials, no ratings.
- Stay within the channel's word range. At most one exclamation mark.

## Self-check

Run `check_draft` on your Markdown before submitting and fix what it finds.
It catches mechanical problems; you're responsible for voice and usefulness.
