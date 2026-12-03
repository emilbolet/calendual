"""Two-way sync between the local database and Infomaniak.

Order of a sync round:
 1. refresh profile and calendar list
 2. push local changes (create / update / delete), oldest first
 3. pull events for the sync window and apply them (local pending changes win)
 4. detect events deleted on the server
 5. refresh contacts now and then

Updates are merged field by field against the last known server copy, so an
offline edit of the title and a web edit of the location both survive.
"""

import hashlib
import json
import logging
import threading
import time
from datetime import datetime, timedelta

from .api import InfomaniakAPI, ApiError, AuthError, NetworkError, NotFound
from .model import Event, random_kmeet_url, wall, local_aware

log = logging.getLogger(__name__)

PALETTE = ["#3584e4", "#2ec27e", "#e66100", "#9141ac", "#c01c28", "#1c71d8", "#f5c211", "#865e3c"]
MERGE_FIELDS = ("calendar_id", "title", "start", "end", "all_day", "tz", "location", "description",
                "rrule", "exdates", "attendees", "meet_url", "freebusy", "private")
PAST_DAYS = 180
FUTURE_DAYS = 540
CHUNK_DAYS = 28   # the real API refuses long from/to ranges (31 days ok, 92 not); 28 < any month


def raw_hash(obj):
    return hashlib.sha1(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def normalize_calendar(c, i):
    cid = c.get("id")
    name = c.get("name") or c.get("title") or c.get("display_name") or f"Calendar {cid}"
    color = c.get("color") or c.get("hex_color") or PALETTE[i % len(PALETTE)]
    if isinstance(color, str) and not color.startswith("#") and len(color) in (3, 6):
        color = "#" + color
    perm = str(c.get("permission") or c.get("right") or c.get("access") or "").lower()
    readonly = bool(c.get("is_readonly") or c.get("readonly") or c.get("read_only")) or \
        perm in ("read", "readonly", "read_only", "free_busy", "freebusy", "view")
    return {"id": cid, "name": name, "color": color,
            "is_default": bool(c.get("default") or c.get("is_default")),
            "writable": not readonly, "raw": c}


def merge(local, base, fresh):
    """Three-way merge: fields the user changed locally win, everything else
    takes the current server value."""
    out = fresh.copy()
    for f in MERGE_FIELDS:
        lv, bv = getattr(local, f), getattr(base, f)
        if lv != bv:
            setattr(out, f, lv)
    out.local_id = local.local_id
    out.reminder = local.reminder
    out.server_id = fresh.server_id
    if out.end <= out.start:
        out.end = out.start + (local.end - local.start)
    return out


class SyncEngine:
    def __init__(self, store, settings, token_getter, on_status=None, on_changed=None, api_factory=None):
        self.store = store
        self.settings = settings
        self.token_getter = token_getter
        self.on_status = on_status or (lambda s: None)
        self.on_changed = on_changed or (lambda: None)
        self.api_factory = api_factory or (lambda token: InfomaniakAPI(token))
        self.status = {"state": "idle", "message": "", "pending": store.pending_count(), "last_sync": None}
        self._cv = threading.Condition()
        self._wake_at = 0.0
        self._stop = False
        self._thread = None
        self._extra_ranges = set()
        self._verified = {}
        self._lock = threading.Lock()   # one sync at a time

    # -- control ------------------------------------------------------------------
    def start(self):
        self._thread = threading.Thread(target=self._run, name="calendula-sync", daemon=True)
        self._thread.start()

    def stop(self):
        with self._cv:
            self._stop = True
            self._cv.notify_all()

    def request(self, delay=0.0):
        with self._cv:
            when = time.time() + delay
            if self._wake_at == 0 or when < self._wake_at or self._wake_at < time.time():
                self._wake_at = when
            self._cv.notify_all()

    def request_range(self, start_date, end_date):
        """UI navigated outside the normal window: fetch those months too."""
        key = (start_date.replace(day=1), end_date)
        if key not in self._extra_ranges:
            self._extra_ranges.add(key)
            self.request()

    def _run(self):
        self._wake_at = time.time()
        while True:
            with self._cv:
                while not self._stop:
                    now = time.time()
                    if self._wake_at and now >= self._wake_at:
                        break
                    interval = max(1, int(self.settings.get("sync_interval") or 3)) * 60
                    timeout = (self._wake_at - now) if self._wake_at else interval
                    if not self._cv.wait(timeout=max(0.2, timeout)) and not self._wake_at:
                        self._wake_at = time.time()
                if self._stop:
                    return
                self._wake_at = 0.0
            self.sync_now()
            with self._cv:
                if not self._wake_at:
                    interval = max(1, int(self.settings.get("sync_interval") or 3)) * 60
                    self._wake_at = time.time() + interval

    def _set_status(self, state, message=""):
        self.status = {"state": state, "message": message, "pending": self.store.pending_count(),
                       "errors": len(self.store.error_rows()),
                       "last_sync": self.status.get("last_sync")}
        if state == "ok":
            self.status["last_sync"] = time.time()
        self.on_status(dict(self.status))

    # -- one round ------------------------------------------------------------------
    def sync_now(self):
        if not self._lock.acquire(blocking=False):
            return self.status
        try:
            token = self.token_getter()
            if not token:
                self._set_status("no-account", "Connect your Infomaniak account to start syncing.")
                return self.status
            api = self.api_factory(token)
            self._set_status("syncing", "Syncing…")
            rev = self.store.revision
            try:
                profile = api.profile()
                self.store.set_meta("profile", {k: profile.get(k) for k in ("email", "display_name", "preferences", "id")})
                tz = ((profile.get("preferences") or {}).get("timezone") or {}).get("name") or "UTC"
                self._sync_calendars(api)
                self._push(api)
                self._pull(api, tz)
                self._contacts(api)
                errs = self.store.error_rows()
                msg = f"{len(errs)} change(s) could not be saved" if errs else ""
                self._set_status("ok", msg)
            except AuthError as e:
                self._set_status("auth", f"Infomaniak refused the token: {e}")
            except NetworkError as e:
                log.info("offline: %s", e)
                self._set_status("offline", "Offline – changes are saved on this PC and will sync later.")
            except ApiError as e:
                log.exception("sync error")
                self._set_status("error", str(e))
            except Exception as e:  # never let the sync thread die
                log.exception("unexpected sync error")
                self._set_status("error", f"Unexpected error: {e}")
            if self.store.revision != rev:
                self.on_changed()
            return self.status
        finally:
            self._lock.release()

    def _sync_calendars(self, api):
        cals = [normalize_calendar(c, i) for i, c in enumerate(api.calendars()) if c.get("id") is not None]
        if cals:
            old = {(c["id"], c["name"], c["color"], c["writable"]) for c in self.store.calendars()}
            new = {(c["id"], c["name"], c["color"], c["writable"]) for c in cals}
            if old != new:
                self.store.replace_calendars(cals)

    # -- push ---------------------------------------------------------------------------
    def _push(self, api):
        for row in self.store.dirty_rows():
            ev = Store_row_event(row)
            try:
                if row["deleted"]:
                    if row["server_id"] is not None:
                        try:
                            api.delete_event(row["server_id"], row["calendar_id"], bool(row["notify"]))
                        except NotFound:
                            pass
                    self.store.remove(row["local_id"])
                elif row["server_id"] is None:
                    self._push_create(api, row, ev)
                else:
                    self._push_update(api, row, ev)
            except (AuthError, NetworkError):
                raise
            except ApiError as e:
                log.warning("server refused change to %r: %s", ev.title, e)
                self.store.set_error(row["local_id"], str(e))

    def _fetch(self, api, sid):
        try:
            raw = api.event(sid)
            return raw if isinstance(raw, dict) and raw.get("start") else None
        except NotFound:
            return None
        except ApiError:
            return None

    def _push_create(self, api, row, ev):
        notify = bool(row["notify"])
        km = json.loads(row["kmeet"]) if row["kmeet"] else None
        sid = None
        if km is not None and not ev.meet_url:
            start, end, tz = ev._api_times()
            try:
                res = api.plan_kmeet(ev.calendar_id, ev.title or "Meeting", start, end, tz, km.get("options"))
                if res.get("name"):
                    ev.meet_url = f"https://{res.get('hostname') or 'kmeet.infomaniak.com'}/{res['name']}"
                sid = res.get("event_id")
                self.store.set_meta("kmeet_warning", None)
            except NetworkError:
                raise
            except ApiError as e:
                log.warning("kMeet room API failed (%s); using a plain kMeet link", e)
                self.store.set_meta("kmeet_warning",
                                    "kMeet options could not be applied (does your token have the 'kmeet' scope?). "
                                    "A plain kMeet link was added instead.")
            if not ev.meet_url:
                ev.meet_url = random_kmeet_url()
        if sid:
            base = self._fetch(api, sid) or {}
            ev.server_id = sid
            api.update_event(sid, ev.to_api(base, notify))
        else:
            data = api.create_event(ev.to_api(None, notify))
            sid = data.get("id") if isinstance(data, dict) else data
            if sid is None:
                raise ApiError("Infomaniak did not return an id for the new event")
        fresh = self._fetch(api, sid)
        self.store.mark_synced(row["local_id"], sid, fresh, raw_hash(fresh) if fresh else None, row["modified"])

    def _push_update(self, api, row, ev):
        sid = row["server_id"]
        fresh_raw = self._fetch(api, sid)
        if fresh_raw is None:
            try:
                api.event(sid)
            except NotFound:
                # deleted on the server while edited here: re-create it
                log.info("event %s vanished on server, re-creating", sid)
                ev.server_id = None
                self._push_create(api, dict(row, server_id=None), ev)
                return
        fresh = Event.from_api(fresh_raw, ev.tz) if fresh_raw else ev.copy()
        if fresh.calendar_id is None:
            fresh.calendar_id = row["calendar_id"]
        base_raw = json.loads(row["server_raw"]) if row["server_raw"] else None
        base = Event.from_api(base_raw, ev.tz) if base_raw else fresh
        if base.calendar_id is None:
            base.calendar_id = fresh.calendar_id
        merged = merge(ev, base, fresh)
        if km := (json.loads(row["kmeet"]) if row["kmeet"] else None):
            if not merged.meet_url:
                merged.meet_url = random_kmeet_url()
        api.update_event(sid, merged.to_api(fresh_raw or base_raw or {}, bool(row["notify"])))
        after = self._fetch(api, sid)
        self.store.mark_synced(row["local_id"], sid, after, raw_hash(after) if after else None, row["modified"])

    # -- pull ---------------------------------------------------------------------------------
    def _windows(self):
        today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        start, end = today - timedelta(days=PAST_DAYS), today + timedelta(days=FUTURE_DAYS)
        ranges = [(start, end)]
        for a, b in self._extra_ranges:
            a = datetime.combine(a, datetime.min.time())
            b = datetime.combine(b, datetime.min.time())
            if a < start or b > end:
                ranges.append((a, b))
        return ranges

    def _pull(self, api, tz):
        cals = self.store.calendars()
        for cal in cals:
            self._pull_calendar(api, cal["id"], tz)

    def _pull_calendar(self, api, cal_id, tz):
        seen = {}
        main_window = None
        for a, b in self._windows():
            main_window = main_window or (a, b)
            cur = a
            while cur < b:
                nxt = min(cur + timedelta(days=CHUNK_DAYS), b)
                items = api.events(cal_id, wall(local_aware(cur), tz), wall(local_aware(nxt), tz))
                for it in items:
                    if isinstance(it, dict) and it.get("id") is not None:
                        seen.setdefault(it["id"], []).append(it)
                cur = nxt
        for sid, items in seen.items():
            first = items[0]
            recurring = len(items) > 1 or bool(first.get("rrule")) or bool(first.get("recurrence_id"))
            # The real list answer has no attendees: fetch the full event (only when it changed).
            if recurring or "attendees" not in first:
                h = "R" + raw_hash(sorted((json.dumps(i, sort_keys=True, default=str) for i in items)))
                row = self.store.by_server_id(sid)
                if row and (row["dirty"] or row["server_hash"] == h):
                    continue
                raw = self._fetch(api, sid)
                if raw is None:   # GET failed: keep the list copy for now, retry next pull
                    raw, h = first, ""
            else:
                h = raw_hash(first)
                raw = first
            ev = Event.from_api(raw, tz)
            if ev.calendar_id is None:
                ev.calendar_id = cal_id
            if ev.server_id is None:
                ev.server_id = sid
            self.store.apply_server(ev, raw, h)
        self._detect_deleted(api, cal_id, set(seen), main_window, tz)

    def _detect_deleted(self, api, cal_id, seen_ids, window, tz):
        a, b = window
        now = time.time()
        checked = 0
        for row in self.store.server_rows(cal_id):
            sid = row["server_id"]
            if row["dirty"] or sid in seen_ids:
                continue
            d = json.loads(row["data"])
            start = datetime.fromisoformat(d["start"])
            start_naive = start.replace(tzinfo=None) if start.tzinfo is None else \
                start.astimezone(local_aware(a).tzinfo).replace(tzinfo=None)
            if not d.get("rrule") and not (a <= start_naive < b):
                continue   # outside what we asked for: keep it
            if now - self._verified.get(sid, 0) < 3600 and d.get("rrule"):
                continue
            if checked >= 40:
                break
            checked += 1
            try:
                raw = api.event(sid)
            except NotFound:
                self.store.remove_server_id(sid)
                continue
            self._verified[sid] = now
            if isinstance(raw, dict) and raw.get("start"):
                ev = Event.from_api(raw, tz)
                if ev.calendar_id is None:
                    ev.calendar_id = cal_id
                self.store.apply_server(ev, raw, raw_hash(raw))

    def _contacts(self, api):
        last = self.store.meta("contacts_at", 0)
        if time.time() - last < 6 * 3600:
            return
        try:
            self.store.replace_contacts(api.contacts())
            self.store.set_meta("contacts_at", time.time())
        except (NetworkError, AuthError):
            raise
        except ApiError as e:
            log.warning("contacts not available: %s", e)


def Store_row_event(row):
    """Event object from a raw events-table row dict."""
    ev = Event.from_dict(json.loads(row["data"]), row["local_id"], row["server_id"])
    if ev.calendar_id is None:
        ev.calendar_id = row["calendar_id"]
    return ev
