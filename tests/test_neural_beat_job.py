"""Run an installed neural detector explicitly and verify its claimed device."""
from dataclasses import replace
import json
from pathlib import Path

import pytest

from test_stemlab_beat_job import beat_job as beat_job
from test_reviewed_downbeats import downbeat_project as downbeat_project
from tunemoves.core.beat_grid import locked_clip
from tunemoves.integrations import stemlab_beat_job as worker
from tunemoves.platform.process import ProcessResult


def model_report(job, argv, *, actual_device="cpu", wrong_source=False):
    _, asset = locked_clip(job.project, job.track_id, job.clip_id)
    row = {"format": "stemlab.rhythm-evidence.v1", "input": {
        "name": "reference", "kind": "saved_model_result", "sha256": "a" * 64,
        "clock_basis": "original_audio_source_seconds_claimed_by_model",
        "metadata": {"source_sha256": "b" * 64 if wrong_source else asset.sha256,
                     "source_binding_status": "provided_by_detector",
                     "native_execution": {"detector": "beat_this", "device": actual_device,
                                          "checkpoint_sha256": "c" * 64,
                                          "frames": asset.frames, "channels": asset.channels,
                                          "sample_rate": asset.sample_rate}}},
        "hypotheses": [{"detector": "beat_this", "grid_seconds": [i / 2 for i in range(20)],
                        "downbeats": [0, 2, 4, 6, 8]}]}
    Path(argv[argv.index("--output") + 1]).write_text(json.dumps(
        {"format": "stemlab.rhythm-comparison.v1", "schema_version": 1, "source_reports": [row]}))
    return ProcessResult(0, "fixture", .125)


def test_cpu_is_explicit_and_estimates_are_bound_to_reference(beat_job, monkeypatch):
    job = replace(beat_job, detector="beat_this", device="cpu")

    def run(argv, **kwargs):
        assert argv[-2:] == ["--beat-this-device", "cpu"]
        assert "--input" not in argv and "--min-bpm" not in argv
        assert kwargs["env"]["HF_HUB_OFFLINE"] == "1"
        return model_report(job, argv)

    monkeypatch.setattr(worker, "run_process", run)
    result = job.run()
    assert result.evidence.candidates[0].downbeats == (0, 16000, 32000, 48000, 64000)
    receipt = json.loads(result.receipt.read_bytes())
    assert receipt["detector"] == "beat_this" and receipt["device"] == "cpu"
    assert receipt["downbeat_count"] == 5 and receipt["status"] == "completed"


@pytest.mark.parametrize("kind", ["wrong-source", "silent-fallback", "old-runtime"])
def test_wrong_identity_fallback_and_missing_command_never_open_review(beat_job, monkeypatch, kind):
    job = replace(beat_job, detector="beat_this")

    def run(argv, **kwargs):
        assert argv[-2:] == ["--beat-this-device", "cuda"]
        if kind == "old-runtime":
            return ProcessResult(2, "No such option: --beat-this", .125)
        device = "cpu" if kind == "silent-fallback" else "cuda"
        return model_report(job, argv, actual_device=device, wrong_source=kind == "wrong-source")

    monkeypatch.setattr(worker, "run_process", run)
    match = "already be installed" if kind == "old-runtime" else "bound to the selected WAV and detector"
    with pytest.raises(RuntimeError, match=match):
        job.run()
    data = json.loads((job.job_dir / "beat-analysis-job.json").read_bytes())
    assert data["status"] == "failed" and "candidate_count" not in data
