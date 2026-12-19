"""Read-only capability diagnostics. No provider calls, downloads or device opens."""
from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import os
import platform
import shutil
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .platform.paths import cache_directory, data_directory


def package_version(distribution: str) -> str | None:
    try:
        return importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:
        return None


def report() -> dict[str, Any]:
    assets = Path(__file__).with_name("web") / "index.html"
    provenance = assets.with_name("timeline-provenance.json")
    timeline = json.loads(provenance.read_text(encoding="utf-8")) if provenance.is_file() else {}
    return {
        "application": "TuneMoves", "version": __version__, "stage": "midi-production-alpha",
        "python": platform.python_version(), "python_executable": sys.executable,
        "platform": platform.platform(),
        "data_directory": str(data_directory()), "cache_directory": str(cache_directory()),
        "dependencies": {name: package_version(name) for name in (
            "mido", "platformdirs", "FlowProviders", "PySide6", "python-rtmidi")},
        "timeline_bundle": assets.is_file(),
        "timeline_package": f"react-timeline-sequence@{timeline.get('source_version', 'unknown')}",
        "timeline_source_commit": timeline.get("commit"),
        "fluidsynth": os.environ.get("FLUIDSYNTH_EXE") or shutil.which("fluidsynth"),
        "stemlab_python": os.environ.get("STEMLAB_PYTHON"),
        "stemlab_cli": shutil.which("stemlab"),
        "rtmidi_available": importlib.util.find_spec("rtmidi") is not None,
        "boundaries": {"hosted_services": "FlowProviders", "music_analysis": "Stemlab",
                       "timeline": "react-timeline-sequence"},
    }
