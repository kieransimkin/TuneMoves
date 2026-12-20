"""Run a bounded local beat job before opening an explicitly accepted review."""
import json
from pathlib import Path
import sys
from threading import Event
import time

import pytest

from test_reviewed_downbeats import downbeat_project as downbeat_project
from tunemoves.cli import main
from tunemoves.core import load_project, save_project
from tunemoves.core.beat_grid import locked_clip
from tunemoves.integrations import stemlab_beat_job as worker
from tunemoves.integrations.stemlab_beat_job import StemlabBeatJob
from tunemoves.platform.process import ProcessCancelled, ProcessResult, ProcessTimeout


def write_native(job, argv, *, empty=False, bad_source=False):
    _, asset = locked_clip(job.project, job.track_id, job.clip_id)
    result = {"format": "stemlab.rhythm-comparison.v1", "schema_version": 1, "source_reports": [
        {"format": "stemlab.rhythm-evidence.v1", "input": {"name": "reference", "kind": "audio",
         "clock_basis": "audio_source_seconds", "sha256": "0" * 64 if bad_source else asset.sha256,
         "metadata": {"sample_rate": asset.sample_rate, "frames": asset.frames, "channels": asset.channels}},
         "hypotheses": [] if empty else [{"detector": "classical", "grid_seconds": [i / 2 for i in range(20)]}]}
    ]}
    Path(argv[argv.index("--output") + 1]).write_text(json.dumps(result), encoding="utf-8")
    return ProcessResult(0, "fixture", .125)


@pytest.fixture
def beat_job(downbeat_project, monkeypatch):
    session, track, clip, report = downbeat_project
    monkeypatch.setattr(worker, "stemlab_argv", lambda **_: [sys.executable, "-m", "stemlab"])
    return StemlabBeatJob(session.project, track, clip, report.parent / "new-beat-job")


def test_cli_creates_verified_evidence_without_editing_project(beat_job, monkeypatch, capsys):
    owned = []

    def run(argv, *, cwd, env, timeout_seconds, cancelled):
        assert cwd == beat_job.job_dir and timeout_seconds == 300
        assert cancelled is None and "PYTHONPATH" not in env
        assert env["HF_HUB_OFFLINE"] == env["TRANSFORMERS_OFFLINE"] == "1"
        assert argv[-5:] == ["--min-bpm", "60", "--max-bpm", "200", "--no-plp"]
        _, asset = locked_clip(beat_job.project, beat_job.track_id, beat_job.clip_id)
        assert argv[argv.index("--input") + 1] == f"audio:reference={asset.path}"
        scratch = Path(env["TEMP"])
        assert scratch.parent == cwd and scratch.is_dir()
        owned.append(scratch)
        return write_native(beat_job, argv)

    monkeypatch.setattr(worker, "run_process", run)
    project = save_project(beat_job.project, beat_job.job_dir.parent / "score.json")
    before = project.read_bytes()
    args = ["beat-grid-analyze", str(project), str(beat_job.job_dir),
            "--track", beat_job.track_id, "--clip", beat_job.clip_id]
    assert main(args) == 0
    output = json.loads(capsys.readouterr().out)
    receipt = json.loads(Path(output["receipt"]).read_bytes())
    assert receipt["status"] == "completed" and receipt["candidate_count"] == 1
    assert Path(output["report"]).is_file() and receipt["report_sha256"] == output["report_sha256"]
    assert project.read_bytes() == before and all(not path.exists() for path in owned)
    assert main(args) == 2
    assert json.loads(Path(output["receipt"]).read_bytes()) == receipt


@pytest.mark.parametrize(("case", "status"), [
    ("empty", "no_grid"), ("wrong-source", "failed"), ("changed-source", "failed"),
    ("cancelled", "cancelled"), ("timeout", "timed_out"), ("nonzero", "failed")
])
def test_job_retains_diagnostics_and_never_publishes_partial_grids(beat_job, monkeypatch, case, status):
    def run(argv, **_):
        if case == "cancelled":
            raise ProcessCancelled("cancelled fixture")
        if case == "timeout":
            raise ProcessTimeout(15, "deadline fixture")
        if case == "nonzero":
            return ProcessResult(3, "StemLab command unavailable", 0)
        output = write_native(beat_job, argv, empty=case == "empty", bad_source=case == "wrong-source")
        if case == "changed-source":
            source = Path(locked_clip(beat_job.project, beat_job.track_id, beat_job.clip_id)[1].path)
            source.write_bytes(source.read_bytes()[:-1] + b"z")
        return output

    monkeypatch.setattr(worker, "run_process", run)
    if status == "no_grid":
        assert beat_job.run().evidence is None
    else:
        with pytest.raises(RuntimeError, match="Saved local diagnostics"):
            beat_job.run()
    data = json.loads((beat_job.job_dir / "beat-analysis-job.json").read_bytes())
    assert data["status"] == status and data.get("candidate_count", 0) == 0


@pytest.mark.parametrize("stale", [False, True])
def test_native_analysis_opens_review_only_for_current_project(beat_job, monkeypatch, stale):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QInputDialog, QMainWindow
    from tunemoves.desktop.app import main as desktop
    from tunemoves.desktop.beat_grid_review import BeatGridDialog
    from tunemoves.desktop.stemlab_job import StemlabJobDialog

    app = QApplication.instance() or QApplication(["local-beat-job-test"])
    saved = save_project(beat_job.project, beat_job.job_dir.parent / "native.json")
    release = Event()
    reviews = []
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: (args[3][0], True))
    def confirm(dialog):
        assert dialog.beat_reference[1:] == (beat_job.track_id, beat_job.clip_id)
        assert not dialog.source_button.isEnabled()
        dialog.job = beat_job
        return 1

    def work(argv, **kwargs):
        assert release.wait(5)
        return write_native(beat_job, argv)

    def review(dialog):
        reviews.append(dialog.evidence.digest)
        dialog.reject()
        return 0

    monkeypatch.setattr(StemlabJobDialog, "exec", confirm)
    monkeypatch.setattr(BeatGridDialog, "exec", review)
    monkeypatch.setattr(worker, "run_process", work)

    def exercise(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        try:
            window.beat_analysis_action.trigger()
            assert window.job_kind == "beat-analysis"
            if stale:
                assert window.edit({"type": "set_tempo", "tick": 0, "bpm": 80})
            release.set()
            deadline = time.monotonic() + 8
            while window.last_beat_analysis is None:
                assert time.monotonic() < deadline, window.statusBar().currentMessage()
                QTest.qWait(20)
            assert len(reviews) == (0 if stale else 1)
            assert load_project(saved).to_dict() == beat_job.project.to_dict()
            assert (beat_job.job_dir / "beat-analysis-job.json").is_file()
            if not stale:
                assert window.controller.project.to_dict() == beat_job.project.to_dict()
        finally:
            release.set()
            window.controller.open(saved)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert desktop([str(saved)]) == 0
