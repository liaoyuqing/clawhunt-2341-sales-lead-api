"""Runtime settings, read only from environment variables."""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    recycle_window_days: int = 7
    recycle_soon_days: int = 2

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            recycle_window_days=int(os.environ.get("RECYCLE_WINDOW_DAYS", "7")),
            recycle_soon_days=int(os.environ.get("RECYCLE_SOON_DAYS", "2")),
        )


SETTINGS = Settings.from_env()
