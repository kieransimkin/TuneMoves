"""Build a deterministic, source-only TuneMoves initial-commit ZIP.

Works before git init. ZIP_STORED avoids zlib-version differences. SOURCE_DATE_EPOCH
defaults to 2026-12-19 UTC; executable modes and BAT/CMD checkout endings are retained.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import stat
import tomllib
import zipfile

from check_checkout import ROOT, is_text, source_files


def archive_bytes(path: Path) -> bytes:
    data = path.read_bytes()
    if is_text(path, data):
        data = data.replace(b"\r\n", b"\n")
        if b"\r" in data:
            raise ValueError(f"Bare CR in source: {path}")
        if path.suffix.lower() in {".bat", ".cmd"}:
            data = data.replace(b"\n", b"\r\n")
    return data


def make_archive(root: Path, output: Path, epoch: int | None = None) -> dict:
    root = root.resolve()
    output = output.resolve()
    if epoch is None:
        epoch = int(os.environ.get("SOURCE_DATE_EPOCH", str(int(datetime(2026, 12, 19, tzinfo=timezone.utc).timestamp()))))
    instant = datetime.fromtimestamp(epoch, timezone.utc)
    if not 1980 <= instant.year <= 2107:
        raise ValueError("SOURCE_DATE_EPOCH must fit ZIP's 1980–2107 date range")
    timestamp = (*instant.timetuple()[:5], instant.second // 2 * 2)
    members = []
    hashes = []
    for path in source_files(root):
        relative = path.relative_to(root).as_posix()
        if relative == "ARCHIVE-SHA256SUMS.txt":
            continue
        data = archive_bytes(path)
        mode = 0o755 if path.suffix.lower() == ".sh" or path.stat().st_mode & 0o111 else 0o644
        members.append((relative, data, mode))
        hashes.append(f"{hashlib.sha256(data).hexdigest()}  {relative}\n")
    members.append(("ARCHIVE-SHA256SUMS.txt", "".join(hashes).encode(), 0o644))
    if not members or len(members) == 1:
        raise ValueError("No source files selected")
    output.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive output creation preserves any existing archive, including on failure.
    created = False
    try:
        with output.open("xb") as stream:
            created = True
            with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_STORED) as archive:
                for name, data, mode in sorted(members):
                    info = zipfile.ZipInfo("TuneMoves/" + name, timestamp)
                    info.create_system = 3
                    info.external_attr = (stat.S_IFREG | mode) << 16
                    info.compress_type = zipfile.ZIP_STORED
                    archive.writestr(info, data)
        digest = hashlib.sha256(output.read_bytes()).hexdigest()
    except BaseException:
        if created:
            output.unlink(missing_ok=True)
        raise
    return {"path": str(output), "files": len(members), "sha256": digest, "size_bytes": output.stat().st_size}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--epoch", type=int)
    args = parser.parse_args(argv)
    version = tomllib.loads((args.root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    output = args.output or args.root.parent / f"TuneMoves-{version}-initial.zip"
    result = make_archive(args.root, output, args.epoch)
    print(f"{result['sha256']}  {output.name}")
    print(f"{result['files']} members; {result['size_bytes']} bytes; {output.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
