"""Testable desktop session and bounded native-command protocol, without Qt."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from tunemoves.core import Project, load_project, save_project
from tunemoves.core.commands import ProjectSession, RevisionConflictError
from tunemoves.core.timing import require_int
from tunemoves.integrations.mix_timeline import MAX_SECONDS, automation_draft_value, mix_automation_snapshot
from tunemoves.integrations.timeline import project_snapshot

MAX_COMMAND_BYTES = 128 * 1024


def command_json(text: str) -> Any:
    if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_COMMAND_BYTES:
        raise ValueError("Command document exceeds the 128 KiB limit.")

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate command field: {key}.")
            result[key] = value
        return result

    def invalid(value):
        raise ValueError(f"Non-finite command value: {value}.")

    try:
        return json.loads(text, object_pairs_hook=unique, parse_constant=invalid)
    except RecursionError as error:
        raise ValueError("Command JSON is nested too deeply.") from error


class ProjectController:
    """Own one session; a UI request cannot address a different project revision."""

    def __init__(self, project: Project, path: Path | None = None):
        self.replace(project, path=path)

    def replace(self, project: Project, *, path: Path | None = None, dirty=False) -> None:
        self.session = ProjectSession(project)
        self.generation = uuid4().hex
        self.path = Path(path) if path is not None else None
        self._saved_revision = None if dirty else self.session.revision
        self.recovering = False
        self.recovery_origin = None

    @property
    def project(self) -> Project:
        return self.session.project

    @property
    def dirty(self) -> bool:
        return self.session.revision != self._saved_revision

    def open(self, path: Path) -> None:
        project = load_project(path)
        self.replace(project, path=path)

    def restore_recovery(self, project: Project, original: str | None) -> None:
        self.replace(project, dirty=True)
        self.recovering = True
        self.recovery_origin = Path(original) if original is not None else None

    def save(self, path: Path | None = None) -> Path:
        target = path if path is not None else self.path
        if target is None:
            raise ValueError("Choose a project path before saving.")
        if self.recovery_origin is not None and Path(target).resolve() == self.recovery_origin.resolve():
            raise ValueError("Save the recovered score to a different file.")
        result = save_project(self.project, target, overwrite=not self.recovering)
        self.recovering = False
        self.recovery_origin = None
        self.path = Path(result)
        self._saved_revision = self.session.revision
        return self.path

    def snapshot(self) -> dict:
        return {**project_snapshot(self.project, editable=True,
                                   can_undo=self.session.can_undo, can_redo=self.session.can_redo),
                "session_id": self.generation}

    def apply(self, command: dict, expected_revision: int | None = None) -> Project:
        return self.session.apply(command, expected_revision=(self.session.revision
                                  if expected_revision is None else expected_revision))

    def dispatch(self, raw: str, *, automation_editor=None, automation_draft=None, automation_transform=None) -> dict:
        """Return status and authoritative state even after a rejected edit."""
        request_id = ""
        try:
            envelope = command_json(raw)
            if not isinstance(envelope, dict) or set(envelope) != {
                    "request_id", "project_id", "session_id", "expected_revision", "command"}:
                raise ValueError("Expected request_id, project_id, session_id, expected_revision and command.")
            request_id = envelope["request_id"]
            if not isinstance(request_id, str) or not 1 <= len(request_id) <= 128:
                request_id = ""
                raise ValueError("A command requires a bounded request ID.")
            if envelope["project_id"] != self.project.id:
                raise ValueError("This edit belongs to a different project. Refresh the workspace.")
            if envelope["session_id"] != self.generation:
                raise ValueError("The project was reopened. Refresh the workspace before editing.")
            command = envelope["command"]
            if isinstance(command, dict) and command.get("type") == "open_mix_automation":
                self.inspect_automation(command, envelope["expected_revision"], automation_editor)
                message = "Automation editor closed."
            elif isinstance(command, dict) and command.get("type") == "draft_mix_automation_point":
                self.inspect_automation(command, envelope["expected_revision"], automation_draft, mode="add")
                message = "Automation editor closed."
            elif isinstance(command, dict) and command.get("type") == "draft_move_mix_automation_point":
                self.inspect_automation(command, envelope["expected_revision"], automation_transform, mode="move")
                message = "Automation editor closed."
            elif isinstance(command, dict) and command.get("type") == "draft_remove_mix_automation_point":
                self.inspect_automation(command, envelope["expected_revision"], automation_transform, mode="remove")
                message = "Automation editor closed."
            else:
                self.apply(command, envelope["expected_revision"])
                message = "Project updated."
            status = {"request_id": request_id, "ok": True, "message": message}
        except (ValueError, TypeError, KeyError, RuntimeError) as error:
            status = {"request_id": request_id, "ok": False, "message": str(error)}
        return {"status": status, "snapshot": self.snapshot()}

    def inspect_automation(self, command, expected_revision, automation_editor, *, mode="inspect"):
        """Open a native editor for an exact, current timeline point without applying an edit."""
        if automation_editor is None:
            raise ValueError("Opening an automation editor requires the native desktop window.")
        fields = {"type", "curve_id", "tick"}
        if mode == "move":
            fields.add("destination_tick")
        if set(command) != fields:
            raise ValueError("An automation editor request needs exact curve and tick fields.")
        revision = require_int(expected_revision, "expected_revision", 0)
        project = self.project
        if revision != project.revision:
            raise RevisionConflictError(revision, project.revision)
        curve_id = command["curve_id"]
        if not isinstance(curve_id, str) or not 1 <= len(curve_id) <= 512:
            raise ValueError("Invalid automation curve identity.")
        tick = require_int(command["tick"], "automation tick", 0, 2**53 - 1)
        if mode == "add":
            automation_editor(curve_id, tick, automation_draft_value(project, curve_id, tick))
            return
        clock = project.tempo_map
        curves = mix_automation_snapshot(project, clock)["curves"]
        target = next((curve for curve in curves if curve["id"] == curve_id), None)
        point_ticks = set() if target is None else {point["tick"] for point in target["points"]}
        if tick not in point_ticks:
            raise ValueError("That automation point is no longer in the timeline. Choose a current point.")
        if mode == "inspect":
            automation_editor(curve_id, tick)
        elif mode == "remove":
            automation_editor(curve_id, tick, None)
        elif mode == "move":
            destination = require_int(command["destination_tick"], "destination automation tick", 0, 2**53 - 1)
            if clock.seconds_fraction(destination) > MAX_SECONDS:
                raise ValueError("An automation point must move within seven days of project time.")
            if destination == tick:
                raise ValueError("Choose a different tick to move the automation point.")
            if destination in point_ticks:
                raise ValueError("That tick already has a point. Choose an empty tick to move it.")
            automation_editor(curve_id, tick, destination)
