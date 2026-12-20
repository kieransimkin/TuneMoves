"""Supervise StemLab's local classical beat comparison; never edit a project."""
from bisect import bisect_left
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil

from tunemoves.core.beat_grid import locked_clip
from tunemoves.core.project import Project
from tunemoves.core.timing import require_int
from tunemoves.platform.files import write_json_atomic
from tunemoves.platform.process import ProcessCancelled, ProcessTimeout, run_process
from tunemoves.platform.temporary import TemporaryDirectory
from .stemlab_beat_grid import MAX_REPORT_BYTES, Evidence, NoBeatGridError, _nonfinite, _object, read_evidence
from .stemlab_job import MAX_SOURCE, stemlab_argv


@dataclass(frozen=True, slots=True)
class BeatAnalysisResult:
    track_id: str
    clip_id: str
    report: Path
    receipt: Path
    report_sha256: str
    evidence: Evidence | None

    def to_dict(self):
        return {"track_id": self.track_id, "clip_id": self.clip_id, "report": str(self.report),
                "receipt": str(self.receipt), "report_sha256": self.report_sha256,
                "candidate_count": len(self.evidence.candidates) if self.evidence is not None else 0,
                "status": "completed" if self.evidence is not None else "no_grid"}


def _native_report(report, root, asset):
    if report.is_symlink() or report.resolve(strict=True) != root / report.name or not report.is_file():
        raise ValueError("StemLab did not write a regular report in the owned job folder.")
    with report.open("rb") as handle:
        content = handle.read(MAX_REPORT_BYTES + 1)
    if len(content) > MAX_REPORT_BYTES:
        raise ValueError("StemLab report exceeds the review size limit.")
    tree = json.loads(content, object_pairs_hook=_object, parse_constant=_nonfinite)
    if (not isinstance(tree, dict) or tree.get("format") != "stemlab.rhythm-comparison.v1"
            or type(tree.get("schema_version")) is not int or tree["schema_version"] != 1):
        raise ValueError("StemLab returned an unsupported rhythm comparison.")
    rows = tree.get("source_reports")
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise ValueError("Expected one native report for the selected audio.")
    source = rows[0].get("input")
    metadata = source.get("metadata") if isinstance(source, dict) else None
    if (rows[0].get("format") != "stemlab.rhythm-evidence.v1"
            or not isinstance(metadata, dict) or source.get("kind") != "audio"
            or source.get("name") != "reference" or source.get("clock_basis") != "audio_source_seconds"
            or source.get("sha256") != asset.sha256 or not isinstance(rows[0].get("hypotheses"), list)
            or (metadata.get("sample_rate"), metadata.get("channels"), metadata.get("frames"))
            != (asset.sample_rate, asset.channels, asset.frames)):
        raise ValueError("StemLab did not return rhythm evidence bound to the selected WAV.")
    return hashlib.sha256(content).hexdigest()


@dataclass(frozen=True, slots=True)
class StemlabBeatJob:
    project: Project
    track_id: str
    clip_id: str
    job_dir: Path
    python: Path | None = None
    launcher: Path | None = None
    min_bpm: int = 60
    max_bpm: int = 200
    timeout_seconds: int = 300

    def run(self, *, cancelled=None):
        def check():
            if cancelled is not None and cancelled():
                raise ProcessCancelled("StemLab beat analysis cancelled.")

        low = require_int(self.min_bpm, "minimum analysis BPM", 30, 299)
        high = require_int(self.max_bpm, "maximum analysis BPM", low + 1, 300)
        timeout = require_int(self.timeout_seconds, "beat analysis timeout seconds", 15, 1800)
        argv = stemlab_argv(python=self.python, launcher=self.launcher)
        clip, asset = locked_clip(self.project, self.track_id, self.clip_id)
        if not 3 * asset.sample_rate <= asset.frames <= 900 * asset.sample_rate:
            raise ValueError("StemLab beat analysis requires a 3–900 s reference WAV.")
        source = Path(asset.path)
        if source.stat().st_size > MAX_SOURCE:
            raise ValueError("The reference WAV exceeds the 512 MiB analysis limit.")
        check()
        source = asset.verify(check=check)
        job_dir = self.job_dir.expanduser().absolute()
        parent = job_dir.parent.resolve(strict=True)
        if not parent.is_dir() or shutil.disk_usage(parent).free < 64 * 1024**2:
            raise ValueError("Choose an existing output folder with at least 64 MiB free.")
        job_dir = parent / job_dir.name
        job_dir.mkdir(exist_ok=False)
        report = job_dir / "rhythm-comparison.json"
        receipt = job_dir / "beat-analysis-job.json"
        record = {"schema": "tunemoves.stemlab-beat-job.v1", "status": "running",
                  "source": str(source), "source_sha256": asset.sha256,
                  "track_id": self.track_id, "clip_id": self.clip_id,
                  "min_bpm": low, "max_bpm": high, "timeout_seconds": timeout}
        write_json_atomic(receipt, record, overwrite=False)
        flags = [*argv, "compare-beats", "--input", f"audio:reference={source}", "--output", str(report),
                 "--min-bpm", str(low), "--max-bpm", str(high), "--no-plp"]
        env = {key: value for key, value in os.environ.items()
               if key.upper() not in {"PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE"}}
        env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PYTHONUTF8="1", PYTHONNOUSERSITE="1")
        try:
            scratch = TemporaryDirectory(prefix="beat-tmp-", dir=job_dir)
            with scratch:
                process = run_process(flags, cwd=job_dir, env=scratch.environment(env),
                                      timeout_seconds=timeout, cancelled=cancelled)
            if process.returncode:
                raise RuntimeError(f"StemLab returned exit code {process.returncode}.\n{process.output_tail}")
            check()
            digest = _native_report(report, job_dir, asset)
            try:
                evidence = read_evidence(self.project, self.track_id, self.clip_id, report,
                                         expected_report=digest, check=check)
            except NoBeatGridError:
                asset.verify(check=check)
                evidence = None
            # Keep native candidate indexes; analyze the WAV, review within the clip trim.
            if evidence is not None and not any(
                bisect_left(row.samples, clip.source_end) - bisect_left(row.samples, clip.source_start) >= 3
                for row in evidence.candidates
            ):
                evidence = None
            check()
            result = BeatAnalysisResult(self.track_id, self.clip_id, report, receipt, digest, evidence)
        except (Exception, KeyboardInterrupt) as error:
            status = ("cancelled" if isinstance(error, (ProcessCancelled, KeyboardInterrupt)) else
                      "timed_out" if isinstance(error, ProcessTimeout) else "failed")
            write_json_atomic(receipt, {**record, "status": status, "error": str(error)[-16384:]})
            if isinstance(error, KeyboardInterrupt):
                raise
            raise RuntimeError(f"{error}\nSaved local diagnostics: {receipt}") from error
        write_json_atomic(receipt, {**record, **result.to_dict(), "elapsed_seconds": process.elapsed_seconds})
        return result
