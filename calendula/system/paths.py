"""Per-user folders for settings and data.

  linux    $XDG_CONFIG_HOME/calendula, $XDG_DATA_HOME/calendula  (~/.config, ~/.local/share)
  macos    ~/Library/Application Support/Calendula  (settings and data together, as Apple suggests)
  windows  %APPDATA%\\Calendula (settings, roams with the profile), %LOCALAPPDATA%\\Calendula (database, log)

XDG_CONFIG_HOME / XDG_DATA_HOME are honoured on every OS when set explicitly, so the mock-server runs and
tests can point the app at throw-away folders the same way everywhere.
"""

import os
from pathlib import Path

from . import OS


def _home(home):
    return Path(home) if home is not None else Path.home()


def config_dir(os_name=OS, env=None, home=None):
    env = os.environ if env is None else env
    if env.get("XDG_CONFIG_HOME"):
        return Path(env["XDG_CONFIG_HOME"]) / "calendula"
    if os_name == "macos":
        return _home(home) / "Library" / "Application Support" / "Calendula"
    if os_name == "windows":
        base = env.get("APPDATA")
        return (Path(base) if base else _home(home) / "AppData" / "Roaming") / "Calendula"
    return _home(home) / ".config" / "calendula"


def data_dir(os_name=OS, env=None, home=None):
    env = os.environ if env is None else env
    if env.get("XDG_DATA_HOME"):
        return Path(env["XDG_DATA_HOME"]) / "calendula"
    if os_name == "macos":
        return _home(home) / "Library" / "Application Support" / "Calendula"
    if os_name == "windows":
        base = env.get("LOCALAPPDATA")
        return (Path(base) if base else _home(home) / "AppData" / "Local") / "Calendula"
    return _home(home) / ".local" / "share" / "calendula"
