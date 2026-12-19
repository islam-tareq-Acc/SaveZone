"""One place for test paths: the repo moved sources into folders, and tests
should not guess from __file__ where a file lives."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXTENSION = ROOT / "src" / "extension"
ENGINE = ROOT / "src" / "engine"
LAUNCHERS = ROOT / "launchers"
LINUX = LAUNCHERS / "linux"
WINDOWS = LAUNCHERS / "windows"
DOCS = ROOT / "docs"
