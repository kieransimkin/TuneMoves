"""Acceptance coverage for verified generated takes and guarded placement."""
from hashlib import sha256
import json
from pathlib import Path

from jsonschema import Draft202012Validator
import pytest

from test_arrangement import wav
from tunemoves.cli import main
from tunemoves.core import load_project, new_project, save_project
from tunemoves.core.arrangement import audio_assets, track_clips
from tunemoves.core.commands import ProjectSession, RevisionConflictError
from tunemoves.core.takes import inspect_take
from tunemoves.integrations.timeline import project_snapshot


@pytest.fixture
def take(tmp_path):
    path = tmp_path / "Braided Rhodes"
    path.mkdir()
    audio = wav(path / "take.wav", [1500, -1500] * 480, rate=48000, channels=2)
    payload = {"schema_version": 1, "backend": "ace-step-1.5", "model": "acestep-v15-turbo",
               "request": {"caption": "PRIVATE CAPTION", "lyrics": "PRIVATE LYRICS"},
               "worker": {"runtime_version": "1.5.0", "effective_seed": 19},
               "audio": {"file": "take.wav", "sha256": sha256(audio.read_bytes()).hexdigest(),
                         "sample_rate": 48000, "channels": 2, "frames": 480}}
    receipt = path / "take.json"
    receipt.write_text(json.dumps(payload), encoding="utf-8")
    return receipt, audio, payload


def test_take_import_is_atomic_undoable_and_private(take):
    receipt, wav_file, _ = take
    item = inspect_take(receipt)
    assert item.label == "Braided Rhodes"
    command = item.import_command(480)
    schema = Path(__file__).resolve().parents[1] / "schemas/command.schema.json"
    Draft202012Validator(json.loads(schema.read_text(encoding="utf-8"))).validate(command)
    session = ProjectSession(new_project("Piece"))
    with pytest.raises(RevisionConflictError):
        session.apply(command, expected_revision=1)
    assert not session.project.tracks and not session.project.assets
    project = session.apply(command, expected_revision=0)
    assert project.revision == 1 and len(project.tracks) == 1
    track = project.tracks[0]
    clip, = track_clips(track)
    assert clip.start_tick == 480 and clip.source_end == 480
    assert audio_assets(project)[clip.asset_id].path == str(wav_file)
    origin = track.metadata["generated_take"]
    assert origin["effective_seed"] == 19
    assert origin["receipt_sha256"] == sha256(receipt.read_bytes()).hexdigest()
    assert "PRIVATE" not in json.dumps(project.to_dict())
    snapshot = project_snapshot(project)
    block = snapshot["lanes"][0]["audio_clips"][0]
    assert (block["start"], block["end"]) == (0.5, 0.51)
    assert str(wav_file) not in json.dumps(snapshot)
    assert not session.undo(expected_revision=1).tracks
    assert not session.project.assets
    assert session.redo(expected_revision=2).tracks[0].metadata["generated_take"] == origin


@pytest.mark.parametrize("key,value,match", [
    ("file", "../elsewhere.wav", "sibling"),
    ("sha256", "a" * 64, "does not match"),
    ("channels", 1, "does not match"),
])
def test_rejects_conflicting_receipts(take, key, value, match):
    receipt, _, payload = take
    payload["audio"][key] = value
    receipt.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match=match):
        inspect_take(receipt)


def test_cli_preserves_source_and_writes_verified_take_copy(take, tmp_path):
    receipt, audio, _ = take
    project = save_project(new_project("Piece"), tmp_path / "piece.tunemoves.json")
    before = project.read_bytes(), receipt.read_bytes(), audio.read_bytes()
    args = ["import-take", str(project), str(receipt), "--start-tick", "960"]
    assert main([*args, "--output", str(project), "--force"]) == 2
    assert main([*args, "--output", str(receipt), "--force"]) == 2
    assert main([*args, "--output", str(audio), "--force"]) == 2
    target = tmp_path / "version with take.tunemoves.json"
    assert main([*args, "--name", "Rhodes alternate", "--output", str(target)]) == 0
    saved = load_project(target)
    assert saved.tracks[0].name == "Rhodes alternate"
    assert track_clips(saved.tracks[0])[0].start_tick == 960
    assert (project.read_bytes(), receipt.read_bytes(), audio.read_bytes()) == before


def test_tampering_with_audio_keeps_destination_uncreated(take, tmp_path):
    receipt, audio, _ = take
    with audio.open("rb+") as stream:
        stream.seek(-1, 2)
        stream.write(b"\xff")
    source = save_project(new_project("Piece"), tmp_path / "original.tunemoves.json")
    result = tmp_path / "copy.tunemoves.json"
    assert main(["import-take", str(source), str(receipt), "--output", str(result)]) == 2
    assert not result.exists()


def test_native_import_action_uses_single_revision(take, tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMainWindow
    from tunemoves.desktop.app import main as desktop_main

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["take-import-test"])
    original = save_project(new_project("Session"), tmp_path / "session.tunemoves.json")
    receipt, _, _ = take
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *_: (str(receipt), "")))
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *_, **_kw: ("960", True)))

    def exercise(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        try:
            menu = window.menuBar().actions()[0].menu()
            action, = [a for a in menu.actions() if "Import generated" in a.text()]
            action.trigger()
            project = window.controller.project
            assert project.revision == 1
            clip, = track_clips(project.tracks[0])
            assert clip.start_tick == 960
            window.edit({"type": "undo"})
            assert not window.controller.project.tracks
        finally:
            window.controller.open(original)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert desktop_main([str(original)]) == 0


@pytest.mark.parametrize("legacy", [False, True])
def test_cross_track_preserves_clip_identity_and_generated_origin(take, legacy):
    from tunemoves.core.arrangement import CLIPS
    from tunemoves.core.commands import CommandError

    receipt, audio, _ = take
    wav_before = audio.read_bytes()
    verified = inspect_take(receipt)
    session = ProjectSession(new_project("Transfer take"))
    source = session.apply(verified.import_command(480), expected_revision=0)
    if legacy:
        data = source.to_dict()
        data["tracks"][0]["metadata"][CLIPS][0].pop("generated_take")
        source = type(source).from_dict(data)
        session = ProjectSession(source)
    current = session.apply({"type": "add_track", "name": "MIDI"}, expected_revision=source.revision)
    current = session.apply({"type": "add_audio_track", "name": "Alternate"},
                            expected_revision=current.revision)
    left, midi, right = current.tracks
    clip, = track_clips(left)
    cmd = {"type": "move_audio_clip", "track_id": left.id, "clip_id": clip.id,
           "target_track_id": right.id, "start_tick": 1530}
    schema = Path(__file__).resolve().parents[1] / "schemas/command.schema.json"
    Draft202012Validator(json.loads(schema.read_text(encoding="utf-8"))).validate(cmd)
    for wrong in ({"target_track_id": midi.id}, {"target_track_id": left.id},
                  {"start_tick": 2**53 - 1}, {"start_tick": -1}):
        with pytest.raises((CommandError, ValueError)):
            session.apply({**cmd, **wrong}, expected_revision=current.revision)
        assert session.project.to_dict() == current.to_dict()
    with pytest.raises(RevisionConflictError):
        session.apply(cmd, expected_revision=current.revision - 1)
    moved = session.apply(cmd, expected_revision=current.revision)
    assert moved.revision == current.revision + 1
    assert moved.assets == current.assets and track_clips(moved.tracks[0]) == []
    assert CLIPS in moved.tracks[0].metadata
    moved_clip, = track_clips(moved.tracks[2])
    assert moved_clip.to_dict() == {**clip.to_dict(), "start_tick": 1530,
                                   "generated_take": verified.origin}
    assert "generated_take" not in project_snapshot(moved)["lanes"][2]["audio_clips"][0]
    undone = session.undo(expected_revision=moved.revision)
    assert track_clips(undone.tracks[0]) == [clip] and not track_clips(undone.tracks[2])
    assert track_clips(session.redo(expected_revision=undone.revision).tracks[2]) == [moved_clip]
    assert audio.read_bytes() == wav_before
