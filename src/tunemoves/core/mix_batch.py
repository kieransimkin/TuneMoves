"""Plan one atomic, bounded edit of a tick span on an authored mix curve."""
from dataclasses import asdict, dataclass
from decimal import Decimal

from .mix_routing import StereoStrip, apply_automation, master_gain_points, mix_buses
from .project import _validate_id
from .spatial import number
from .timing import require_int

MAX_POINT_TICK = 2**53 - 1
MAX_TIMELINE_SECONDS = 604_800
TARGET_FIELDS = {
    "track": {"track_id"},
    "bus": {"bus_id"},
    "send": {"track_id", "bus_id"},
    "master": set(),
}


@dataclass(frozen=True, slots=True)
class Point:
    tick: int
    value: float


@dataclass(frozen=True, slots=True)
class Change:
    before: Point
    after: Point | None

    def to_dict(self):
        return {"before": asdict(self.before), "after": None if self.after is None else asdict(self.after)}


@dataclass(frozen=True, slots=True)
class BatchPlan:
    revision: int
    start_tick: int
    end_tick: int
    operation: str
    curve_total: int
    changes: tuple[Change, ...]
    result: tuple[Point, ...]

    def to_dict(self):
        return {"revision": self.revision, "start_tick": self.start_tick, "end_tick": self.end_tick,
                "end_exclusive": True, "operation": self.operation, "selected": len(self.changes),
                "untouched": self.curve_total - len(self.changes), "remaining": len(self.result),
                "changes": [change.to_dict() for change in self.changes]}


def curve_points(project, scope, parameter, *, track_id=None, bus_id=None):
    """Read gain offsets or absolute balance from one validated owner."""
    if not isinstance(scope, str) or scope not in TARGET_FIELDS:
        raise ValueError("Choose a track, bus, send or master automation target.")
    if parameter not in ("gain", "balance") or scope in ("master", "send") and parameter != "gain":
        raise ValueError("This target does not support that automation parameter.")
    field = "keyframes" if parameter == "gain" else "balance_keyframes"
    if scope == "master":
        rows = master_gain_points(project)
    elif scope == "bus":
        _validate_id(bus_id, "bus ID")
        bus = mix_buses(project).get(bus_id)
        if bus is None:
            raise ValueError("Unknown automation bus.")
        rows = getattr(bus, field)
    else:
        _validate_id(track_id, "track ID")
        track = next((item for item in project.tracks if item.id == track_id), None)
        if track is None:
            raise ValueError("Unknown automation track.")
        strip = StereoStrip.from_track(track)
        if scope == "send":
            _validate_id(bus_id, "send bus ID")
            send = next((item for item in strip.sends if item.bus_id == bus_id), None)
            if send is None:
                raise ValueError("This track has no send to the selected bus.")
            rows = send.keyframes
        else:
            rows = getattr(strip, field)
    return tuple(Point(row.tick, row.gain_db if parameter == "gain" else row.balance) for row in rows)


def plan_automation_batch(project, command):
    """Validate and preview against this revision; no project or media mutation."""
    from .commands import _shape

    if not isinstance(command, dict) or command.get("type") != "batch_mix_automation":
        raise ValueError("Expected a batch_mix_automation command.")
    scope = command.get("target")
    if not isinstance(scope, str) or scope not in TARGET_FIELDS:
        raise ValueError("Choose a track, bus, send or master automation target.")
    operation = command.get("operation")
    if operation not in ("adjust", "remove"):
        raise ValueError("Choose Adjust or Remove points.")
    _shape(command, {"type", "target", "parameter", "operation", "start_tick", "end_tick"} | TARGET_FIELDS[scope],
           {"tick_delta", "value_delta"} if operation == "adjust" else set())
    parameter = command["parameter"]
    points = curve_points(project, scope, parameter, **{key: command[key] for key in TARGET_FIELDS[scope]})
    first = require_int(command["start_tick"], "first tick", 0, MAX_POINT_TICK)
    end = require_int(command["end_tick"], "end tick (exclusive)", first + 1, MAX_POINT_TICK + 1)
    chosen = tuple(point for point in points if first <= point.tick < end)
    if not chosen:
        raise ValueError("The chosen span has no automation points.")
    untouched = tuple(point for point in points if not first <= point.tick < end)
    if operation == "remove":
        changes = tuple(Change(point, None) for point in chosen)
        return BatchPlan(project.revision, first, end, operation, len(points), changes, untouched)

    tick_delta = require_int(command.get("tick_delta", 0), "tick shift", -MAX_POINT_TICK, MAX_POINT_TICK)
    low, high = (-96, 12) if parameter == "gain" else (-1, 1)
    value_delta = number(command.get("value_delta", 0), "value offset", low - high, high - low)
    if not tick_delta and not value_delta:
        raise ValueError("Enter a nonzero tick shift or value offset.")
    occupied = {point.tick for point in untouched}
    clock = project.tempo_map
    changes = []
    for point in chosen:
        tick = require_int(point.tick + tick_delta, "resulting tick", 0, MAX_POINT_TICK)
        if clock.seconds_fraction(tick) > MAX_TIMELINE_SECONDS:
            raise ValueError(f"The point at tick {point.tick} would lie beyond seven days of project time.")
        if tick in occupied:
            raise ValueError(f"The point at tick {point.tick} would collide at tick {tick}.")
        occupied.add(tick)
        # Use decimal addition of authored values so an exact typed bound is
        # accepted, without silently rounding a value back into range.
        value = Decimal(str(point.value)) + Decimal(str(value_delta))
        if not low <= value <= high:
            raise ValueError(f"The point at tick {point.tick} would leave the value range {low} to {high}.")
        changes.append(Change(point, Point(tick, float(value))))
    if all(change.before == change.after for change in changes):
        raise ValueError("The requested offset does not change any points at the supported precision.")
    result = tuple(sorted((*untouched, *(change.after for change in changes)), key=lambda point: point.tick))
    return BatchPlan(project.revision, first, end, operation, len(points), tuple(changes), result)


def apply_automation_batch(project, command):
    plan = plan_automation_batch(project, command)
    target = {key: command[key] for key in TARGET_FIELDS[command["target"]]}
    apply_automation(project, {"type": "set_mix_automation", "target": command["target"],
                               "parameter": command["parameter"], "points": [asdict(row) for row in plan.result],
                               **target})
