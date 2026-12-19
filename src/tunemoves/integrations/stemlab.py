"""Analysis commands for an existing, separately managed Stemlab environment."""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class StemlabBridge:
    """Build the real Stemlab 1.18.1 CLI contract without copying its algorithms.

    Commands are reviewable argv vectors. Execution/model provisioning is an
    explicit later worker step; listing a command does not start analysis.
    A Python 3.11 Stemlab worker can coexist with this Python 3.12+ application.
    """

    python: Path | None = None

    def executable(self) -> list[str]:
        selected = self.python or (Path(os.environ["STEMLAB_PYTHON"])
                                   if os.environ.get("STEMLAB_PYTHON") else None)
        if selected is not None:
            if not selected.is_file():
                raise FileNotFoundError(f"Stemlab Python was not found: {selected}")
            return [str(selected.resolve()), "-m", "stemlab.cli"]
        binary = shutil.which("stemlab")
        if not binary:
            raise FileNotFoundError("Configure STEMLAB_PYTHON or put an installed stemlab CLI on PATH.")
        return [binary]

    def analyze_command(self, source: str | Path, output: str | Path, *,
                        profile: str = "fast") -> list[str]:
        if profile not in {"fast", "practical", "full"}:
            raise ValueError("Stemlab profile must be fast, practical or full")
        source, output = Path(source).resolve(), Path(output).resolve()
        if not source.is_file():
            raise FileNotFoundError(source)
        if output.exists():
            raise FileExistsError("Choose a new Stemlab output directory")
        return [*self.executable(), "analyze", str(source), "--output", str(output),
                "--profile", profile, "--no-bootstrap"]
