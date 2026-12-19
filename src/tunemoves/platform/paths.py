"""Per-user paths; source checkouts and installed packages stay read-only."""
from __future__ import annotations

import os
from pathlib import Path

from platformdirs import user_cache_path, user_config_path, user_data_path


def data_directory() -> Path:
    explicit = os.environ.get("TUNEMOVES_DATA_DIR")
    return Path(explicit).expanduser().absolute() if explicit else user_data_path("TuneMoves", "DanceFlow")


def cache_directory() -> Path:
    explicit = os.environ.get("TUNEMOVES_CACHE_DIR")
    return Path(explicit).expanduser().absolute() if explicit else user_cache_path("TuneMoves", "DanceFlow")


def config_directory() -> Path:
    return user_config_path("TuneMoves", "DanceFlow")
