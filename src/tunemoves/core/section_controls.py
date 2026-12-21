"""Plan optional closed MIDI controller gestures for section copy and move."""
from collections import defaultdict

# Absolute, common 7-bit controls only. No switches/pedals, bank or
# program changes, data entry or channel-mode messages.
CONTROLLERS = frozenset((1, 2, 4, 7, 8, 10, 11, 12, 13, *range(70, 80), *range(91, 96)))
CONTROL_LIMIT = 16_384
GLOBAL_BARRIERS = frozenset(("sysex", "reset"))
CHANNEL_BARRIERS = frozenset((0, 6, 32, 38, *range(96, 102), *range(120, 128)))


def _key(message):
    kind = message["type"]
    if kind == "control_change" and message.get("control", 0) in CONTROLLERS:
        return message.get("channel", 0), kind, message.get("control", 0)
    if kind in ("pitchwheel", "aftertouch"):
        return message.get("channel", 0), kind, None
    return None


def _value(message):
    return message.get("pitch", 0) if message["type"] == "pitchwheel" else message.get("value", 0)


def _channel_barrier(message):
    return (message["type"] == "program_change"
            or message["type"] == "control_change" and message.get("control", 0) in CHANNEL_BARRIERS)


def _ownership(project, until):
    owners = defaultdict(set)
    barriers = defaultdict(set)
    aliases = set()
    global_state = set()
    for track in project.tracks:
        for event in track.events:
            if event.tick >= until:
                break
            if event.is_meta:
                continue
            msg = event.message
            key = _key(msg)
            if key is not None:
                owners[key].add(track.id)
            elif msg["type"] in GLOBAL_BARRIERS:
                global_state.add(track.id)
            elif _channel_barrier(msg):
                barriers[msg.get("channel", 0)].add(track.id)
            if msg["type"] == "control_change" and 32 <= msg.get("control", 0) <= 63:
                aliases.add((msg.get("channel", 0), "control_change", msg.get("control", 0) - 32))
    return owners, barriers, aliases, global_state


def _boundaries(track, starts):
    """Explicit states just before two half-open ranges, never inferred defaults."""
    wanted = set(starts)
    remaining = iter(sorted(wanted))
    boundary = next(remaining, None)
    state = {}
    result = {}

    def snapshot(at):
        result[at] = {key: value for by_channel in state.values() for key, value in by_channel.items()}

    for event in track.events:
        while boundary is not None and event.tick >= boundary:
            snapshot(boundary)
            boundary = next(remaining, None)
        if boundary is None:
            break
        if event.is_meta:
            continue
        message = event.message
        key = _key(message)
        if key is not None:
            state.setdefault(key[0], {})[key] = _value(message)
        elif message["type"] in GLOBAL_BARRIERS:
            state.clear()
        elif _channel_barrier(message):
            state.pop(message.get("channel", 0), None)
    while boundary is not None:
        snapshot(boundary)
        boundary = next(remaining, None)
    return [result[start] for start in starts]


def plan_section_controls(project, source, target):
    """Select only gestures that can be transferred with known, unchanged exit state."""
    selected = {}
    by_track = {}
    count = 0
    for track in project.tracks:
        indexes, last = [], {}
        for index, event in enumerate(track.events):
            if event.tick >= source.end_tick:
                break
            if event.tick < source.start_tick or event.is_meta or event.message["type"] in ("note_on", "note_off"):
                continue
            key = _key(event.message)
            if key is None:
                raise ValueError(f"Unsupported MIDI message {event.message['type']!r} in source on {track.name!r}.")
            indexes.append(index)
            last[key] = _value(event.message)
            count += 1
            if count > CONTROL_LIMIT:
                raise ValueError("Too many controller messages in the selected section.")
        if indexes:
            selected[track.id] = tuple(indexes)
            by_track[track.id] = last
    if not selected:
        return selected

    owners, barriers, aliases, global_state = _ownership(project, max(source.end_tick, target.end_tick))
    for track in project.tracks:
        final = by_track.get(track.id)
        if final is None:
            continue
        source_state, target_state = _boundaries(track, (source.start_tick, target.start_tick))
        for key, exit_value in final.items():
            channel, kind, control = key
            label = f"channel {channel + 1} " + (f"CC {control}" if kind == "control_change" else kind)
            shared = (owners[key] | barriers[channel] | global_state) - {track.id}
            if shared:
                raise ValueError(f"Other tracks also control {label}; channel entry state is ambiguous.")
            if key in aliases:
                raise ValueError(f"{label} has a high-resolution companion; only 7-bit gestures are supported.")
            if key not in source_state or key not in target_state or source_state[key] != target_state[key]:
                raise ValueError(f"{label} needs an explicit matching entry state before both sections.")
            if exit_value != source_state[key]:
                raise ValueError(f"{label} must return to its entry state before the source's exclusive end.")
    return selected
