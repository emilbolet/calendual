"""Minimal client for the Infomaniak REST API (calendar, contacts, kMeet).

Endpoints follow Infomaniak's own open-source calendar client
(github.com/Infomaniak/mcp-server-calendar) and the kMeet "plan a conference" API.
Dates are sent as wall-clock "Y-m-d H:i:s" strings in the given time zone.
"""

import json
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request

from . import __version__
from .config import API_BASE


class ApiError(Exception):
    def __init__(self, message, status=None, body=None):
        super().__init__(message)
        self.status = status
        self.body = body


class NetworkError(ApiError):
    """No connection / timeout: the app is offline."""


class AuthError(ApiError):
    """Token missing, wrong or lacking a scope."""


class NotFound(ApiError):
    pass


def _error_message(raw, status):
    try:
        js = json.loads(raw)
        err = js.get("error") or {}
        if isinstance(err, dict):
            msg = err.get("description") or err.get("code")
            if msg:
                return f"{msg} (HTTP {status})"
    except (ValueError, AttributeError):
        pass
    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
    return f"HTTP {status}: {text[:200]}"


class InfomaniakAPI:
    def __init__(self, token, base=None, timeout=25):
        self.token = token
        self.base = (base or API_BASE).rstrip("/")
        self.timeout = timeout

    # -- transport ---------------------------------------------------------
    def request(self, method, path, params=None, body=None):
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode(params, doseq=True)
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"Calendula/{__version__}",
        })
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            raw = e.read()
            msg = _error_message(raw, e.code)
            if e.code in (401, 403):
                raise AuthError(msg, e.code, raw) from None
            if e.code == 404:
                raise NotFound(msg, e.code, raw) from None
            if e.code >= 500 or e.code == 429:
                raise NetworkError(msg, e.code, raw) from None
            raise ApiError(msg, e.code, raw) from None
        except (urllib.error.URLError, socket.timeout, TimeoutError,
                ConnectionError, ssl.SSLError, OSError) as e:
            raise NetworkError(f"Cannot reach Infomaniak: {e}") from None
        if not raw:
            return {}
        try:
            js = json.loads(raw)
        except ValueError:
            raise ApiError("Unexpected (non-JSON) answer from Infomaniak") from None
        if isinstance(js, dict) and js.get("result") == "error":
            raise ApiError(_error_message(raw, 200), 200, raw)
        return js

    @staticmethod
    def _data(js):
        return js.get("data") if isinstance(js, dict) else js

    # -- account -----------------------------------------------------------
    def profile(self):
        return self._data(self.request("GET", "/2/profile")) or {}

    # -- calendars -----------------------------------------------------------
    def calendars(self):
        data = self._data(self.request("GET", "/1/calendar/pim/calendar"))
        if isinstance(data, dict):
            data = data.get("calendars", [])
        return data or []

    def events(self, calendar_id, start, end):
        """start/end: wall-clock strings 'Y-m-d H:i:s' in the profile time zone."""
        data = self._data(self.request("GET", "/1/calendar/pim/event", params={
            "calendar_id": calendar_id, "from": start, "to": end}))
        if isinstance(data, dict):
            data = data.get("events") or data.get("data") or []
        return data or []

    def event(self, event_id):
        return self._data(self.request("GET", f"/1/calendar/pim/event/{event_id}"))

    def create_event(self, body):
        return self._data(self.request("POST", "/1/calendar/pim/event", body=body))

    def update_event(self, event_id, body):
        return self._data(self.request("PUT", f"/1/calendar/pim/event/{event_id}", body=body))

    def delete_event(self, event_id, calendar_id, notify=False):
        body = {"notifyAttendees": True, "imip_request": True} if notify else None
        return self._data(self.request(
            "DELETE", f"/1/calendar/pim/event/{event_id}",
            params={"calendar_id": calendar_id}, body=body))

    # -- contacts ------------------------------------------------------------
    def contacts(self):
        data = self._data(self.request("GET", "/1/calendar/pim/contact/all",
                                       params={"with": "emails"}))
        return data or []

    # -- kMeet -----------------------------------------------------------------
    def plan_kmeet(self, calendar_id, title, starting_at, ending_at, timezone,
                   options=None, hostname=None):
        """Create a kMeet room and its calendar event. Returns the API data dict
        (contains hostname, name -> room URL, and event_id)."""
        from .config import KMEET_HOST
        opts = {
            "subject": title,
            "start_audio_muted": False,
            "enable_recording": False,
            "enable_moderator_video": True,
            "start_audio_only": False,
            "lobby_enabled": False,
            "password_enabled": False,
            "e2ee_enabled": False,
        }
        opts.update(options or {})
        body = {
            "calendar_id": int(calendar_id),
            "starting_at": starting_at,
            "ending_at": ending_at,
            "timezone": timezone,
            "hostname": hostname or KMEET_HOST,
            "title": title,
            "options": opts,
        }
        return self._data(self.request("POST", "/1/kmeet/rooms", body=body)) or {}
