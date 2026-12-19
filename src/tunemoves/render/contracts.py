"""Explicit local instrument jobs, separate from hosted AI and musical analysis."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from tunemoves.core import Project


@dataclass(frozen=True)
class RenderRequest:
    project: Project
    destination: Path
    soundfont: Path
    sample_rate: int = 48000
    timeout_seconds: float = 300.0
    overwrite: bool = False


@dataclass(frozen=True)
class RenderResult:
    path: Path
    sample_rate: int
    frames: int
    channels: int
    backend: str


class InstrumentRenderer(Protocol):
    def render(self, request: RenderRequest) -> RenderResult: ...
