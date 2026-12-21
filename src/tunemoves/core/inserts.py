"""Validated, portable parameters for native stereo insert processors."""
from __future__ import annotations

from dataclasses import dataclass

from .spatial import number

MASTER_INSERTS = "master_inserts"
MAX_INSERTS = 8
MAX_PROJECT_INSERTS = 128
MAX_DELAY_SECONDS = 8
KINDS = {
    "gain": {"db": (-48, 18, 0)},
    "lowpass": {"hz": (20, 18000, 2500)},
    "highpass": {"hz": (20, 18000, 100)},
    "delay": {"ms": (1, 2000, 250), "feedback": (-0.9, 0.9, 0.3), "wet": (0, 1, 0.3)},
    "compressor": {"threshold_db": (-60, 0, -18), "ratio": (1, 20, 4),
                   "attack_ms": (0, 150, 10), "release_ms": (5, 2000, 100),
                   "knee_db": (0, 18, 6), "makeup_db": (0, 24, 0)},
    "limiter": {"ceiling_db": (-24, 0, -1), "release_ms": (5, 2000, 100)},
}


@dataclass(frozen=True)
class Insert:
    kind: str
    enabled: bool
    values: tuple[tuple[str, float], ...]

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict):
            raise ValueError("Each insert needs a settings object.")
        kind = data.get("kind")
        if not isinstance(kind, str) or kind not in KINDS:
            raise ValueError(f"Choose a supported insert: {', '.join(KINDS)}.")
        enabled = data.get("enabled", True)
        if type(enabled) is not bool or set(data) - {"kind", "enabled"} != set(KINDS[kind]):
            raise ValueError(f"Invalid settings for {kind} insert.")
        return cls(kind, enabled, tuple(
            (key, number(data[key], f"{kind} {key}", minimum, maximum))
            for key, (minimum, maximum, _) in KINDS[kind].items()
        ))

    def to_dict(self):
        return {"kind": self.kind, "enabled": self.enabled, **dict(self.values)}


def insert_chain(data):
    if not isinstance(data, list) or len(data) > MAX_INSERTS:
        raise ValueError(f"Use at most {MAX_INSERTS} inserts per strip or bus.")
    return tuple(Insert.from_dict(item) for item in data)


def master_inserts(project):
    return insert_chain(project.metadata.get(MASTER_INSERTS, []))


def validate_insert_rate(items, rate):
    for item in items:
        if item.enabled and item.kind in {"lowpass", "highpass"}:
            hz = dict(item.values)["hz"]
            if hz >= rate / 2:
                raise ValueError(f"{item.kind} cutoff {hz:g} Hz must be below Nyquist ({rate / 2:g} Hz).")


def validate_insert_budget(chains):
    active = [item for chain in chains for item in chain if item.enabled]
    if len(active) > MAX_PROJECT_INSERTS:
        raise ValueError(f"Use at most {MAX_PROJECT_INSERTS} enabled inserts per project.")
    if sum(dict(item.values)["ms"] for item in active if item.kind == "delay") > MAX_DELAY_SECONDS * 1000:
        raise ValueError("Total enabled delay buffer length cannot exceed eight seconds per project.")
