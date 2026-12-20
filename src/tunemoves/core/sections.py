"""Named arrangement ranges on the project's PPQ clock."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from uuid import uuid4

from .project import _validate_id
from .timing import require_int

SECTIONS = "arrangement_sections"
MAX_SECTIONS = 256
MAX_TICK = 2**31 - 1


@dataclass(frozen=True, slots=True)
class Section:
    id: str
    name: str
    start_tick: int
    end_tick: int

    @classmethod
    def from_dict(cls, raw):
        if not isinstance(raw, dict) or set(raw) != {"id", "name", "start_tick", "end_tick"}:
            raise ValueError("Invalid arrangement section fields.")
        item = cls(**raw)
        _validate_id(item.id, "section ID")
        if (not isinstance(item.name, str) or not 1 <= len(item.name.strip()) <= 80
                or item.name != item.name.strip() or not item.name.isprintable()):
            raise ValueError("A section needs a printable name of 1-80 characters.")
        require_int(item.start_tick, "section start tick", 0, MAX_TICK - 1)
        require_int(item.end_tick, "section end tick", item.start_tick + 1, MAX_TICK)
        return item

    def to_dict(self):
        return asdict(self)

    def sample_range(self, project, rate):
        clock = project.tempo_map
        return clock.to_samples(self.start_tick, rate), clock.to_samples(self.end_tick, rate)


def sections(project):
    raw = project.metadata.get(SECTIONS, [])
    if not isinstance(raw, list) or len(raw) > MAX_SECTIONS:
        raise ValueError("A project can have at most 256 arrangement sections.")
    items = sorted((Section.from_dict(row) for row in raw), key=lambda item: item.start_tick)
    if len({item.id for item in items}) != len(items):
        raise ValueError("Section IDs must be unique.")
    if any(left.end_tick > right.start_tick for left, right in zip(items, items[1:])):
        raise ValueError("Arrangement sections cannot overlap. Adjacent sections are allowed.")
    if items and project.tempo_map.seconds_fraction(items[-1].end_tick) > 604800:
        raise ValueError("Arrangement sections must end within seven days of project time.")
    return items


def section_by_id(project, section_id):
    _validate_id(section_id, "section ID")
    for item in sections(project):
        if item.id == section_id:
            return item
    raise ValueError("That section is no longer in this project.")


def edit_sections(project, command):
    from .commands import _shape

    kind = command["type"]
    items = sections(project)
    if kind == "remove_section":
        _shape(command, {"type", "section_id"})
        original = section_by_id(project, command["section_id"])
        items.remove(original)
    else:
        _shape(command, {"type", "name", "start_tick", "end_tick"}, {"section_id"})
        if "section_id" in command:
            original = section_by_id(project, command["section_id"])
            items.remove(original)
            identity = original.id
        else:
            identity = str(uuid4())
        values = {key: command[key] for key in ("name", "start_tick", "end_tick")}
        items.append(Section.from_dict({"id": identity, **values}))
    if not items:
        project.metadata.pop(SECTIONS, None)
    else:
        project.metadata[SECTIONS] = [item.to_dict() for item in sorted(items, key=lambda item: item.start_tick)]
        sections(project)
