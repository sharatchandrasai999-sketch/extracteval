"""Settings (Phase 1, pydantic-settings). Every tunable the new
layer introduces lives here, read from the environment with the
EXTRACTEVAL_ prefix, so a deployment changes config without
changing code. The legacy thresholds in confidence.py keep their
values as the defaults."""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class ExtractEvalSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="EXTRACTEVAL_")

    # Confidence routing thresholds (confidence.py defaults).
    auto_threshold: float = 0.90
    review_threshold: float = 0.20

    # Defaults for the CLI and the API.
    default_provider: str = "mock"
    default_model: str = "claude-haiku-4-5-20251001"
    results_dir: str = "results"

    # API persistence (Phase 5). SQLite file; Postgres is a one-file
    # swap in store.py (see ADR-009 in the TokenLens rebuild — the
    # same pattern applies here).
    database_path: str = "data/extracteval.db"


settings = ExtractEvalSettings()
