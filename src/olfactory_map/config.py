"""Runtime configuration, read from ``OLFACTORY_MAP_*`` environment variables."""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings.

    Every field can be overridden with an ``OLFACTORY_MAP_`` prefixed environment
    variable (or a ``.env`` file), e.g. ``OLFACTORY_MAP_DATABASE_URL``.
    """

    model_config = SettingsConfigDict(
        env_prefix="OLFACTORY_MAP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "sqlite+pysqlite:///./olfactory_map.db"
    api_prefix: str = "/api/v1"
    seed_vocab_on_startup: bool = True
    # Where the "纠错" link on a molecule page sends the reader. Points at this
    # project's issue form; override it if you run a fork or a private tracker.
    issue_url: str = "https://github.com/JinniSense/olfactory-map/issues/new"
    # The address this site is published at, when it is not the one being served
    # (the static build has no idea what host it will live under). Used in the
    # issue text so a report names a URL the maintainer can open.
    site_url: str = ""
    # Measured ligand coordinates pulled from the PDB by `pdb-structures`, one SDF per
    # molecule plus INDEX.csv. Empty means "do not offer the second 3D view".
    experimental_dir: str = "data/experimental"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings singleton."""
    return Settings()
