"""Runtime settings, read only from environment variables."""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    recycle_window_days: int = 7
    recycle_soon_days: int = 2
    owner_filter_forbidden_mode: str = "403"

    @classmethod
    def from_env(cls) -> "Settings":
        mode = os.environ.get("OWNER_FILTER_FORBIDDEN_MODE", "403")
        if mode not in {"403", "empty"}:
            raise ValueError("OWNER_FILTER_FORBIDDEN_MODE 只能是 403 或 empty")
        return cls(
            recycle_window_days=int(os.environ.get("RECYCLE_WINDOW_DAYS", "7")),
            recycle_soon_days=int(os.environ.get("RECYCLE_SOON_DAYS", "2")),
            owner_filter_forbidden_mode=mode,
        )


SETTINGS = Settings.from_env()
