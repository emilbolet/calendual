"""Local SQLite database: the offline copy of your calendars plus pending changes."""

import json
import sqlite3
import threading
import time
from pathlib import Path

from .config import DB_FILE
from .model import Event

SCHEMA = """
CREATE TABLE IF NOT EXISTS calendars (
    id INTEGER PRIMARY KEY,
    name TEXT, color TEXT, is_default INTEGER DEFAULT 0,
    writable INTEGER DEFAULT 1, visible INTEGER DEFAULT 1, raw TEXT
);
CREATE TABLE IF NOT EXISTS events (
    local_id TEXT PRIMARY KEY,
    server_id INTEGER UNIQUE,
    calendar_id INTEGER,
    data TEXT NOT NULL,
    server_raw TEXT,
    server_hash TEXT,
    dirty INTEGER DEFAULT 0,
    deleted INTEGER DEFAULT 0,
    notify INTEGER DEFAULT 0,
    kmeet TEXT,
    error TEXT,
    modified REAL
);
CREATE INDEX IF NOT EXISTS events_cal ON events(calendar_id);
CREATE TABLE IF NOT EXISTS contacts (id INTEGER PRIMARY KEY, name TEXT, emails TEXT);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS fired (key TEXT PRIMARY KEY, at REAL);
"""


class _Rows(list):
    def fetchone(self):
        return self[0] if self else None

    def fetchall(self):
        return list(self)


class Store:
    def __init__(self, path=DB_FILE):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(SCHEMA)
        self.revision = 0   # bumped on every change, lets the UI cache occurrences

    def close(self):
        """Close the database (Windows will not delete or move a file that is still open)."""
        with self._lock:
            self._db.close()

    def _x(self, sql, args=()):
        """Run a statement and fetch its rows while holding the lock, so the
        sync thread and the UI thread never share a live cursor."""
        with self._lock:
            return _Rows(self._db.execute(sql, args).fetchall())

    def _changed(self):
        self.revision += 1

    # -- meta ---------------------------------------------------------------------
    def meta(self, key, default=None):
        row = self._x("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set_meta(self, key, value):
        self._x("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (key, json.dumps(value)))

    # -- calendars --------------------------------------------------------------
    def calendars(self):
        rows = self._x("SELECT * FROM calendars ORDER BY is_default DESC, name COLLATE NOCASE").fetchall()
        return [dict(r) for r in rows]

    def calendar(self, cal_id):
        row = self._x("SELECT * FROM calendars WHERE id=?", (cal_id,)).fetchone()
        return dict(row) if row else None

    def replace_calendars(self, cals):
        """cals: list of dicts with id, name, color, is_default, writable, raw."""
        with self._lock:
            visible = {r["id"]: r["visible"] for r in self._x("SELECT id, visible FROM calendars")}
            ids = [c["id"] for c in cals]
            self._x("BEGIN")
            try:
                for c in cals:
                    self._x("INSERT OR REPLACE INTO calendars(id, name, color, is_default, writable, visible, raw)"
                            " VALUES(?,?,?,?,?,?,?)",
                            (c["id"], c["name"], c["color"], int(c["is_default"]), int(c["writable"]),
                             visible.get(c["id"], 1), json.dumps(c.get("raw"))))
                if ids:
                    q = ",".join("?" * len(ids))
                    self._x(f"DELETE FROM calendars WHERE id NOT IN ({q})", ids)
                    self._x(f"DELETE FROM events WHERE calendar_id NOT IN ({q}) AND dirty=0", ids)
                self._x("COMMIT")
            except Exception:
                self._x("ROLLBACK")
                raise
        self._changed()

    def set_visible(self, cal_id, visible):
        self._x("UPDATE calendars SET visible=? WHERE id=?", (int(visible), cal_id))
        self._changed()

    # -- events -------------------------------------------------------------------
    @staticmethod
    def _row_event(r):
        ev = Event.from_dict(json.loads(r["data"]), r["local_id"], r["server_id"])
        ev.dirty = bool(r["dirty"])
        ev.deleted = bool(r["deleted"])
        ev.error = r["error"]
        ev.kmeet_pending = bool(r["kmeet"])
        return ev

    def events(self, include_deleted=False):
        sql = "SELECT * FROM events" + ("" if include_deleted else " WHERE deleted=0")
        return [self._row_event(r) for r in self._x(sql).fetchall()]

    def get(self, local_id):
        r = self._x("SELECT * FROM events WHERE local_id=?", (local_id,)).fetchone()
        return self._row_event(r) if r else None

    def row(self, local_id):
        r = self._x("SELECT * FROM events WHERE local_id=?", (local_id,)).fetchone()
        return dict(r) if r else None

    def by_server_id(self, server_id):
        r = self._x("SELECT * FROM events WHERE server_id=?", (server_id,)).fetchone()
        return dict(r) if r else None

    def server_rows(self, calendar_id):
        return [dict(r) for r in self._x(
            "SELECT local_id, server_id, data, dirty, server_hash FROM events "
            "WHERE calendar_id=? AND server_id IS NOT NULL", (calendar_id,)).fetchall()]

    def save_local(self, ev, notify=False, kmeet=None):
        """A change made in the app: stored now, sent to Infomaniak at next sync."""
        with self._lock:
            old = self._x("SELECT kmeet, notify FROM events WHERE local_id=?", (ev.local_id,)).fetchone()
            km = kmeet if kmeet is not None else (old["kmeet"] if old else None)
            if isinstance(km, dict):
                km = json.dumps(km)
            nt = int(bool(notify) or bool(old and old["notify"]))
            self._x("INSERT INTO events(local_id, server_id, calendar_id, data, dirty, deleted, notify, kmeet, error, modified)"
                    " VALUES(?,?,?,?,1,0,?,?,NULL,?)"
                    " ON CONFLICT(local_id) DO UPDATE SET calendar_id=excluded.calendar_id, data=excluded.data,"
                    " dirty=1, deleted=0, notify=excluded.notify, kmeet=excluded.kmeet, error=NULL, modified=excluded.modified",
                    (ev.local_id, ev.server_id, ev.calendar_id, json.dumps(ev.to_dict()), nt, km, time.time()))
        self._changed()

    def set_local_reminder(self, local_id, minutes):
        """Reminders live only on this PC, so changing one is not a sync change."""
        with self._lock:
            r = self._x("SELECT data FROM events WHERE local_id=?", (local_id,)).fetchone()
            if not r:
                return
            d = json.loads(r["data"])
            d["reminder"] = minutes
            self._x("UPDATE events SET data=? WHERE local_id=?", (json.dumps(d), local_id))
        self._changed()

    def delete_local(self, local_id, notify=False):
        with self._lock:
            r = self._x("SELECT server_id FROM events WHERE local_id=?", (local_id,)).fetchone()
            if r is None:
                return
            if r["server_id"] is None:
                self._x("DELETE FROM events WHERE local_id=?", (local_id,))
            else:
                self._x("UPDATE events SET deleted=1, dirty=1, notify=?, modified=? WHERE local_id=?",
                        (int(notify), time.time(), local_id))
        self._changed()

    def dirty_rows(self):
        return [dict(r) for r in self._x("SELECT * FROM events WHERE dirty=1 ORDER BY modified").fetchall()]

    def pending_count(self):
        return self._x("SELECT COUNT(*) FROM events WHERE dirty=1").fetchone()[0]

    def error_rows(self):
        return [dict(r) for r in self._x("SELECT local_id, data, error FROM events WHERE error IS NOT NULL").fetchall()]

    def apply_server(self, ev, raw, raw_hash):
        """Insert/update an event that came from Infomaniak. Local pending
        changes are never overwritten. Returns True if something changed."""
        with self._lock:
            r = self._x("SELECT local_id, data, dirty, server_hash FROM events WHERE server_id=?",
                        (ev.server_id,)).fetchone()
            if r is not None:
                if r["dirty"]:
                    return False
                if r["server_hash"] == raw_hash:
                    return False
                old = json.loads(r["data"])
                ev.local_id = r["local_id"]
                ev.reminder = old.get("reminder")
                self._x("UPDATE events SET calendar_id=?, data=?, server_raw=?, server_hash=?, error=NULL WHERE local_id=?",
                        (ev.calendar_id, json.dumps(ev.to_dict()), json.dumps(raw), raw_hash, ev.local_id))
            else:
                self._x("INSERT INTO events(local_id, server_id, calendar_id, data, server_raw, server_hash, dirty, modified)"
                        " VALUES(?,?,?,?,?,?,0,?)",
                        (ev.local_id, ev.server_id, ev.calendar_id, json.dumps(ev.to_dict()),
                         json.dumps(raw), raw_hash, time.time()))
        self._changed()
        return True

    def mark_synced(self, local_id, server_id, raw, raw_hash, modified_before):
        """After a successful push. If the user edited the event again while the
        request was running (modified changed), keep it dirty."""
        with self._lock:
            r = self._x("SELECT modified, data FROM events WHERE local_id=?", (local_id,)).fetchone()
            if r is None:
                return
            still_dirty = int(r["modified"] != modified_before)
            data = r["data"]
            if raw and raw.get("start") and not still_dirty:
                # take the server's view (e.g. kMeet url), keep local reminder
                from .model import Event as _E
                old = json.loads(data)
                ev = _E.from_api(raw, old.get("tz"))
                ev.reminder = old.get("reminder")
                if ev.calendar_id is None:
                    ev.calendar_id = old.get("calendar_id")
                data = json.dumps(ev.to_dict())
            self._x("UPDATE events SET server_id=?, data=?, server_raw=?, server_hash=?, dirty=?, kmeet=NULL,"
                    " notify=CASE WHEN ?=1 THEN notify ELSE 0 END, error=NULL WHERE local_id=?",
                    (server_id, data, json.dumps(raw) if raw else None, raw_hash, still_dirty,
                     still_dirty, local_id))
        self._changed()

    def set_error(self, local_id, message):
        self._x("UPDATE events SET error=? WHERE local_id=?", (message, local_id))
        self._changed()

    def remove(self, local_id):
        self._x("DELETE FROM events WHERE local_id=?", (local_id,))
        self._changed()

    def remove_server_id(self, server_id):
        self._x("DELETE FROM events WHERE server_id=? AND dirty=0", (server_id,))
        self._changed()

    def discard_local_change(self, local_id):
        """Throw away a change that the server keeps refusing."""
        with self._lock:
            r = self._x("SELECT server_id, server_raw FROM events WHERE local_id=?", (local_id,)).fetchone()
            if r is None:
                return
            if r["server_id"] is None:
                self._x("DELETE FROM events WHERE local_id=?", (local_id,))
            else:
                self._x("UPDATE events SET dirty=0, deleted=0, error=NULL, kmeet=NULL, server_hash=NULL WHERE local_id=?",
                        (local_id,))
        self._changed()

    def clear_all(self):
        with self._lock:
            self._db.executescript("DELETE FROM events; DELETE FROM calendars; DELETE FROM contacts; DELETE FROM meta;")
        self._changed()

    # -- contacts -------------------------------------------------------------------
    def replace_contacts(self, contacts):
        with self._lock:
            self._x("BEGIN")
            try:
                self._x("DELETE FROM contacts")
                for c in contacts:
                    emails = c.get("emails") or []
                    emails = [e if isinstance(e, str) else
                              (e.get("address") or e.get("value") or e.get("email") or "")
                              for e in emails]
                    self._x("INSERT OR REPLACE INTO contacts(id, name, emails) VALUES(?,?,?)",
                            (c.get("id"), c.get("name") or "", json.dumps([e for e in emails if e])))
                self._x("COMMIT")
            except Exception:
                self._x("ROLLBACK")
                raise

    def contacts(self):
        return [{"id": r["id"], "name": r["name"], "emails": json.loads(r["emails"] or "[]")}
                for r in self._x("SELECT * FROM contacts ORDER BY name COLLATE NOCASE").fetchall()]

    # -- reminders --------------------------------------------------------------------
    def was_fired(self, key):
        return self._x("SELECT 1 FROM fired WHERE key=?", (key,)).fetchone() is not None

    def set_fired(self, key):
        self._x("INSERT OR REPLACE INTO fired(key, at) VALUES(?, ?)", (key, time.time()))

    def prune_fired(self, older_than_days=14):
        self._x("DELETE FROM fired WHERE at < ?", (time.time() - older_than_days * 86400,))
