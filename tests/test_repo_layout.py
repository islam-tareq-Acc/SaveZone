"""The repo layout stays professional: sources live in folders, not the root."""
from tests.paths import DOCS, ENGINE, EXTENSION, LINUX, WINDOWS, ROOT

ALLOWED_ROOT = {
    "README.md", "README.en.md", "PRIVACY.md", "LICENSE", "NOTICE.txt", "AGENTS.md",
    ".gitignore", ".dockerignore", "Dockerfile", "pyproject.toml", "uv.lock",
    "pytest.ini", "requirements-windows.txt",
}
RUNTIME_ARTIFACTS = {
    "engine.log", "engine.pid", "engine.lock", "engine.alert", "restart.log",
    "SaveZone-report.txt",
}


def test_root_keeps_only_project_metadata():
    top = {p.name for p in ROOT.iterdir()
           if p.is_file() and not p.name.startswith(".") and p.name not in RUNTIME_ARTIFACTS}
    assert top <= ALLOWED_ROOT, sorted(top - ALLOWED_ROOT)


def test_source_folders_exist():
    for path in [EXTENSION / "manifest.json", ENGINE / "server.py",
                 LINUX / "run_engine.sh", WINDOWS / "windows.ps1",
                 ROOT / "tools" / "build_extension.py", DOCS / "START_HERE_AR.html"]:
        assert path.is_file(), path


def test_e2e_drivers_live_under_tests_e2e():
    assert not list((ROOT / "tests").glob("e2e_*")), "e2e drivers belong in tests/e2e/"
    assert (ROOT / "tests" / "e2e" / "e2e_sequence.js").is_file()


def test_windows_workflow_parses_the_moved_powershell_launchers():
    workflow = (ROOT / ".github" / "workflows" / "windows-runtime.yml").read_text(encoding="utf-8")
    assert "Get-ChildItem launchers\\windows\\*.ps1" in workflow
    assert "Get-ChildItem *.ps1" not in workflow, "a root glob matches nothing after the move"
