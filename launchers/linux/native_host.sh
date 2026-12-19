#!/usr/bin/env bash
# Native messaging host launcher for Linux and macOS.
# Chrome starts this file. It runs native_host.py with the project venv when
# one exists, so the host works without anything installed globally.
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$DIR/../.." && pwd)"
export PATH="$PATH:/usr/local/bin:/opt/homebrew/bin:$HOME/.local/bin"
PY="$ROOT/.venv/bin/python"
if [ ! -x "$PY" ]; then
    PY="$(command -v python3 || true)"
fi
if [ -z "$PY" ]; then
    exit 1
fi
exec "$PY" -B "$ROOT/src/engine/native_host.py"
