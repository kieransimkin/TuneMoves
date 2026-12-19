"""Verify initial-source metadata, documentation links and research completeness."""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
from pathlib import Path
import re
import sys
import tomllib
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]


def confined(root: Path, name: str) -> Path:
    candidate = (root / name).resolve()
    if not candidate.is_relative_to(root.resolve()):
        raise ValueError(f"Path escapes source root: {name}")
    return candidate


def verify(root: Path) -> list[str]:
    errors = []
    metadata = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    version = metadata["project"]["version"]
    tree = ast.parse((root / "src/tunemoves/__init__.py").read_text(encoding="utf-8"))
    versions = [ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                and any(isinstance(target, ast.Name) and target.id == "__version__" for target in node.targets)]
    if versions != [version]:
        errors.append("Package __version__ does not match pyproject.toml")
    citation = (root / "CITATION.cff").read_text(encoding="utf-8")
    if not re.search(r"^version: " + re.escape(version) + r"$", citation, re.M):
        errors.append("CITATION.cff version does not match pyproject.toml")
    code = json.loads((root / "codemeta.json").read_text(encoding="utf-8"))
    if code.get("version") != version or code.get("name") != "TuneMoves":
        errors.append("codemeta.json identity/version does not match TuneMoves")
    ui = json.loads((root / "ui/package.json").read_text(encoding="utf-8"))
    semver = re.sub(r"a(\d+)$", r"-alpha.\1", version)
    semver = re.sub(r"b(\d+)$", r"-beta.\1", semver)
    semver = re.sub(r"rc(\d+)$", r"-rc.\1", semver)
    if ui.get("version") != semver or not ui.get("private"):
        errors.append("UI version or private-package metadata is inconsistent")
    readme = (root / "README.md").read_text(encoding="utf-8")
    for target in re.findall(r"\[[^\]]*\]\(([^\s)]+)(?:\s+[^)]*)?\)", readme):
        parsed = urlsplit(target)
        if parsed.scheme or parsed.netloc or not parsed.path:
            continue
        if not confined(root, unquote(parsed.path)).exists():
            errors.append(f"README local link does not exist: {target}")
    if re.search(r"(?:shields\.io/(?:pypi|github/actions)|badge[^\n]*build[-%20 ]passing)", readme, re.I):
        errors.append("Initial README must not claim an already published package or passing remote CI badge")
    docs = root / "docs"
    manifest = json.loads((docs / "source-manifest.json").read_text(encoding="utf-8"))
    documents = manifest.get("documents", [])
    if len(documents) != 3 or len({item["path"] for item in documents}) != 3:
        errors.append("Research manifest must contain the three distinct original reports")
    for item in documents:
        path = confined(docs, item["path"])
        data = path.read_bytes()
        if len(data) != item["size_bytes"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
            errors.append(f"Original research snapshot changed: {item['path']}")
    backlog = json.loads((docs / "planning/discovery-backlog.json").read_text(encoding="utf-8"))
    ids = [entry["id"] for entry in backlog["entries"]]
    expected = {f"D{i:02}" for i in range(1, 39)} | {f"P{i:02}" for i in range(1, 6)}
    if len(ids) != 43 or set(ids) != expected:
        errors.append("Discovery backlog must contain D01–D38 and P01–P05 exactly once")
    for name in ["LICENSE", "NOTICE", "uv.lock", "ui/package-lock.json", "src/tunemoves/web/index.html"]:
        if not (root / name).is_file():
            errors.append(f"Required repository artifact missing: {name}")
    return errors


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    try:
        errors = verify(args.root.resolve())
    except (OSError, ValueError, KeyError, SyntaxError) as exc:
        errors = [str(exc)]
    for error in errors:
        print(error, file=sys.stderr)
    if not errors:
        print("Repository metadata, local README links, 3 original reports and 43 discovery IDs verified.")
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
