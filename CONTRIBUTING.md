# Contributing to TuneMoves

TuneMoves is part of [DanceFlow](https://kieransimkin.co.uk/danceflow/), maintained
by [Kieran Simkin](https://kieransimkin.co.uk/). Start with [AGENTS.md](AGENTS.md),
[MODEL.md](MODEL.md) and [the development plan](docs/planning/All-in-One-Music-Tool-Development-Plan-2026-12-19.md).

## Set up

Use Python 3.12+ and uv. `python scripts/bootstrap.py --dev` preflights storage
and runs a locked dependency sync. Add `--desktop` or `--hosted` intentionally.
The base environment stays light; Stemlab, local model environments and native
instrument engines are separate installations.

For the UI, Node.js 24 and `python scripts/build_ui.py` reproduce the local
bundle from ui/package-lock.json. Do not copy the shared timeline implementation.

## Verify a change

```sh
uv run --locked --extra dev ruff check .
uv run --locked --extra dev python scripts/check.py -- tests/test_core.py
uv run --locked --extra dev python scripts/verify_repository.py
```

Choose tests for the changed behavior. The explicit full-suite command is
`python scripts/check.py --full-suite`; PowerShell users may use
`./scripts/Invoke-Tests.ps1 -FullSuite`. Build separately with
`python scripts/check.py --build`. `--installed` qualifies the installed wheel
without src/ injection. Review the [storage conventions](docs/repository-conventions.md)
before touching launchers, atomic writes or subprocess handling.

Add `--extra hosted` to both `uv sync` and `uv run` when qualifying the complete
suite. The optional hosted tests use the actual FlowProviders types with a
fixture client; they make no provider requests and need no API keys.

Pull requests should explain the concrete problem, the resulting behavior, test
evidence and limits. Preserve the user-selected hosted/analysis/timeline boundaries.
Source tests do not replace real instrument, audio-device, desktop or GPU checks.
Use original synthetic fixtures; do not commit private music or credentials.

## Versions and archives

Update pyproject.toml, src/tunemoves/__init__.py, CITATION.cff, codemeta.json,
CHANGELOG.md and the UI package metadata together, then refresh dependency locks
when needed. Run scripts/verify_repository.py to catch inconsistent identities.

Use scripts/make_archive.py for an initial source ZIP. The zip has one TuneMoves/
root and excludes .git, environments, caches and runtime content. Inspect the
manifest/checksum and qualify extraction into a path containing spaces.

The repository supplies CI but no automatic public publishing in this bootstrap.
Configure the actual repository, package ownership, trusted publishing and native
build/signing targets when the first release is ready. Preserve existing tags
and release assets; never overwrite them to repair an unqualified release.
