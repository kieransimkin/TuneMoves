"""Non-destructive, source-clock instrument prints within project schema 1."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import re

from .arrangement import AudioAsset, CLIPS


FROZEN = "instrument_freeze"


def performance_signature(project, track) -> str:
    # Deliberately excludes mixer, name, other tracks and revision.
    record = {"track_id": track.id, "sample_rate": project.sample_rate,
              "ticks_per_beat": project.ticks_per_beat,
              "tempo": [item.to_dict() for item in project.tempo_changes],
              # Beat groups affect review clicks, not instrument performance.
              "meter": [{k: v for k, v in item.to_dict().items() if k != "groups"}
                        for item in project.meter_changes],
              "instrument": track.instrument,
              "events": [event.to_dict() for event in track.events]}
    return hashlib.sha256(json.dumps(record, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True, allow_nan=False).encode()).hexdigest()


def eligible(track) -> None:
    if (CLIPS in track.metadata or (track.instrument or {}).get("kind") not in {"soundfont", "vst3"}
            or not any(e.message["type"] == "note_on" and e.message["velocity"] > 0 for e in track.events)):
        raise ValueError("Freezing requires a MIDI track with notes and an assigned SoundFont or VST3.")
    if FROZEN in track.metadata:
        raise ValueError("Thaw the track before freezing it again.")


@dataclass(frozen=True)
class FrozenTrack:
    asset: AudioAsset
    signature: str
    tail_seconds: float
    backend: str

    def to_dict(self):
        return {"asset": self.asset.to_dict(), "signature": self.signature,
                "tail_seconds": self.tail_seconds, "backend": self.backend}

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict) or set(data) != {"asset", "signature", "tail_seconds", "backend"}:
            raise ValueError("Invalid instrument freeze record.")
        asset = AudioAsset.from_dict(data["asset"])
        signature, tail, backend = data["signature"], data["tail_seconds"], data["backend"]
        if (asset.channels != 2 or asset.sample_rate > 96000 or asset.encoding != "pcm16" or
                not isinstance(signature, str) or not re.fullmatch(r"[0-9a-f]{64}", signature)
                or type(tail) not in (float, int) or not math.isfinite(tail) or not 0 <= tail <= 120
                or backend not in ("vst3", "fluidsynth")):
            raise ValueError("Invalid instrument freeze format or provenance.")
        return cls(asset, signature, float(tail), backend)

    @classmethod
    def from_track(cls, track):
        return cls.from_dict(track.metadata[FROZEN]) if FROZEN in track.metadata else None

    def check_for_render(self, project, track, sample_rate):
        if self.signature != performance_signature(project, track):
            raise ValueError(f"The frozen print for {track.name!r} is stale. Thaw and freeze it again.")
        if self.asset.sample_rate != sample_rate:
            raise ValueError(f"The frozen print for {track.name!r} is {self.asset.sample_rate} Hz. "
                             "Render at that rate or thaw the track.")


def validate_freezes(project):
    from .arrangement import audio_assets

    ids = set(audio_assets(project))
    for track in project.tracks:
        freeze = FrozenTrack.from_track(track)
        if freeze is None:
            continue
        if CLIPS in track.metadata or freeze.asset.id in ids:
            raise ValueError("A frozen instrument needs its own audio print ID and cannot be an audio-clip track.")
        ids.add(freeze.asset.id)
