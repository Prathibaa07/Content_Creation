# Setup

## Install

1. Get `content-campaign-skill.zip` (built with `python run.py build-skill`
   in the repository, or downloaded from the repository's releases if
   provided).
2. In Claude, open **Settings → Capabilities → Skills** (named "Customize →
   Skills" in some versions) and upload the ZIP. Skills require a plan and
   workspace where Skills and code execution are enabled; an organization
   admin may need to allow custom Skills.
3. Make sure the skill is toggled on.
4. Start a new chat and try: *"Use the content campaign skill to plan the
   Northstar Transit Bottle launch: a blog article, three social posts and an
   email for commuters and travelers."*

Claude Code: copy the `content-campaign/` folder into `~/.claude/skills/`
(personal) or `.claude/skills/` in a project.

## What's in the ZIP

```
content-campaign/
├── SKILL.md                         the workflow and checkpoints
└── references/
    ├── setup.md                     this file
    ├── campaign-workflow.md         stages, state block, saving work
    ├── concept-generation.md        how to produce 10 distinct concepts   (generated)
    ├── editorial-review.md          review checklist + channel formats    (generated)
    ├── brand-guidelines.md          Northstar brand, voice, style rules  (generated)
    ├── personas.md                  Northstar personas                    (generated)
    ├── products.md                  Northstar products, claims, evidence  (generated)
    ├── tool-configuration.md        optional connectors
    └── example-scenarios.md         ready-to-use briefs and test prompts
```

"Generated" files are built from the Python project's authoritative
knowledge base by `scripts/build_skill.py`, so the Skill and the Python agent
never disagree about a product fact.

## Use your own business (Mode B)

Upload or paste, at minimum:

1. **Approved product facts / claims** — the most important input. A simple
   table of claim, status (approved / needs substantiation / prohibited) and
   qualifier works. Use `references/products.md` as a template.
2. **Brand guidelines and voice** — `references/brand-guidelines.md` is a template.
3. **Personas** — needs and situations, objections, messaging to avoid.
4. **A brief** — objective, products, personas, deliverables/channels, CTA,
   constraints (template in `references/example-scenarios.md`).
5. Optional: past content with notes on what worked.

To make your version permanent, replace the three generated reference files
with your own (or edit the repository's `knowledge-base/` and rebuild).

## Limitations

- No durable memory between conversations unless you save files or use a
  connected tool; see `campaign-workflow.md`.
- No automatic access to Google Drive/Docs or anything else. Connectors are
  separate and must be enabled by you.
- Claude can't verify facts outside the materials you provide. Unverified
  claims are flagged, not fixed.
- Nothing is published, sent or scheduled by this skill.
