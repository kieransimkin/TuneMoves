"""Real editing/session protocol without requiring a desktop display or Qt."""
import json

import pytest

from tunemoves.core import create_demo_project, load_project, new_project
from tunemoves.desktop.controller import ProjectController, command_json


def request(controller, command, **overrides):
    envelope = {"request_id": "request-1", "project_id": controller.project.id,
                "session_id": controller.generation,
                "expected_revision": controller.session.revision, "command": command}
    envelope.update(overrides)
    return controller.dispatch(json.dumps(envelope))


def test_guarded_edit_undo_save_and_reopen(tmp_path):
    controller = ProjectController(create_demo_project())
    track = controller.project.tracks[0]
    result = request(controller, {"type": "rename_track", "track_id": track.id, "name": "Edited bass"})
    assert result["status"]["ok"]
    assert result["snapshot"]["revision"] == 1
    assert controller.dirty and controller.session.can_undo
    assert controller.project.tracks[0].name == "Edited bass"
    assert request(controller, {"type": "undo"})["status"]["ok"]
    assert controller.project.tracks[0].name == track.name
    assert controller.session.revision == 2
    assert request(controller, {"type": "redo"})["status"]["ok"]
    destination = tmp_path / "edited project.tunemoves.json"
    controller.save(destination)
    assert not controller.dirty
    assert load_project(destination).tracks[0].name == "Edited bass"
    generation = controller.generation
    controller.open(destination)
    assert controller.generation != generation
    assert not controller.session.can_undo


def test_stale_project_and_revision_requests_return_current_state():
    controller = ProjectController(create_demo_project())
    track = controller.project.tracks[0]
    edit = {"type": "rename_track", "track_id": track.id, "name": "New name"}
    assert request(controller, edit)["status"]["ok"]
    state = controller.project.to_dict()
    stale = request(controller, edit, expected_revision=0)
    assert not stale["status"]["ok"] and stale["snapshot"]["revision"] == 1
    wrong = request(controller, edit, project_id=new_project().id)
    assert not wrong["status"]["ok"]
    assert controller.project.to_dict() == state
    generation = controller.generation
    controller.replace(controller.project)
    assert not request(controller, edit, session_id=generation)["status"]["ok"]
    assert controller.project.to_dict() == state


def test_malformed_protocol_never_changes_project():
    controller = ProjectController(create_demo_project())
    initial = controller.project.to_dict()
    for payload in ['{"a":1,"a":2}', '{"revision":NaN}', '{}', '[]', '"text"', 'x' * 131073]:
        result = controller.dispatch(payload)
        assert not result["status"]["ok"]
        assert controller.project.to_dict() == initial
    with pytest.raises(ValueError, match="Duplicate"):
        command_json('{"type":"undo","type":"redo"}')


def test_failed_save_preserves_dirty_state_and_failed_open_preserves_project(tmp_path):
    controller = ProjectController(create_demo_project())
    track = controller.project.tracks[0]
    controller.apply({"type": "rename_track", "track_id": track.id, "name": "Dirty"})
    blocker = tmp_path / "file"
    blocker.write_text("unchanged")
    with pytest.raises(OSError):
        controller.save(blocker / "cannot-save.json")
    assert controller.dirty and controller.path is None
    initial = controller.project.to_dict()
    with pytest.raises((ValueError, OSError)):
        controller.open(blocker)
    assert controller.project.to_dict() == initial
