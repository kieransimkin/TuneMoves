"""One PPQ tempo map for musical ticks, seconds and render sample positions.

Initial projects use stepped tempos and non-negative tick positions. Meter is
display information and never changes the definition of a quarter-note beat.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from fractions import Fraction
import math


def require_int(value: object, name: str, minimum: int, maximum: int | None = None) -> int:
    """Validate an integer without treating booleans or fractional floats as ints."""
    if type(value) is not int or value < minimum or (maximum is not None and value > maximum):
        limit = f" through {maximum}" if maximum is not None else " or greater"
        raise ValueError(f"{name} must be an integer {minimum}{limit}.")
    return value


def _fraction(value: int | float | Fraction, name: str) -> Fraction:
    if isinstance(value, bool) or not isinstance(value, (int, float, Fraction)):
        raise ValueError(f"{name} must be a finite non-negative number.")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"{name} must be finite.")
    result = Fraction(str(value)) if isinstance(value, float) else Fraction(value)
    if result < 0:
        raise ValueError(f"{name} cannot be negative in schema version 1.")
    return result


@dataclass(slots=True)
class TempoChange:
    tick: int = 0
    microseconds_per_beat: int = 500_000

    @property
    def bpm(self) -> float:
        return 60_000_000 / self.microseconds_per_beat

    def validate(self) -> None:
        require_int(self.tick, "tempo tick", 0)
        require_int(self.microseconds_per_beat, "microseconds_per_beat", 1, 0xFFFFFF)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(slots=True)
class MeterChange:
    tick: int = 0
    numerator: int = 4
    denominator: int = 4
    clocks_per_click: int = 24
    notated_32nd_notes_per_beat: int = 8
    groups: list[int] | None = None

    def validate(self) -> None:
        require_int(self.tick, "meter tick", 0)
        require_int(self.numerator, "meter numerator", 1, 255)
        require_int(self.denominator, "meter denominator", 1, 128)
        if self.denominator & (self.denominator - 1):
            raise ValueError("Meter denominator must be a power of two.")
        require_int(self.clocks_per_click, "clocks_per_click", 0, 255)
        require_int(self.notated_32nd_notes_per_beat, "notated_32nd_notes_per_beat", 0, 255)
        if self.groups is not None:
            if not isinstance(self.groups, list) or not 1 <= len(self.groups) <= self.numerator:
                raise ValueError("Beat grouping must be a non-empty list of written-note counts.")
            for count in self.groups:
                require_int(count, "beat group size", 1, self.numerator)
            if sum(self.groups) != self.numerator:
                raise ValueError(f"Beat groups must add up to {self.numerator}.")

    def to_dict(self) -> dict:
        row = asdict(self)
        if self.groups is None:
            row.pop("groups")
        return row


class TempoMap:
    """Piecewise-exact stepped tempo conversion; sample/tick rounding is ties-to-even."""

    def __init__(self, changes: list[TempoChange] | None = None, ticks_per_beat: int = 480):
        self.ticks_per_beat = require_int(ticks_per_beat, "ticks_per_beat", 1, 0x7FFF)
        supplied = changes if changes is not None else [TempoChange()]
        self.changes = tuple(TempoChange(c.tick, c.microseconds_per_beat) for c in supplied)
        if not self.changes or self.changes[0].tick != 0:
            raise ValueError("A tempo map must start at tick 0.")
        previous = -1
        for change in self.changes:
            change.validate()
            if change.tick <= previous:
                raise ValueError("Tempo changes must be in increasing order with unique ticks.")
            previous = change.tick

    def seconds_fraction(self, tick: int | float | Fraction) -> Fraction:
        target = _fraction(tick, "tick")
        result = Fraction(0)
        for index, change in enumerate(self.changes):
            if target <= change.tick:
                break
            end = min(target, self.changes[index + 1].tick) if index + 1 < len(self.changes) else target
            result += (end - change.tick) * Fraction(
                change.microseconds_per_beat, self.ticks_per_beat * 1_000_000
            )
        return result

    def to_seconds(self, tick: int | float | Fraction) -> float:
        return float(self.seconds_fraction(tick))

    def to_tick(self, seconds: int | float | Fraction) -> int:
        return round(self.tick_fraction(seconds))

    def tick_fraction(self, seconds: int | float | Fraction) -> Fraction:
        """Exact inverse of seconds_fraction, before any PPQ tick rounding."""
        remaining = _fraction(seconds, "seconds")
        for index, change in enumerate(self.changes):
            seconds_per_tick = Fraction(change.microseconds_per_beat, self.ticks_per_beat * 1_000_000)
            if index + 1 < len(self.changes):
                span = self.changes[index + 1].tick - change.tick
                duration = span * seconds_per_tick
                if remaining >= duration:
                    remaining -= duration
                    continue
            return change.tick + remaining / seconds_per_tick
        raise AssertionError("A validated tempo map always has a final segment.")

    def to_samples(self, tick: int | float | Fraction, sample_rate: int = 48_000) -> int:
        require_int(sample_rate, "sample_rate", 8_000, 384_000)
        return round(self.seconds_fraction(tick) * sample_rate)

    def ticks_to_beats(self, tick: int | float | Fraction) -> Fraction:
        return _fraction(tick, "tick") / self.ticks_per_beat

    def from_beats(self, beats: int | float | Fraction) -> int:
        return round(_fraction(beats, "beats") * self.ticks_per_beat)
