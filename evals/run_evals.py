#!/usr/bin/env python3
"""Run the evaluation suite (same as `python run.py eval`).

    python evals/run_evals.py            # 17 deterministic cases, offline, no API key
    python evals/run_evals.py --llm      # + model-judged cases (needs OPENAI_API_KEY; costs tokens)
    python evals/run_evals.py --only T11,T13

Cases are defined in evals/test-cases.json; implementations live in
src/content_campaign_agent/evaluation.py.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from content_campaign_agent.evaluation import main  # noqa: E402

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--llm", action="store_true")
    parser.add_argument("--only")
    args = parser.parse_args()
    sys.exit(main(llm=args.llm, only=args.only))
