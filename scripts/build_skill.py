#!/usr/bin/env python3
"""Build claude-skill/content-campaign-skill.zip (same as `python run.py build-skill`).

Validates SKILL.md front matter, regenerates the shared reference files from the
authoritative knowledge base and agent workflows, and zips the Skill folder.
Logic: src/content_campaign_agent/skill_builder.py.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from content_campaign_agent.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(["build-skill"]))
