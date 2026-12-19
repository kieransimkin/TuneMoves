#!/usr/bin/env bash
set -euo pipefail
repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
python_path="$repo_root/.venv/bin/python"
if [[ ! -x "$python_path" ]]; then
    echo "TuneMoves environment is missing. Run: python scripts/bootstrap.py --desktop" >&2
    exit 2
fi
exec "$python_path" -m tunemoves gui "$@"
