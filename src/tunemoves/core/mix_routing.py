"""Validated stereo mix routing, stored in backward-compatible project metadata."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from uuid import uuid4

from .inserts import Insert, insert_chain, master_inserts, validate_insert_budget
from .project import _validate_id
from .spatial import number
from .timing import require_int

BUSES = "mix_buses"
STRIP = "stereo_strip"
MAX_BUSES = 32
MAX_POINTS = 4096
MAX_SENDS = 8
MAX_PROJECT_SENDS = 256


def _keys(data, allowed, required=()):
    if not isinstance(data, dict) or data.keys() - set(allowed) or not set(required) <= data.keys():
        raise ValueError("Unexpected or missing stereo mixer fields.")


def _name(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        raise ValueError("A bus name must contain 1–128 characters.")
    return value.strip()


def _bool(value):
    if type(value) is not bool:
        raise ValueError("Bus mute must be true or false.")
    return value


@dataclass(frozen=True)
class GainPoint:
    tick: int
    gain_db: float


def _points(items):
    if not isinstance(items, list) or len(items) > MAX_POINTS:
        raise ValueError(f"Use at most {MAX_POINTS} gain points.")
    result = []
    for item in items:
        _keys(item, {"tick", "gain_db"}, {"tick", "gain_db"})
        result.append(GainPoint(require_int(item["tick"], "gain tick", 0, 2**53 - 1),
                                number(item["gain_db"], "gain offset dB", -96, 12)))
    if any(a.tick >= b.tick for a, b in zip(result, result[1:])):
        raise ValueError("Gain points must have strictly increasing ticks.")
    return tuple(result)


@dataclass(frozen=True)
class AuxSend:
    bus_id: str
    gain_db: float
    tap: str = "post"
    enabled: bool = True
    keyframes: tuple[GainPoint, ...] = ()

    @classmethod
    def from_dict(cls, data):
        _keys(data, {"bus_id", "gain_db", "tap", "enabled", "keyframes"}, {"bus_id", "gain_db"})
        _validate_id(data["bus_id"], "send bus ID")
        tap = data.get("tap", "post")
        if tap not in ("pre", "post"):
            raise ValueError("Send tap must be pre or post.")
        enabled = data.get("enabled", True)
        if type(enabled) is not bool:
            raise ValueError("Send enabled must be true or false.")
        return cls(data["bus_id"], number(data["gain_db"], "send gain dB", -96, 12),
                   tap, enabled, _points(data.get("keyframes", [])))

    def to_dict(self):
        return {"bus_id": self.bus_id, "gain_db": self.gain_db, "tap": self.tap,
                "enabled": self.enabled, "keyframes": [asdict(point) for point in self.keyframes]}


def _sends(items, main_bus):
    if not isinstance(items, list) or len(items) > MAX_SENDS:
        raise ValueError("Use at most eight auxiliary sends on a track.")
    sends = tuple(AuxSend.from_dict(item) for item in items)
    targets = {item.bus_id for item in sends}
    if len(targets) != len(sends) or main_bus in targets:
        raise ValueError("Send destinations must be unique and different from the track's main output bus.")
    return sends


@dataclass(frozen=True)
class StereoStrip:
    bus_id: str | None = None
    balance: float = 0
    keyframes: tuple[GainPoint, ...] = ()
    inserts: tuple[Insert, ...] = ()
    sends: tuple[AuxSend, ...] = ()

    @classmethod
    def from_dict(cls, data):
        _keys(data, {"bus_id", "balance", "keyframes", "inserts", "sends"})
        bus = data.get("bus_id")
        if bus is not None:
            _validate_id(bus, "output bus ID")
        return cls(bus, number(data.get("balance", 0), "stereo balance", -1, 1),
                   _points(data.get("keyframes", [])), insert_chain(data.get("inserts", [])),
                   _sends(data.get("sends", []), bus))

    @classmethod
    def from_track(cls, track):
        return cls.from_dict(track.metadata.get(STRIP, {}))

    def to_dict(self):
        return {"bus_id": self.bus_id, "balance": self.balance,
                "keyframes": [asdict(p) for p in self.keyframes],
                **({"inserts": [item.to_dict() for item in self.inserts]} if self.inserts else {}),
                **({"sends": [item.to_dict() for item in self.sends]} if self.sends else {})}

    @property
    def active(self):
        return (self.bus_id is not None or self.balance != 0 or bool(self.keyframes)
                or any(item.enabled for item in self.inserts) or any(item.enabled for item in self.sends))


@dataclass(frozen=True)
class MixBus:
    id: str
    name: str
    gain_db: float = 0
    mute: bool = False
    keyframes: tuple[GainPoint, ...] = ()
    inserts: tuple[Insert, ...] = ()

    @classmethod
    def from_dict(cls, data):
        _keys(data, {"id", "name", "gain_db", "mute", "keyframes", "inserts"}, {"id", "name"})
        _validate_id(data["id"], "mix bus ID")
        return cls(data["id"], _name(data["name"]),
                   number(data.get("gain_db", 0), "bus gain dB", -96, 12),
                   _bool(data.get("mute", False)), _points(data.get("keyframes", [])),
                   insert_chain(data.get("inserts", [])))

    def to_dict(self):
        return {"id": self.id, "name": self.name, "gain_db": self.gain_db,
                "mute": self.mute, "keyframes": [asdict(p) for p in self.keyframes],
                **({"inserts": [item.to_dict() for item in self.inserts]} if self.inserts else {})}


def mix_buses(project):
    records = project.metadata.get(BUSES, [])
    if not isinstance(records, list) or len(records) > MAX_BUSES:
        raise ValueError(f"Use at most {MAX_BUSES} stereo buses.")
    result = {}
    for data in records:
        bus = MixBus.from_dict(data)
        if bus.id in result:
            raise ValueError("Mix bus IDs must be unique.")
        result[bus.id] = bus
    return result


def validate_routing(project):
    buses = mix_buses(project)
    chains = [master_inserts(project), *(bus.inserts for bus in buses.values())]
    send_count = 0
    for track in project.tracks:
        strip = StereoStrip.from_track(track)
        if strip.bus_id is not None and strip.bus_id not in buses:
            raise ValueError(f"Track {track.name!r} routes to an unknown mix bus.")
        if any(item.bus_id not in buses for item in strip.sends):
            raise ValueError(f"Track {track.name!r} sends to an unknown mix bus.")
        chains.append(strip.inserts)
        send_count += len(strip.sends)
    if send_count > MAX_PROJECT_SENDS:
        raise ValueError("Use at most 256 auxiliary sends in a project.")
    validate_insert_budget(chains)


def apply_bus(project, command):
    kind = command["type"]
    buses = mix_buses(project)
    if kind == "add_mix_bus":
        _keys(command, {"type", "name", "bus_id"}, {"type", "name"})
        bus_id = command.get("bus_id", str(uuid4()))
        bus = MixBus.from_dict({"id": bus_id, "name": command["name"]})
        if bus.id in buses:
            raise ValueError("This mix bus already exists.")
        buses[bus.id] = bus
    else:
        _keys(command, {"type", "bus_id", "changes"} if kind == "set_mix_bus"
              else {"type", "bus_id"},
              {"type", "bus_id", "changes"} if kind == "set_mix_bus" else {"type", "bus_id"})
        bus_id = command["bus_id"]
        if not isinstance(bus_id, str) or bus_id not in buses:
            raise ValueError("Unknown mix bus.")
        if kind == "remove_mix_bus":
            strips = [StereoStrip.from_track(track) for track in project.tracks]
            if any(strip.bus_id == bus_id for strip in strips):
                raise ValueError("Route the bus's tracks elsewhere before removing it.")
            if any(send.bus_id == bus_id for strip in strips for send in strip.sends):
                raise ValueError("Remove the bus's auxiliary sends before deleting it.")
            del buses[bus_id]
        else:
            changes = command["changes"]
            _keys(changes, {"name", "gain_db", "mute", "keyframes", "inserts"})
            if not changes:
                raise ValueError("Supply at least one bus change.")
            buses[bus_id] = MixBus.from_dict({**buses[bus_id].to_dict(), **changes})
    if buses:
        project.metadata[BUSES] = [item.to_dict() for item in buses.values()]
    else:
        project.metadata.pop(BUSES, None)
