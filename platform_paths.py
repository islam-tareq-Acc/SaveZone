"""OS-aware settings/download locations without any third-party dependency."""
import os
from pathlib import Path


def settings_dir() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming")) / "SaveZone"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "savezone"


def state_dir() -> Path:
    """Machine-local state, as opposed to settings.

    The session cookie file belongs here: it is data that changes constantly,
    and on Windows it must not travel with a roaming profile.
    """
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")
        return Path(base) / "SaveZone"
    return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "savezone"


def downloads_dir() -> Path:
    if os.name == "nt":
        # Windows stores redirected/OneDrive Downloads here under its Known Folder ID.
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
                value, _ = winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")
            if value:
                return Path(os.path.expandvars(value)).expanduser().resolve()
        except (OSError, ImportError, ValueError):
            pass
    return (Path.home() / "Downloads").resolve()
