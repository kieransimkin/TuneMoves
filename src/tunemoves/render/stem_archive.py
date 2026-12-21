"""Pack and verify an ordinary, portable, uncompressed mix-stem ZIP."""
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
import os
from pathlib import Path
import re
import shutil
import stat
from struct import error as StructError
from zipfile import BadZipFile, ZIP_STORED, ZipFile, ZipInfo

from tunemoves.core.bundle import _preflight_zip
from tunemoves.platform.files import publish_staged_file
from tunemoves.platform.temporary import TemporaryDirectory, allocate_file, ordinary_directory
from .project import _cancel
from .stem_verify import StemVerification, _member, _verify_streams, verify_mix_stems
from .stems import MANIFEST, MASTER, MAX_STEMS

MAX_ARCHIVE_PAYLOAD = 64 * 1024**3
MAX_HEADERS = 4 * 1024**2
COPY_BLOCK = 1024 * 1024
_NAME = re.compile(r"[0-9]{3}-(?:track|bus|master_delta)-[a-z0-9-]{1,36}\.wav\Z")


@dataclass(frozen=True)
class StemArchive:
    path: Path
    size: int
    verification: StemVerification

    def to_dict(self):
        report = self.verification.to_dict()
        report.pop("directory")
        return {**report, "archive": str(self.path), "archive_bytes": self.size}


def _folder_id(folder):
    if not ordinary_directory(folder):
        raise ValueError("Choose an ordinary folder, not a link or junction.")
    info = folder.lstat()
    return info.st_dev, info.st_ino


def _archive_index(archive):
    rows = archive.infolist()
    by_name = {}
    total = 0
    if not 3 <= len(rows) <= MAX_STEMS + 2:
        raise ValueError("The stem ZIP has an invalid number of members.")
    for row in rows:
        name = row.filename
        mode = stat.S_IFMT(row.external_attr >> 16)
        if (name != row.orig_filename or name in by_name or row.is_dir()
                or mode not in (0, stat.S_IFREG) or row.external_attr & 0x410
                or (name not in (MANIFEST, MASTER) and not _NAME.fullmatch(name))
                or row.compress_type != ZIP_STORED or row.flag_bits & ~0x808
                or row.file_size != row.compress_size or row.file_size <= 0):
            raise ValueError(f"Unexpected, duplicate or nonregular stem ZIP member: {name!r}.")
        total += row.file_size
        if total > MAX_ARCHIVE_PAYLOAD:
            raise ValueError("The stem ZIP exceeds the 64 GiB payload limit.")
        by_name[name] = row
    if MANIFEST not in by_name or MASTER not in by_name:
        raise ValueError("The stem ZIP lacks its manifest or reference master.")
    return by_name


@contextmanager
def _open_stem_archive(source):
    try:
        with _member(source.parent, _folder_id(source.parent), source.name) as (stream, size):
            if size > MAX_ARCHIVE_PAYLOAD + MAX_HEADERS:
                raise ValueError("The stem ZIP exceeds the 64 GiB payload limit.")
            try:
                _preflight_zip(stream, max_entries=MAX_STEMS + 2)
            except ValueError as error:
                raise ValueError("Invalid or excessive stem ZIP directory.") from error
            with ZipFile(stream, "r") as archive:
                yield archive, _archive_index(archive), size
    except (BadZipFile, StructError, NotImplementedError, EOFError) as error:
        raise ValueError("Invalid or damaged mix-stem ZIP.") from error


def _verify_open_archive(source, archive, index, cancelled):
    @contextmanager
    def member(name):
        row = index[name]
        with archive.open(row) as data:
            yield data, row.file_size

    def listed(expected):
        if set(index) != expected:
            raise ValueError("ZIP members disagree with the stem manifest's exact file list.")

    return _verify_streams(source, member, listed, cancelled)


def verify_stem_archive(source, *, cancelled=None):
    """Check the ZIP directly without extracting any members to disk."""
    source = Path(source).expanduser().absolute()
    _cancel(cancelled)
    with _open_stem_archive(source) as (archive, index, size):
        report = _verify_open_archive(source, archive, index, cancelled)
    return StemArchive(source, size, report)


def pack_stem_archive(folder, destination, *, cancelled=None):
    """Publish a new portable ZIP only after checked, equivalent staged readback."""
    folder = Path(folder).expanduser().absolute()
    destination = Path(destination).expanduser().absolute()
    if destination.suffix.lower() != ".zip" or destination.exists() or destination.is_symlink():
        raise ValueError("Choose a new .zip filename; no existing file will be overwritten.")
    source_id = _folder_id(folder)
    parent_id = _folder_id(destination.parent)
    if destination.resolve().is_relative_to(folder.resolve()):
        raise ValueError("Save the ZIP outside the source export folder.")
    original = verify_mix_stems(folder, cancelled=cancelled)
    if not original.within_one_lsb:
        raise ValueError("The mix-stem reconstruction differs by more than one PCM16 step; no ZIP was made.")
    payload = sum((folder / name).stat().st_size for name in original.members)
    if payload > MAX_ARCHIVE_PAYLOAD:
        raise ValueError("The stem export exceeds the 64 GiB payload limit.")
    if shutil.disk_usage(destination.parent).free < payload + MAX_HEADERS:
        raise ValueError("Not enough free disk space for the portable mix-stem ZIP.")
    _cancel(cancelled)
    file, temp = allocate_file(destination.parent, prefix="tm-stems-pack-", suffix=".tmp")
    try:
        with os.fdopen(file, "w+b") as stream, ZipFile(stream, "w", compression=ZIP_STORED, allowZip64=True) as archive:
            copied = 0
            for name in original.members:
                _cancel(cancelled)
                with _member(folder, source_id, name) as (source, size):
                    if copied + size > MAX_ARCHIVE_PAYLOAD:
                        raise ValueError("The stem export exceeds the 64 GiB payload limit.")
                    row = ZipInfo(name)
                    row.compress_type = ZIP_STORED
                    row.create_system = 3
                    row.external_attr = (stat.S_IFREG | 0o644) << 16
                    row.file_size = size
                    with archive.open(row, "w", force_zip64=True) as target:
                        remaining = size
                        while remaining:
                            _cancel(cancelled)
                            chunk = source.read(min(COPY_BLOCK, remaining))
                            if not chunk:
                                raise ValueError(f"Truncated export while packing: {name}.")
                            target.write(chunk)
                            remaining -= len(chunk)
                        if source.read(1):
                            raise ValueError(f"Export length changed while packing: {name}.")
                    copied += size
        checked = verify_stem_archive(temp, cancelled=cancelled)
        if checked.verification.manifest_sha256 != original.manifest_sha256 or not checked.verification.within_one_lsb:
            raise ValueError("The staged ZIP does not reproduce the verified source handoff.")
        if _folder_id(destination.parent) != parent_id:
            raise ValueError("The destination folder changed during packing.")
        _cancel(cancelled)
        publish_staged_file(temp, destination, overwrite=False)
        return StemArchive(destination, checked.size, checked.verification)
    finally:
        temp.unlink(missing_ok=True)


def _same_directory(folder, stamp):
    try:
        return _folder_id(folder) == stamp
    except (OSError, ValueError):
        return False


def _publish_restored_folder(stage, destination, names, *, windows=os.name == "nt"):
    if windows:
        # Python's Windows directory rename fails if the destination exists,
        # and both directories reside on the same destination filesystem.
        os.rename(stage, destination)
        return
    # POSIX rename may replace an existing empty directory. Reserve the new
    # name and use exclusive links, with the verified manifest committed last.
    destination.mkdir(exist_ok=False)
    stamp = _folder_id(destination)
    published = []
    try:
        for name in [*(name for name in names if name != MANIFEST), MANIFEST]:
            if not _same_directory(destination, stamp):
                raise ValueError("Restore destination changed during publication.")
            src = stage / name
            info = src.lstat()
            publish_staged_file(src, destination / name, overwrite=False)
            published.append((name, info.st_dev, info.st_ino))
    except BaseException:
        # Only remove files still identifiable as ours. Never remove other
        # contents or a replacement folder created by a concurrent process.
        if _same_directory(destination, stamp):
            for name, device, inode in reversed(published):
                with suppress(OSError):
                    path = destination / name
                    info = path.lstat()
                    if (info.st_dev, info.st_ino) == (device, inode):
                        path.unlink()
            with suppress(OSError):
                destination.rmdir()
        raise


@dataclass(frozen=True)
class RestoredStemFolder:
    directory: Path
    source: Path
    verification: StemVerification

    def to_dict(self):
        return {**self.verification.to_dict(), "directory": str(self.directory), "source_zip": str(self.source)}


def restore_stem_archive(source, destination, *, cancelled=None):
    """Restore only verified members to a new folder, without project import."""
    source = Path(source).expanduser().absolute()
    destination = Path(destination).expanduser().absolute()
    if destination.exists() or destination.is_symlink():
        raise ValueError("Choose a fresh folder; an existing destination will not be replaced.")
    parent_id = _folder_id(destination.parent)
    _cancel(cancelled)
    with TemporaryDirectory(dir=destination.parent, prefix="tm-stems-restore-") as scratch:
        stage = Path(scratch) / "handoff"
        stage.mkdir()
        with _open_stem_archive(source) as (archive, index, _):
            original = _verify_open_archive(source, archive, index, cancelled)
            if not original.within_one_lsb:
                raise ValueError("The archive mix differs by more than one PCM16 step; nothing was restored.")
            payload = sum(row.file_size for row in index.values())
            if shutil.disk_usage(stage).free < payload + MAX_HEADERS:
                raise ValueError("Not enough free disk space to restore the mix-stem ZIP.")
            for name in original.members:
                _cancel(cancelled)
                member = index[name]
                with archive.open(member) as reader, (stage / name).open("xb") as writer:
                    remaining = member.file_size
                    while remaining:
                        _cancel(cancelled)
                        data = reader.read(min(COPY_BLOCK, remaining))
                        if not data:
                            raise ValueError(f"Truncated stem ZIP member while restoring: {name}.")
                        writer.write(data)
                        remaining -= len(data)
                    if reader.read(1):
                        raise ValueError(f"Unexpected extra bytes while restoring: {name}.")
                    writer.flush()
                    os.fsync(writer.fileno())
        staged = verify_mix_stems(stage, cancelled=cancelled)
        if staged.manifest_sha256 != original.manifest_sha256 or not staged.within_one_lsb:
            raise ValueError("The staged folder does not reproduce the verified archive.")
        if not _same_directory(destination.parent, parent_id):
            raise ValueError("Restore destination parent changed before publication.")
        _cancel(cancelled)
        _publish_restored_folder(stage, destination, original.members)
    return RestoredStemFolder(destination, source, replace(staged, directory=str(destination)))
