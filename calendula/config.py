"""Paths, settings and local time zone helpers."""

import json
import os
import threading
from pathlib import Path
from zoneinfo import ZoneInfo


def _xdg(var, default):
    return Path(os.environ.get(var) or (Path.home() / default))


CONFIG_DIR = _xdg("XDG_CONFIG_HOME", ".config") / "calendula"
DATA_DIR = _xdg("XDG_DATA_HOME", ".local/share") / "calendula"
SETTINGS_FILE = CONFIG_DIR / "settings.json"
DB_FILE = DATA_DIR / "calendula.sqlite3"
LOG_FILE = DATA_DIR / "calendula.log"

API_BASE = os.environ.get("CALENDULA_API_BASE", "https://api.infomaniak.com").rstrip("/")
KMEET_HOST = "kmeet.infomaniak.com"
TOKEN_HELP = "https://faq.infomaniak.com/2582"   # Infomaniak guide: create an API token
MANAGER_URL = "https://manager.infomaniak.com"
TOKEN_SCOPES = "workspace:calendar, user_info, kmeet"

DEFAULTS = {
    "default_reminder": 10,        # minutes before timed events, -1 = none
    "sync_interval": 3,            # minutes
    "week_start": 0,               # 0 = Monday, 6 = Sunday
    "run_in_background": True,     # keep running for reminders when window is closed
    "start_at_login": False,
    "view": "week",
    "sidebar_width": 230,
    "window_size": [1200, 800],
    "default_calendar": None,
    "day_start_hour": 7,
}


def local_tz_name():
    tz = os.environ.get("TZ", "").lstrip(":")
    if tz and "/" in tz:
        return tz
    try:
        link = os.readlink("/etc/localtime")
        i = link.find("zoneinfo/")
        if i >= 0:
            return link[i + len("zoneinfo/"):]
    except OSError:
        pass
    try:
        name = Path("/etc/timezone").read_text().strip()
        if name:
            return name
    except OSError:
        pass
    return "UTC"


LOCAL_TZ_NAME = local_tz_name()
try:
    LOCAL_TZ = ZoneInfo(LOCAL_TZ_NAME)
except Exception:  # unknown zone name
    LOCAL_TZ_NAME = "UTC"
    LOCAL_TZ = ZoneInfo("UTC")


class Settings:
    """Small JSON-backed settings store (thread safe)."""

    def __init__(self, path=SETTINGS_FILE):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._data = dict(DEFAULTS)
        try:
            self._data.update(json.loads(self.path.read_text()))
        except (OSError, ValueError):
            pass

    def get(self, key):
        with self._lock:
            return self._data.get(key, DEFAULTS.get(key))

    def set(self, key, value):
        with self._lock:
            self._data[key] = value
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, indent=2))
            tmp.replace(self.path)


def ensure_dirs():
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
