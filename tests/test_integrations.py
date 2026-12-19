"""Integration contracts without hosted inference, model downloads or hardware."""

from dataclasses import replace
import json
from pathlib import Path
import sys

import pytest

from tunemoves.core import MidiEvent, TempoChange, Track, new_project
from tunemoves.integrations.hosted import HostedJobs, inference_request
from tunemoves.integrations.stemlab import StemlabBridge
from tunemoves.integrations.timeline import project_snapshot


@pytest.fixture
def fp():
    # The base/core installation remains usable without the hosted extra.
    return pytest.importorskip("flowproviders")


@pytest.fixture
def hosted(fp, tmp_path):
    queued = fp.InferenceResult(
        "elevenlabs", "music_generation", model="fixture-model", status="queued",
        job_id="already-submitted-42", metadata={"poll_cursor": "first"},
    )
    class Client:
        def __init__(self):
            self.calls = []
            self.wait_impl = None

        def submit(self, request):
            assert isinstance(request, fp.InferenceRequest)
            self.calls.append(("submit", request))
            return queued

        def wait(self, result, **options):
            assert isinstance(result, fp.InferenceResult)
            self.calls.append(("wait", result, options))
            return self.wait_impl(result, **options)

        def cancel(self, result):
            self.calls.append(("cancel", result))
            return replace(result, status="cancelled")

        def download(self, artifact, destination, **options):
            assert isinstance(artifact, fp.Artifact)
            self.calls.append(("download", artifact, destination, options))
            destination.write_bytes(artifact.data)
            return destination

    client = Client()
    jobs = HostedJobs(client, tmp_path / "private journal.json", artifact_hosts=("cdn.example.test",))
    request = inference_request("elevenlabs", "music_generation", "fixture-model",
                                inputs={"prompt": "Original short instrumental"},
                                parameters={"duration_seconds": 30, "seed": 7})
    return jobs, client, request, queued


def test_native_request_preserves_parameters_and_detaches_mutable_inputs(fp):
    inputs = {"prompt": "A bassline", "plan": {"sections": ["verse"]}}
    parameters = {"native_control": {"strength": 0.3}}
    request = inference_request("elevenlabs", "music_generation", "fixture-model",
                                inputs=inputs, parameters=parameters)
    inputs["plan"]["sections"].append("chorus")
    parameters["native_control"]["strength"] = 1
    assert isinstance(request, fp.InferenceRequest)
    assert request.inputs["plan"]["sections"] == ["verse"]
    assert request.parameters == {"native_control": {"strength": 0.3}}


def test_submit_is_journalled_and_restart_resumes_same_handle(hosted):
    jobs, client, request, queued = hosted
    assert jobs.submit(request) == queued
    saved = json.loads(jobs.journal.read_text(encoding="utf-8"))
    assert saved["flowproviders_result"]["job_id"] == queued.job_id
    restarted = HostedJobs(client, jobs.journal)
    finished = replace(queued, status="succeeded", output={"render": "complete"})
    def wait(result, *, timeout, cancelled, on_update):
        assert result.job_id == queued.job_id and timeout == 12
        assert cancelled() is False
        running = replace(result, status="running", metadata={"poll_cursor": "next"})
        on_update(running)
        assert restarted.read_result().status == "running"
        return finished
    client.wait_impl = wait
    assert restarted.resume(timeout=12, cancelled=lambda: False) == finished
    assert restarted.read_result() == finished
    assert [call[0] for call in client.calls] == ["submit", "wait"]
    with pytest.raises(FileExistsError):
        restarted.submit(request)
    assert [call[0] for call in client.calls].count("submit") == 1


def test_generic_wait_failure_does_not_roll_back_persisted_update(hosted):
    jobs, client, request, queued = hosted
    jobs.submit(request)
    latest = replace(queued, status="running", metadata={"poll_cursor": "latest"})
    def fail(result, *, on_update, **options):
        on_update(latest)
        raise RuntimeError("transport interrupted")
    client.wait_impl = fail
    with pytest.raises(RuntimeError, match="transport interrupted"):
        jobs.resume()
    assert jobs.read_result() == latest
    assert [call[0] for call in client.calls] == ["submit", "wait"]


def test_wait_failure_with_latest_result_persists_that_handle(hosted):
    jobs, client, request, queued = hosted
    jobs.submit(request)
    latest = replace(queued, status="running", metadata={"poll_cursor": "from-exception"})
    def fail(result, **options):
        error = RuntimeError("deadline reached")
        error.result = latest
        raise error
    client.wait_impl = fail
    with pytest.raises(RuntimeError):
        jobs.resume()
    assert jobs.read_result() == latest


def test_cancel_and_artifact_transfer_stay_in_flowproviders(hosted, fp, tmp_path):
    jobs, client, request, queued = hosted
    jobs.submit(request)
    cancelled = jobs.cancel()
    assert cancelled.status == "cancelled" and jobs.read_result() == cancelled
    artifact = fp.Artifact(data=b"fixture audio bytes", mime_type="audio/wav", kind="audio")
    finished = replace(queued, status="succeeded", artifacts=(artifact,))
    client.wait_impl = lambda result, **options: finished
    jobs.resume()
    restored_artifact = jobs.read_result().artifacts[0]
    assert restored_artifact.data == artifact.data
    target = tmp_path / "downloaded.wav"
    assert jobs.save_artifact(target) == target
    assert target.read_bytes() == artifact.data
    call = client.calls[-1]
    assert call[0] == "download" and call[-1] == {"allowed_hosts": ("cdn.example.test",)}
    with pytest.raises(FileExistsError):
        jobs.save_artifact(target)
    with pytest.raises(ValueError):
        jobs.save_artifact(tmp_path / "wrong-index.wav", index=3)


def test_stemlab_command_uses_real_module_contract_without_executing(tmp_path):
    source = tmp_path / "recording with spaces.wav"
    source.write_bytes(b"fixture")
    output = tmp_path / "new analysis"
    command = StemlabBridge(Path(sys.executable)).analyze_command(source, output, profile="practical")
    assert command == [str(Path(sys.executable).resolve()), "-m", "stemlab.cli", "analyze",
                       str(source.resolve()), "--output", str(output.resolve()),
                       "--profile", "practical", "--no-bootstrap"]
    assert not output.exists()
    output.mkdir()
    with pytest.raises(FileExistsError):
        StemlabBridge(Path(sys.executable)).analyze_command(source, output)
    with pytest.raises(ValueError, match="profile"):
        StemlabBridge(Path(sys.executable)).analyze_command(source, tmp_path / "other", profile="guess")
    with pytest.raises(FileNotFoundError):
        StemlabBridge(Path(sys.executable)).analyze_command(tmp_path / "missing.wav", tmp_path / "other")


def test_stemlab_environment_selects_separate_interpreter(tmp_path, monkeypatch):
    monkeypatch.setenv("STEMLAB_PYTHON", sys.executable)
    assert StemlabBridge().executable() == [str(Path(sys.executable).resolve()), "-m", "stemlab.cli"]
    monkeypatch.setenv("STEMLAB_PYTHON", str(tmp_path / "missing-python"))
    with pytest.raises(FileNotFoundError, match="Stemlab Python"):
        StemlabBridge().executable()


def test_timeline_note_ranges_follow_full_tempo_map_and_leave_events_unchanged():
    project = new_project("Tempo-crossing note")
    project.tempo_changes.append(TempoChange(480, 1_000_000))
    track = Track("Keys")
    track.add_note(60, 240, 480)
    track.add_note(64, 720, 240)
    project.tracks.append(track)
    before = project.to_dict()
    snapshot = project_snapshot(project)
    notes = snapshot["lanes"][0]["content"]["items"]
    assert [(note["start"], note["end"]) for note in notes] == [(0.25, 1.0), (1.0, 1.5)]
    assert snapshot["grid"][1]["time"] == 0.5 and snapshot["grid"][2]["time"] == 1.5
    assert snapshot["lanes"][0]["id"] == track.id
    assert project.to_dict() == before


def test_timeline_grid_is_bounded_without_truncating_project():
    project = new_project("Long reference grid")
    project.tracks.append(Track(events=[MidiEvent(480 * 10_000, {"type": "end_of_track"}, True)]))
    snapshot = project_snapshot(project)
    assert len(snapshot["grid"]) == 2048
    assert project.duration_ticks == 480 * 10_000
    assert snapshot["duration_seconds"] == 5000
