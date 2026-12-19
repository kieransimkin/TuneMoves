#!/usr/bin/env python3
"""Build the pinned offline FluidSynth test engine into an explicit owned prefix.

Linux CI utility only: the application never invokes this script, downloads an
engine or installs a sample bank. System build dependencies must already exist.
The executable links the pinned FluidSynth library statically, so an older
system libfluidsynth cannot mask the version being qualified.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import tarfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
COMMIT = "8a76c4f8c1cfa1476bbb3106dbfae5a6fc047fff"
SOURCE_URL = f"https://codeload.github.com/FluidSynth/fluidsynth/tar.gz/{COMMIT}"
SOURCE_SHA256 = "0c164d76c5f7496346943e79bbb799ac875da0fc8d3dd87afcd68b036a2855d1"
VERSION = "2.4.4"


def extract_source(archive_path: Path, target: Path) -> Path:
    """Extract ordinary source entries only; never create archive-provided links."""
    expected = "fluidsynth-" + COMMIT
    with tarfile.open(archive_path, "r:gz") as archive:
        ordinary = []
        for member in archive.getmembers():
            parts = PurePosixPath(member.name).parts
            if not parts or parts[0] != expected or ".." in parts or member.name.startswith("/"):
                raise ValueError("Pinned source archive contains an unsafe member path.")
            if member.issym() or member.islnk():
                # Upstream contains two Unicode SoundFont-test aliases. They are
                # irrelevant to compilation and TuneMoves uses its own fixture.
                continue
            if not (member.isfile() or member.isdir()):
                raise ValueError("Pinned source archive contains a special-file entry.")
            ordinary.append(member)
        archive.extractall(target, members=ordinary, filter="data")
    return target / expected


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", type=Path, required=True,
                        help="New output directory, normally inside RUNNER_TEMP")
    args = parser.parse_args()
    if sys.platform != "linux":
        raise SystemExit("This pinned qualification builder currently targets Linux CI only.")
    prefix = args.prefix.expanduser().absolute()
    if prefix.exists() or prefix.is_symlink():
        raise SystemExit(f"Refusing to replace an existing native-test prefix: {prefix}")
    commands = {name: shutil.which(name) for name in ("cmake", "ninja", "pkg-config", "cc")}
    if missing := [name for name, command in commands.items() if command is None]:
        raise SystemExit("Missing build tools: " + ", ".join(missing))
    prefix.parent.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(ROOT / "src"))
    from tunemoves.platform.process import run_process
    from tunemoves.platform.temporary import TemporaryDirectory

    scratch = TemporaryDirectory(dir=prefix.parent, prefix="tm-fluid-build-")
    with scratch as folder:
        work = Path(folder)
        environment = scratch.environment()

        def run(command, timeout=1200):
            print("Running:", " ".join(str(item) for item in command), flush=True)
            response = run_process(command, cwd=work, env=environment,
                                   timeout_seconds=timeout, tail_bytes=65_536)
            if response.output_tail:
                print(response.output_tail, flush=True)
            if response.returncode:
                raise RuntimeError(f"Native qualification build failed with code {response.returncode}.")
            return response

        run([commands["pkg-config"], "--modversion", "glib-2.0", "gthread-2.0", "sndfile"], 30)
        archive_path = work / "source.tar.gz"
        digest = hashlib.sha256()
        size = 0
        with urllib.request.urlopen(SOURCE_URL, timeout=60) as response, archive_path.open("xb") as output:
            while chunk := response.read(1024 * 1024):
                size += len(chunk)
                if size > 20 * 1024 * 1024:
                    raise ValueError("Pinned source archive exceeds the expected download bound.")
                digest.update(chunk)
                output.write(chunk)
        if digest.hexdigest() != SOURCE_SHA256:
            raise ValueError("FluidSynth source archive SHA-256 does not match its reviewed pin.")
        source = extract_source(archive_path, work / "source")
        build, stage = work / "build", work / "install"
        options = ["-DCMAKE_BUILD_TYPE=Release", "-DBUILD_SHARED_LIBS=OFF",
                   "-Denable-aufile=ON", "-Denable-libsndfile=ON", "-Denable-floats=OFF",
                   f"-DCMAKE_INSTALL_PREFIX={prefix}"]
        disabled = ("alsa", "dbus", "jack", "ladspa", "libinstpatch", "midishare", "network",
                    "oss", "portaudio", "pulseaudio", "pipewire", "readline", "sdl2", "sdl3",
                    "systemd", "openmp", "opensles", "oboe")
        options += [f"-Denable-{feature}=OFF" for feature in disabled]
        run([commands["cmake"], "-S", source, "-B", build, "-G", "Ninja", *options])
        run([commands["cmake"], "--build", build, "--target", "fluidsynth", "libfluidsynth", "--parallel", "2"])
        run([commands["cmake"], "--install", build, "--prefix", stage])
        binary = stage / "bin" / "fluidsynth"
        version = run([binary, "--version"], 30).output_tail
        observed = re.findall(r"FluidSynth (?:runtime|executable) version ([0-9][^\s]*)", version)
        if observed != [VERSION, VERSION]:
            raise RuntimeError(f"Expected pinned executable/runtime {VERSION}; observed {observed}.")
        receipt = {"source_url": SOURCE_URL, "source_commit": COMMIT,
                   "source_archive_sha256": SOURCE_SHA256, "cmake_options": options,
                   "runtime_versions": observed,
                   "executable_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
                   "purpose": "TuneMoves original-fixture offline qualification; no sample bank installed"}
        (stage / "build-receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        # The complete staged prefix publishes only after build/version validation.
        if prefix.exists() or prefix.is_symlink():
            raise FileExistsError(f"Native-test prefix appeared during build: {prefix}")
        stage.rename(prefix)
    print(f"Pinned FluidSynth test executable: {prefix / 'bin' / 'fluidsynth'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
