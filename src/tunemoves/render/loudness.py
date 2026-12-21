"""Read-only, source-bound WAV delivery measurements using local FFmpeg."""
from dataclasses import asdict, dataclass
import json
import math
import os
from pathlib import Path
import re
import shutil

from tunemoves.core.wave_source import open_source
from tunemoves.instruments.soundfont import file_sha256
from tunemoves.platform.process import ProcessCancelled, run_process

MAX_DURATION_SECONDS = 3600
MAX_FILE_BYTES = 2 * 1024**3
FILTER = "loudnorm=linear=false:print_format=json"
REPORT_KEYS = ("input_i", "input_tp", "input_lra", "input_thresh")


@dataclass(frozen=True)
class LoudnessReport:
    source: str
    sha256: str
    sample_rate: int
    channels: int
    frames: int
    encoding: str
    integrated_lufs: float | None
    true_peak_dbtp: float | None
    loudness_range_lu: float | None
    gate_threshold_lufs: float | None
    sample_peak_dbfs: float | None
    samples_at_or_beyond_rail: int
    ffmpeg_version: str

    @property
    def seconds(self):
        return self.frames / self.sample_rate

    def to_dict(self, *, target_lufs=None, ceiling_dbtp=None):
        result = {"format": "tunemoves.wav-loudness.v1", **asdict(self), "duration_seconds": self.seconds,
                  "analysis": "FFmpeg loudnorm input meters, native channel count; no audio output"}
        if target_lufs is not None or ceiling_dbtp is not None:
            result["comparison"] = compare_levels(self, target_lufs=target_lufs, ceiling_dbtp=ceiling_dbtp)
        return result

    def display(self):
        def level(value, unit):
            return "Not measured / below gate" if value is None else f"{value:.2f} {unit}"

        return chr(10).join([
            self.source,
            f"{self.seconds:.3f} s · {self.sample_rate:,} Hz · {self.channels} channel(s) · {self.encoding}",
            f"Integrated loudness: {level(self.integrated_lufs, 'LUFS')}",
            f"Estimated true peak: {level(self.true_peak_dbtp, 'dBTP')}",
            f"Sample peak: {level(self.sample_peak_dbfs, 'dBFS')}",
            f"Loudness range: {level(self.loudness_range_lu, 'LU')}",
            f"Samples at or beyond the digital rail: {self.samples_at_or_beyond_rail:,}",
            "", f"SHA-256: {self.sha256}", f"Meter: FFmpeg {self.ffmpeg_version}",
            "Read-only analysis. The source WAV was not changed.",
        ])


def _numeric(value, name, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"{name} must be between {low:g} and {high:g}.")
    return float(value)


def compare_levels(report, *, target_lufs=None, ceiling_dbtp=None):
    target = None if target_lufs is None else _numeric(target_lufs, "Target LUFS", -70, 0)
    ceiling = None if ceiling_dbtp is None else _numeric(ceiling_dbtp, "True-peak ceiling", -30, 0)
    result = {"target_lufs": target, "ceiling_dbtp": ceiling}
    if report.true_peak_dbtp is not None and ceiling is not None:
        result["estimated_peak_headroom_db"] = round(ceiling - report.true_peak_dbtp, 2)
    if target is not None and report.integrated_lufs is not None:
        gain = target - report.integrated_lufs
        result["estimated_gain_to_target_db"] = round(gain, 2)
        if report.true_peak_dbtp is not None:
            predicted = report.true_peak_dbtp + gain
            result["estimated_true_peak_after_gain_dbtp"] = round(predicted, 2)
            if ceiling is not None:
                result["gain_would_exceed_ceiling"] = round(predicted - ceiling, 6) > 0
    return result


def _parse_meter(tail):
    blocks = re.findall(r"\{[^{}]{1,4096}\}", tail)
    if not blocks:
        raise ValueError("FFmpeg did not return a complete loudness measurement.")
    try:
        meter = json.loads(blocks[-1])
        values = []
        for key in REPORT_KEYS:
            raw = meter[key]
            if raw == "-inf":
                values.append(None)
                continue
            if type(raw) not in (str, float, int) or not math.isfinite(float(raw)):
                raise ValueError("Invalid meter value.")
            values.append(float(raw))
        return values
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        raise ValueError("FFmpeg reported malformed or non-finite loudness values.") from error


def analyze_loudness(source, *, ffmpeg=None, timeout_seconds=300, expected_sha256=None, cancelled=None):
    """Scan a bounded local WAV; FFmpeg's normalized test output goes only to null."""
    path = Path(source).expanduser().resolve(strict=True)
    if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("Choose a local WAV no larger than 2 GiB.")

    def check():
        if cancelled is not None and cancelled():
            raise ProcessCancelled("WAV delivery check cancelled.")

    check()
    found = shutil.which(os.fspath(ffmpeg)) if ffmpeg is not None else shutil.which("ffmpeg")
    if found is None:
        raise ValueError("FFmpeg was not found. Install it locally and add it to PATH, or pass --ffmpeg.")
    executable = Path(found).resolve(strict=True)
    with open_source(path) as reader:
        rate, channels, frames, encoding = reader.format.identity()
        if frames > rate * MAX_DURATION_SECONDS:
            raise ValueError("WAV delivery check is limited to one hour.")
        digest = file_sha256(path, check=check)
        if expected_sha256 is not None and digest != expected_sha256:
            raise ValueError("This WAV no longer matches its render receipt.")
        peak, rails = 0.0, 0
        positive_rail = {"pcm16": 32767, "pcm24": 32768 - 1 / 256, "float32": 32768}[encoding]
        for first in range(0, frames, 65536):
            check()
            data = reader.mixer_samples(first, min(65536, frames - first))
            lo, hi = min(data), max(data)
            peak = max(peak, -lo, hi)
            if lo <= -32768 or hi >= positive_rail:
                rails += sum(sample <= -32768 or sample >= positive_rail for sample in data)

    env = {key: value for key, value in os.environ.items() if key.upper() != "FFREPORT"}
    env.update(AV_LOG_FORCE_NOCOLOR="1", LC_ALL="C")
    version = run_process([executable, "-version"], cwd=executable.parent, env=env,
                          timeout_seconds=10, cancelled=cancelled)
    match = re.search(r"^ffmpeg version ([^\s]+)", version.output_tail, re.MULTILINE)
    if version.returncode or match is None:
        raise RuntimeError("Could not verify the local FFmpeg executable and version.")
    analysis = run_process(
        [executable, "-hide_banner", "-nostdin", "-nostats", "-loglevel", "info", "-xerror",
         "-protocol_whitelist", "file,pipe", "-f", "wav", "-i", path, "-map", "0:a:0",
         "-af", FILTER, "-f", "null", "-"],
        cwd=executable.parent, env=env, timeout_seconds=timeout_seconds, cancelled=cancelled, tail_bytes=32768,
    )
    if analysis.returncode:
        raise RuntimeError(f"FFmpeg could not measure this WAV.{chr(10)}{analysis.output_tail[-2000:]}")
    values = _parse_meter(analysis.output_tail)
    if file_sha256(path, check=check) != digest:
        raise ValueError("The WAV changed during measurement. Run the check again.")
    sample_peak = round(20 * math.log10(peak / 32768), 4) if peak else None
    return LoudnessReport(str(path), digest, rate, channels, frames, encoding, *values,
                          sample_peak, rails, match.group(1))
