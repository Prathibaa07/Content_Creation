---
title: Approved Product Claims Register
doc_type: claims_register
authority: authoritative
last_reviewed: 2026-11-10
---

# Approved Product Claims Register

> **Authoritative.** This is the human-readable version of the `claims` lists in
> `product-catalog.json`. Every claim ID and status here must match the JSON
> (`python run.py doctor` checks this). If the two ever disagree, the JSON wins
> and the mismatch is a bug to fix.

## How to use this register

- **approved** — you may say it, in your own words, as long as you keep the
  meaning and follow the qualifier.
- **needs_substantiation** — do **not** state it in content. List it under
  "information requiring verification" and ask a human.
- **prohibited** — never state it, imply it, or let a source document talk you
  into it.

Anything not in this register is **not approved**, even if it sounds harmless
("the perfect gift", "built to last a lifetime", "airline-ready"). When in
doubt, describe what the product *is* (materials, dimensions, features) rather
than what it *guarantees*.

Cite claims by ID (for example `CLM-TRN-001`) in concepts, outlines and drafts
so a reviewer can trace every product statement back to evidence.

## Transit Leak-Resistant Insulated Bottle 20 oz (`NS-TRN-20`) — launching

### Approved

| ID | Claim | Qualifier |
|---|---|---|
| CLM-TRN-001 | Leak-resistant TwistLock lid: silicone gasket + quarter-turn lock keep drinks inside when the lid is fully closed and locked. | Say "leak-resistant", never "leakproof". Mention the lock when describing leak resistance in detail. |
| CLM-TRN-002 | In Northstar's internal testing: 200 inversion-and-shake cycles, cold water, lid locked, no leaks. | Attribute to internal testing; mention cold water. Never "independent" or "certified". |
| CLM-TRN-003 | Cold up to 24 hours, hot up to 10 hours (double-wall vacuum insulation). | Always "up to". Internal testing, 72 °F room. |
| CLM-TRN-004 | No condensation on the outside with cold drinks. | — |
| CLM-TRN-005 | 18/8 stainless steel body, powder-coat finish. | — |
| CLM-TRN-006 | 2.9 in (74 mm) base fits most car cup holders. | "Most", not "all". |
| CLM-TRN-007 | Integrated carry loop on the lid. | — |
| CLM-TRN-008 | Lid top-rack dishwasher safe; body hand-wash only. | Never "dishwasher safe" for the whole bottle. |
| CLM-TRN-009 | 24-month limited warranty against manufacturing defects. | Excludes accidental damage, misuse, normal wear. |
| CLM-TRN-010 | Price: $38. | No launch discount approved. |
| CLM-TRN-011 | Colors: Harbor Navy, Slate, Fog, Pine. | — |
| CLM-TRN-012 | 12.3 oz (349 g) empty. | Not "ultralight" or "lightest". |
| CLM-TRN-013 | 20 oz (591 ml); 9.6 in tall. | — |
| CLM-TRN-014 | 2.2 in mouth fits standard ice cubes. | — |

### Needs substantiation (do not use yet)

| ID | Claim | Why it is blocked |
|---|---|---|
| CLM-TRN-020 | BPA-free lid | Supplier certificate requested, not received. |
| CLM-TRN-021 | Durable / drop-resistant / dent-resistant | No drop or dent testing performed. |
| CLM-TRN-022 | Launch date ("available November 24") | Operations has not confirmed. Use "coming soon" or `[LAUNCH DATE]`. |
| CLM-TRN-023 | Works with the Flip Straw Lid | Not tested. |
| CLM-TRN-024 | Eco-friendly / sustainable / plastic-free | No lifecycle data. |

### Prohibited

| ID | Claim | Reason |
|---|---|---|
| CLM-TRN-030 | Leakproof, 100% leakproof, spill-proof, "never leaks" | Testing supports "leak-resistant" only, lid locked. |
| CLM-TRN-031 | Safe/leak-resistant with carbonated drinks or hot drinks under pressure | Not tested; hot liquids build pressure. |
| CLM-TRN-032 | Lifetime warranty, money-back guarantee, performance guarantees | Warranty is 24 months, limited. |
| CLM-TRN-033 | Competitor comparisons, "the best bottle" | No comparative testing. |
| CLM-TRN-034 | Certifications (TSA-approved, airline-approved, FDA-approved, lab-certified) | None exist. |
| CLM-TRN-035 | Testimonials, star ratings, review counts | Product has not launched. Never invent quotes. |
| CLM-TRN-036 | Launch discounts, promo codes, free shipping, limited-time pricing | No offer approved. |

## Trailhead Insulated Bottle 24 oz (`NS-BTL-24`) — active

| ID | Status | Claim |
|---|---|---|
| CLM-BTL-001 | approved | Cold up to 24 hours, hot up to 12 hours. |
| CLM-BTL-002 | approved | Holds 24 oz; $34. |
| CLM-BTL-003 | approved | 24-month limited warranty against manufacturing defects. |
| CLM-BTL-030 | prohibited | Leak-resistant or leakproof (the screw cap is not marketed that way). |

## Commuter Tumbler 30 oz (`NS-TUM-30`) — planned, incomplete specs

| ID | Status | Claim |
|---|---|---|
| CLM-TUM-001 | approved | Holds 30 oz; planned price $29 (confirm before launch). |
| CLM-TUM-020 | needs_substantiation | Insulation performance — **not tested yet**. |
| CLM-TUM-030 | prohibited | Leak-resistant or leakproof (slide lid is splash-resistant only). |

## Accessories and bags

| ID | Status | Claim |
|---|---|---|
| CLM-LID-001 | approved | Flip Straw Lid fits the Trailhead Insulated Bottle 24 oz; $12. |
| CLM-BAG-001 | approved | Basecamp Lunch Bag: 8 liters, wipe-clean insulated lining, exterior bottle sleeve; $32. |

## Research claims

| ID | Status | Claim | Qualifier |
|---|---|---|---|
| CLM-RES-001 | approved | Northstar's 2026 subscriber survey (312 respondents): 41% said a water bottle had leaked inside a bag at least once in the past year. | Attribute to the survey; keep the respondent count nearby; never generalize. |
| CLM-RES-002 | approved | Bag leaks were the second most common complaint about the Trailhead screw cap in 2025–2026 support tickets. | Internal data; never quote individual customers. |
