"""Preflight storage, then install the locked TuneMoves environment with uv."""
from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for extra in ("dev", "desktop", "hosted", "midi-devices"):
        parser.add_argument(f"--{extra}", action="store_true")
    args = parser.parse_args(argv)
    uv = shutil.which("uv")
    if uv is None:
        parser.error("uv is required. Install it using https://docs.astral.sh/uv/getting-started/installation/")
    if sys.version_info < (3, 12):
        parser.error("Run bootstrap with Python 3.12 or newer.")
    spec = importlib.util.spec_from_file_location(
        "_tunemoves_bootstrap_temp", ROOT / "src/tunemoves/platform/temporary.py")
    storage = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(storage)
    # Probe the actual checkout before dependency writes, without changing ACLs.
    with storage.TemporaryDirectory(prefix="tm-setup-probe-", dir=ROOT):
        pass
    owner = storage.TemporaryDirectory(prefix="tm-setup-")
    with owner:
        env = owner.environment()
        env["UV_LINK_MODE"] = "copy"
        command = [uv, "sync", "--locked", "--link-mode", "copy"]
        for extra in ("dev", "desktop", "hosted", "midi-devices"):
            if getattr(args, extra.replace("-", "_")):
                command += ["--extra", extra]
        print("TuneMoves setup: storage preflight passed; syncing locked dependencies.", flush=True)
        result = subprocess.run(command, cwd=ROOT, env=env).returncode
    if result == 0:
        print("TuneMoves setup complete. Run uv run --locked tunemoves doctor.")
    return result


if __name__ == "__main__":
    raise SystemExit(main())
