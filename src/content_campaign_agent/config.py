"""Configuration from environment variables (and an optional `.env` file).

Every setting has a safe default, so offline commands (`doctor`, `list`,
`status`, `eval`, `build-skill`, the offline replay demo and the unit tests)
work without credentials. Only model-backed stages need `OPENAI_API_KEY`.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_MODEL = "gpt-5.4-mini"


class MissingCredentialsError(RuntimeError):
    """Raised when a model-backed command runs without OPENAI_API_KEY."""


def find_project_root() -> Path:
    """Locate the repository root (the folder containing `knowledge-base/` and `agent/`)."""
    override = os.environ.get("CAMPAIGN_AGENT_PROJECT_ROOT")
    if override:
        return Path(override).expanduser().resolve()
    here = Path(__file__).resolve()
    for candidate in [*here.parents, Path.cwd()]:
        if (candidate / "knowledge-base").is_dir() and (candidate / "agent").is_dir():
            return candidate
    raise RuntimeError(
        "Could not find the project root (a folder containing 'knowledge-base/' and 'agent/'). "
        "Run commands from the repository folder or set CAMPAIGN_AGENT_PROJECT_ROOT."
    )


def _load_dotenv(root: Path) -> None:
    env_file = root / ".env"
    if not env_file.exists():
        return
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover - declared dependency
        return
    load_dotenv(env_file, override=False)


def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"Environment variable {name} must be an integer, got {raw!r}") from exc


@dataclass
class Settings:
    project_root: Path
    openai_api_key: str | None = field(default=None, repr=False)
    openai_model: str = DEFAULT_MODEL
    openai_reasoning_effort: str | None = "low"
    max_output_tokens: int = 16000
    max_iterations: int = 10          # model turns per task
    max_tool_calls: int = 20          # tool executions per task
    max_submission_retries: int = 2   # invalid structured output -> feedback -> retry
    max_auto_revisions: int = 1       # writer/reviewer loop bound per asset per review round
    campaign_token_budget: int = 1_500_000  # stop LLM stages once a campaign has used this many tokens
    campaigns_dir_override: Path | None = None
    google_access_token: str | None = field(default=None, repr=False)
    google_drive_folder_id: str | None = None

    # ------------------------------------------------------------- paths
    @property
    def agent_dir(self) -> Path:
        return self.project_root / "agent"

    @property
    def workflows_dir(self) -> Path:
        return self.agent_dir / "workflows"

    @property
    def knowledge_dir(self) -> Path:
        return self.project_root / "knowledge-base"

    @property
    def data_dir(self) -> Path:
        return self.project_root / "data"

    @property
    def source_documents_dir(self) -> Path:
        return self.data_dir / "source-documents"

    @property
    def briefs_dir(self) -> Path:
        return self.data_dir / "campaign-briefs"

    @property
    def replay_dir(self) -> Path:
        return self.data_dir / "sample-campaign" / "replay"

    @property
    def campaigns_dir(self) -> Path:
        return self.campaigns_dir_override or (self.project_root / "campaigns")

    @property
    def logs_dir(self) -> Path:
        return self.project_root / "logs"

    @property
    def catalog_path(self) -> Path:
        return self.knowledge_dir / "products" / "product-catalog.json"

    @property
    def style_rules_path(self) -> Path:
        return self.knowledge_dir / "brand" / "style-rules.json"

    @property
    def channels_path(self) -> Path:
        return self.knowledge_dir / "channels.json"

    # ------------------------------------------------------------ loading
    @classmethod
    def from_env(cls, project_root: Path | None = None) -> Settings:
        root = project_root or find_project_root()
        _load_dotenv(root)
        env = os.environ
        effort = env.get("OPENAI_REASONING_EFFORT", "low").strip().lower()
        campaigns = env.get("CAMPAIGNS_DIR", "").strip()
        campaigns_path = None
        if campaigns:
            campaigns_path = Path(campaigns).expanduser()
            if not campaigns_path.is_absolute():
                campaigns_path = root / campaigns_path
        return cls(
            project_root=root,
            openai_api_key=env.get("OPENAI_API_KEY") or None,
            openai_model=env.get("OPENAI_MODEL", "").strip() or DEFAULT_MODEL,
            openai_reasoning_effort=None if effort in {"", "none", "off"} else effort,
            max_output_tokens=_int_env("OPENAI_MAX_OUTPUT_TOKENS", 16000),
            max_iterations=_int_env("AGENT_MAX_ITERATIONS", 10),
            max_tool_calls=_int_env("AGENT_MAX_TOOL_CALLS", 20),
            max_submission_retries=_int_env("AGENT_MAX_SUBMISSION_RETRIES", 2),
            max_auto_revisions=_int_env("MAX_AUTO_REVISIONS", 1),
            campaign_token_budget=_int_env("CAMPAIGN_TOKEN_BUDGET", 1_500_000),
            campaigns_dir_override=campaigns_path,
            google_access_token=env.get("GOOGLE_ACCESS_TOKEN") or None,
            google_drive_folder_id=env.get("GOOGLE_DRIVE_FOLDER_ID") or None,
        )

    def require_openai_key(self) -> str:
        if not self.openai_api_key:
            raise MissingCredentialsError(
                "OPENAI_API_KEY is not set. Copy .env.example to .env and add your key, "
                "or add --offline-replay to walk through the workflow with recorded sample outputs."
            )
        return self.openai_api_key
