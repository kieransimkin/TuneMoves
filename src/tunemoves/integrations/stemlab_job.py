"""Supervised local StemLab MIDI jobs; evidence is never applied automatically."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import shutil

from tunemoves.core.timing import require_int
from tunemoves.platform.files import write_json_atomic
from tunemoves.platform.process import ProcessCancelled, ProcessTimeout, run_process
from .stemlab_midi import _digest, _hash, _json, _local, _read, report_candidates, review

MODELS = {"basic_pitch": "Basic Pitch (pitched instruments)",
          "piano_transcription": "Piano Transcription (piano)",
          "transkun": "Transkun (piano)"}
MAX_SOURCE = 512 * 1024**2


def _trusted_file(path: Path, label: str) -> Path:
    path = path.expanduser().resolve(strict=True)
    if not path.is_file():
        raise ValueError(f"Choose a local {label} file.")
    return path


def stemlab_argv(*, python: Path | None = None, launcher: Path | None = None) -> list[str]:
    if python is not None and launcher is not None:
        raise ValueError("Choose either a StemLab Python or a PowerShell launcher, not both.")
    if python is None and launcher is None:
        if configured := os.environ.get("STEMLAB_LAUNCHER"):
            launcher = Path(configured)
        elif configured := os.environ.get("STEMLAB_PYTHON"):
            python = Path(configured)
    if launcher is not None:
        if os.name != "nt":
            raise ValueError("Use a StemLab Python on this platform.")
        script = _trusted_file(launcher, "StemLab launcher")
        if script.suffix.lower() != ".ps1":
            raise ValueError("The StemLab launcher must be a trusted .ps1 file.")
        shell = shutil.which("pwsh.exe") or shutil.which("powershell.exe")
        if not shell:
            raise FileNotFoundError("PowerShell was not found. Configure a StemLab Python instead.")
        return [str(Path(shell).resolve()), "-NoLogo", "-NoProfile", "-NonInteractive", "-File", str(script)]
    if python is not None:
        interpreter = _trusted_file(python, "StemLab Python interpreter")
        if os.name == "nt" and interpreter.suffix.lower() != ".exe":
            raise ValueError("Choose the StemLab environment's Python .exe.")
        return [str(interpreter), "-I", "-X", "utf8", "-m", "stemlab"]
    command = shutil.which("stemlab")
    if not command or os.name == "nt" and Path(command).suffix.lower() != ".exe":
        raise FileNotFoundError("Configure STEMLAB_LAUNCHER or STEMLAB_PYTHON, or install StemLab on PATH.")
    return [str(Path(command).resolve())]


def _cancel(callback):
    if callback is not None and callback():
        raise ProcessCancelled("StemLab transcription cancelled.")


def _identity(path: Path, cancelled) -> str:
    digest = hashlib.sha256()
    total = 0
    with path.open("rb") as source:
        while block := source.read(1024**2):
            _cancel(cancelled)
            total += len(block)
            if total > MAX_SOURCE:
                raise ValueError("Source exceeds the 512 MiB limit. Transcribe a shorter excerpt.")
            digest.update(block)
    if not total:
        raise ValueError("Choose a non-empty source audio file.")
    return digest.hexdigest()


def _verified_report(output: Path, source: Path, sha: str, model: str):
    output = output.resolve(strict=True)
    report = _local(output, "report.json")
    manifest = _local(output, "manifest.json")
    raw = _read(report, 8 * 1024**2)
    report_sha = _hash(raw)
    data = _json(raw)
    files = _json(_read(manifest, 8 * 1024**2)).get("files")
    entries = ([row for row in files if isinstance(row, dict) and row.get("path") == "report.json"]
               if isinstance(files, list) else [])
    if (len(entries) != 1 or entries[0].get("bytes") != len(raw)
            or entries[0].get("sha256") != report_sha):
        raise ValueError("StemLab's completed report does not match its file manifest.")
    rows = data.get("analyses")
    if (data.get("schema") != "stemlab.midi-analysis.v1" or data.get("status") != "completed"
            or data.get("models_requested") != [model] or data.get("source_sha256") != sha
            or not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict)):
        raise ValueError("StemLab did not return a completed report for the requested source and model.")
    row = rows[0]
    notes = require_int(row.get("note_count"), "StemLab note count", 0, 100_000)
    if (row.get("status") != "completed" or row.get("model") != model or row.get("source_sha256") != sha
            or row.get("source_model") != "source" or row.get("source_stem") != "master"):
        raise ValueError("StemLab's candidate does not match the requested source.")
    if notes:
        listed_sha, (candidate,) = report_candidates(report)
        if listed_sha != report_sha or _digest(candidate.sha) != sha:
            raise ValueError("The report changed during result verification.")
        checked = review(report, source, candidate.index, expected_report=report_sha)
        if checked.note_count != notes:
            raise ValueError("StemLab's candidate note count changed during verification.")
    else:
        # Silence is a valid result, but the claimed MIDI file must still exist and
        # match its native manifest. It is not advertised as an importable take.
        relative = row.get("files", {}).get("midi") if isinstance(row.get("files"), dict) else None
        midi = _local(output, relative)
        payload = _read(midi, 4 * 1024**2)
        entries = [item for item in files if isinstance(item, dict) and item.get("path") == relative]
        if (len(entries) != 1 or entries[0].get("bytes") != len(payload)
                or entries[0].get("sha256") != _hash(payload)):
            raise ValueError("StemLab's note-free MIDI does not match its file manifest.")
        from tunemoves.midi.files import decode_midi

        if any(track.notes() for track in decode_midi(payload, name=midi.name).tracks):
            raise ValueError("The note-free report disagrees with the native MIDI.")
    return report, report_sha, notes


@dataclass(frozen=True)
class StemlabJobResult:
    source: Path
    report: Path
    report_sha256: str
    receipt: Path
    model: str
    notes: int

    def to_dict(self):
        return {"source": str(self.source), "report": str(self.report),
                "report_sha256": self.report_sha256, "receipt": str(self.receipt),
                "model": self.model, "notes": self.notes}


@dataclass(frozen=True)
class StemlabJob:
    source: Path
    job_dir: Path
    model: str = "basic_pitch"
    timeout_seconds: int = 900
    python: Path | None = None
    launcher: Path | None = None
    backend_python: Path | None = None

    def run(self, *, cancelled=None) -> StemlabJobResult:
        if self.model not in MODELS:
            raise ValueError("Choose a supported installed StemLab MIDI model.")
        timeout = require_int(self.timeout_seconds, "transcription timeout seconds", 15, 1800)
        argv = stemlab_argv(python=self.python, launcher=self.launcher)
        source = _trusted_file(self.source, "source audio")
        job_dir = self.job_dir.expanduser().absolute()
        _cancel(cancelled)
        digest = _identity(source, cancelled)
        if not job_dir.parent.is_dir():
            raise ValueError("Choose an existing parent folder for the transcription job.")
        if shutil.disk_usage(job_dir.parent).free < 64 * 1024**2:
            raise ValueError("The transcription output volume needs at least 64 MiB free.")
        backend = (_trusted_file(self.backend_python, "backend Python interpreter")
                   if self.backend_python is not None else None)
        if backend is not None and os.name == "nt" and backend.suffix.lower() != ".exe":
            raise ValueError("Choose the MIDI model environment's Python .exe.")
        job_dir.mkdir(exist_ok=False)
        output = job_dir / "midi"
        receipt = job_dir / "transcription-job.json"
        record = {"schema": "tunemoves.stemlab-job.v1", "status": "running",
                  "source": str(source), "source_sha256": digest, "model": self.model,
                  "timeout_seconds": timeout, "device": "cpu" if self.model == "basic_pitch" else "auto"}
        write_json_atomic(receipt, record, overwrite=False)
        flags = [*argv, "midi", str(source), "--output", str(output), "--model", self.model,
                 "--target", "master", "--device", record["device"],
                 "--timeout", str(max(1, timeout - 5)), "--no-plots", "--strict"]
        if backend is not None:
            flags += ["--backend-python", f"{self.model}={backend}"]
        env = {key: value for key, value in os.environ.items()
               if key.upper() not in {"PYTHONHOME", "PYTHONPATH", "PYTHONUSERBASE"}}
        env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PYTHONUTF8="1", PYTHONNOUSERSITE="1")
        try:
            result = run_process(flags, cwd=job_dir, env=env, timeout_seconds=timeout, cancelled=cancelled)
            if result.returncode != 0:
                raise RuntimeError(f"StemLab returned exit code {result.returncode}.\n{result.output_tail}")
            _cancel(cancelled)
            if output.is_symlink() or output.resolve(strict=True).parent != job_dir.resolve(strict=True):
                raise ValueError("StemLab returned evidence outside the owned output directory.")
            if _identity(source, cancelled) != digest:
                raise ValueError("Audio changed during transcription; no candidate was accepted.")
            report, report_sha, notes = _verified_report(output, source, digest, self.model)
            _cancel(cancelled)
            final = StemlabJobResult(source, report, report_sha, receipt, self.model, notes)
        except (Exception, KeyboardInterrupt) as error:
            status = ("cancelled" if isinstance(error, (ProcessCancelled, KeyboardInterrupt)) else
                      "timed_out" if isinstance(error, ProcessTimeout) else "failed")
            write_json_atomic(receipt, {**record, "status": status, "error": str(error)[-16384:]})
            if isinstance(error, KeyboardInterrupt):
                raise
            raise RuntimeError(f"{error}\nSaved local diagnostics: {receipt}") from error
        write_json_atomic(receipt, {**record, **final.to_dict(),
                                    "status": "completed" if notes else "no_notes",
                                    "elapsed_seconds": result.elapsed_seconds})
        return final
