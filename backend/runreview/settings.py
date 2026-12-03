from dataclasses import dataclass
import os
from pathlib import Path

from .contracts import Registry, RuleSet


@dataclass(frozen=True)
class Settings:
    database_url: str
    config_dir: Path
    model_provider: str
    model_name: str
    model_base_url: str | None
    model_timeout: float
    lease_seconds: int
    workspace_root: Path | None = None
    embedding_model: str = "text-embedding-v4"

    @classmethod
    def from_env(cls):
        provider = os.getenv("RUNREVIEW_MODEL_PROVIDER", "fake")
        if provider not in {"off", "fake", "openai"}:
            raise ValueError("RUNREVIEW_MODEL_PROVIDER must be off, fake, or openai")
        return cls(
            database_url=os.getenv("DATABASE_URL", "postgresql+psycopg://runreview:runreview@127.0.0.1:5432/runreview"),
            config_dir=Path(os.getenv("RUNREVIEW_CONFIG_DIR", "config")),
            model_provider=provider, model_name=os.getenv("RUNREVIEW_MODEL", "fake-v1"),
            model_base_url=os.getenv("RUNREVIEW_MODEL_BASE_URL"),
            model_timeout=float(os.getenv("RUNREVIEW_MODEL_TIMEOUT", "25")),
            lease_seconds=max(2, int(os.getenv("RUNREVIEW_LEASE_SECONDS", "60"))),
            workspace_root=Path(root) if (root := os.getenv("RUNREVIEW_WORKSPACE_ROOT")) else None,
            embedding_model=os.getenv("RUNREVIEW_EMBEDDING_MODEL", "text-embedding-v4"),
        )

    def default_rules(self) -> RuleSet:
        return RuleSet.model_validate_json((self.config_dir / "default-rules.json").read_bytes())

    def registry(self) -> Registry:
        return Registry.model_validate_json((self.config_dir / "metrics-v1.json").read_bytes())

    def profile(self):
        return {
            "provider": self.model_provider, "model": self.model_name, "endpoint": self.model_base_url,
            "engine_version": "compare-v1", "prompt_version": "investigation-v3",
            "tool_version": "tools-v1", "template_version": "report-v2",
        }
