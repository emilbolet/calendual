"""Paths, settings and local time zone helpers."""

import json
import os
import threading
from pathlib import Path
from zoneinfo import ZoneInfo

from .system import paths, timezone

CONFIG_DIR = paths.config_dir()
DATA_DIR = paths.data_dir()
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


LOCAL_TZ_NAME = timezone.local_tz_name()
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
