"""Event model, conversion to/from the Infomaniak API, and recurrence expansion."""

import copy
import secrets
import string
import uuid
from dataclasses import dataclass, field, asdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from dateutil import rrule as du_rrule

from .config import LOCAL_TZ, LOCAL_TZ_NAME, KMEET_HOST

WALL = "%Y-%m-%d %H:%M:%S"


def zone(name):
    try:
        return ZoneInfo(name) if name else LOCAL_TZ
    except Exception:
        return LOCAL_TZ


# --------------------------------------------------------------------------
# date helpers
# --------------------------------------------------------------------------
def parse_api_datetime(value, tzname):
    """Parse an API date ('Y-m-d H:i:s', ISO 8601 with or without offset)."""
    if value is None:
        return None
    s = str(value).strip().replace("T", " ")
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    if len(s) == 10:
        s += " 00:00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=zone(tzname))
    return dt


def wall(dt, tzname):
    """Aware datetime -> wall-clock string in tzname, as the API wants it."""
    return dt.astimezone(zone(tzname)).strftime(WALL)


def to_local_naive(dt):
    """Aware -> naive local time for display; naive (all-day) unchanged."""
    if dt.tzinfo is None:
        return dt
    return dt.astimezone(LOCAL_TZ).replace(tzinfo=None)


def local_aware(naive):
    return naive.replace(tzinfo=LOCAL_TZ)


def random_kmeet_url(prefix="cal-"):
    alphabet = string.ascii_lowercase + string.digits
    slug = "".join(secrets.choice(alphabet) for _ in range(16))
    return f"https://{KMEET_HOST}/{prefix}{slug}"


# --------------------------------------------------------------------------
# Event
# --------------------------------------------------------------------------
@dataclass
class Event:
    calendar_id: int
    title: str
    start: datetime            # aware for timed events, naive midnight for all-day
    end: datetime              # exclusive
    all_day: bool = False
    tz: str = LOCAL_TZ_NAME
    location: str = ""
    description: str = ""
    rrule: str = ""            # RFC 5545 without the 'RRULE:' prefix
    exdates: list = field(default_factory=list)   # ISO strings of excluded starts
    attendees: list = field(default_factory=list)  # API attendee dicts
    meet_url: str = ""
    color: str = None
    freebusy: str = "busy"
    private: bool = False
    reminder: int = None       # local only: minutes before; None = default; -1 = none
    local_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    server_id: int = None
    # state (not serialized in data)
    dirty: bool = False
    deleted: bool = False
    error: str = None
    kmeet_pending: bool = False

    # -- serialization for the local database ------------------------------
    def to_dict(self):
        d = asdict(self)
        for k in ("dirty", "deleted", "error", "kmeet_pending", "local_id", "server_id"):
            d.pop(k, None)
        d["start"] = self.start.isoformat()
        d["end"] = self.end.isoformat()
        return d

    @classmethod
    def from_dict(cls, d, local_id, server_id):
        d = dict(d)
        d["start"] = datetime.fromisoformat(d["start"])
        d["end"] = datetime.fromisoformat(d["end"])
        known = {f for f in cls.__dataclass_fields__}
        d = {k: v for k, v in d.items() if k in known}
        return cls(local_id=local_id, server_id=server_id, **d)

    def copy(self):
        return copy.deepcopy(self)

    @property
    def duration(self):
        return self.end - self.start

    @property
    def is_recurring(self):
        return bool(self.rrule)

    # -- API conversion ------------------------------------------------------
    @classmethod
    def from_api(cls, raw, default_tz=LOCAL_TZ_NAME):
        tz_start = raw.get("timezone_start") or default_tz
        tz_end = raw.get("timezone_end") or tz_start
        all_day = bool(raw.get("fullday"))
        start = parse_api_datetime(raw.get("start"), tz_start)
        end = parse_api_datetime(raw.get("end") or raw.get("start"), tz_end)
        if all_day:
            start = datetime.combine(start.date(), datetime.min.time())
            end = datetime.combine(end.date(), datetime.min.time())
            if end <= start:
                end = start + timedelta(days=1)
        elif end <= start:
            end = start + timedelta(hours=1)
        rr = raw.get("rrule") or ""
        if isinstance(rr, str) and rr.upper().startswith("RRULE:"):
            rr = rr[6:]
        ex = raw.get("exdates") or raw.get("exdate") or []
        if isinstance(ex, str):
            ex = [x for x in ex.split(",") if x]
        return cls(
            calendar_id=raw.get("calendar_id"),
            title=raw.get("title") or raw.get("summary") or "",
            start=start, end=end, all_day=all_day, tz=tz_start,
            location=raw.get("location") or "",
            description=raw.get("description") or "",
            rrule=rr if isinstance(rr, str) else "",
            exdates=[str(x) for x in ex] if isinstance(ex, list) else [],
            attendees=raw.get("attendees") or [],
            meet_url=raw.get("meet_room_url") or "",
            color=raw.get("color"),
            freebusy=raw.get("freebusy") or "busy",
            private=bool(raw.get("private")),
            server_id=raw.get("id"),
        )

    def _api_times(self):
        if self.all_day:
            return (self.start.strftime("%Y-%m-%d 00:00:00"),
                    self.end.strftime("%Y-%m-%d 00:00:00"), LOCAL_TZ_NAME)
        tz = self.tz or LOCAL_TZ_NAME
        return wall(self.start, tz), wall(self.end, tz), tz

    def to_api(self, base_raw=None, notify=False):
        """Request body for create (base_raw None) or full update (PUT)."""
        start, end, tz = self._api_times()
        body = {
            "calendar_id": int(self.calendar_id),
            "title": self.title,
            "description": self.description or "",
            "start": start,
            "end": end,
            "timezone_start": tz,
            "timezone_end": tz,
            "freebusy": self.freebusy or "busy",
            "type": "event",
            "fullday": self.all_day,
            "attendees": self.attendees,
            "notifyAttendees": bool(notify and self.attendees),
        }
        if self.rrule or base_raw is not None:
            body["rrule"] = self.rrule or ""
        if self.location or (base_raw and base_raw.get("location")):
            body["location"] = self.location
        if self.meet_url or (base_raw and base_raw.get("meet_room_url")):
            body["meet_room_url"] = self.meet_url
        if base_raw is not None:
            body.update({
                "id": int(self.server_id),
                "private": self.private,
                "color": base_raw.get("color"),
                "alarms": base_raw.get("alarms") or [],
                "attachments": base_raw.get("attachments") or [],
                "bookable_resource_id": base_raw.get("bookable_resource_id"),
                "parent_updated": False,
                "imip_request": False,
            })
        return body


# --------------------------------------------------------------------------
# attendees
# --------------------------------------------------------------------------
def build_attendees(emails, existing, contacts, profile):
    """emails: list of 'addr' strings. Keeps state of existing attendees and
    adds the organizer like the Infomaniak web app does."""
    by_addr = {str(a.get("address", "")).lower(): a for a in existing or []}
    contact_by_email = {}
    for c in contacts or []:
        for e in c.get("emails") or []:
            contact_by_email[str(e).lower()] = c
    me = (profile or {}).get("email") or ""
    me_name = (profile or {}).get("display_name") or me
    out = []
    for addr in emails:
        addr = addr.strip()
        if not addr:
            continue
        key = addr.lower()
        if key in by_addr:
            out.append(by_addr[key])
            continue
        c = contact_by_email.get(key)
        is_me = bool(me) and key == me.lower()
        a = {"className": "Attendee", "address": addr,
             "state": "ACCEPTED" if is_me else "NEEDS-ACTION",
             "name": (c or {}).get("name") or (me_name if is_me else addr),
             "organizer": is_me}
        if c:
            a["contactId"] = c.get("id")
        out.append(a)
    if out and me and not any(a.get("organizer") for a in out):
        org = by_addr.get(me.lower()) or {
            "className": "Attendee", "address": me, "name": me_name,
            "organizer": True, "state": "ACCEPTED"}
        c = contact_by_email.get(me.lower())
        if c and "contactId" not in org:
            org["contactId"] = c.get("id")
        out.append(org)
    return out


def guest_attendees(event, profile):
    me = ((profile or {}).get("email") or "").lower()
    return [a for a in event.attendees
            if not a.get("organizer") and str(a.get("address", "")).lower() != me]


# --------------------------------------------------------------------------
# recurrence
# --------------------------------------------------------------------------
@dataclass
class Occurrence:
    event: Event
    start: datetime   # naive local
    end: datetime     # naive local
    orig_start: datetime  # in the event's own representation (for exdates)

    @property
    def all_day(self):
        return self.event.all_day

    @property
    def key(self):
        return f"{self.event.local_id}|{self.orig_start.isoformat()}"


def _rule(event):
    if event.all_day:
        dtstart = event.start
    else:
        dtstart = event.start.astimezone(zone(event.tz))
    text = event.rrule.strip()
    try:
        return du_rrule.rrulestr("RRULE:" + text, dtstart=dtstart, forceset=True)
    except ValueError:
        # UNTIL must be UTC for aware dtstart (and naive for naive dtstart)
        parts = []
        for p in text.split(";"):
            if p.upper().startswith("UNTIL="):
                v = p[6:].rstrip("Z")
                if len(v) == 8:
                    v += "T235959"
                if dtstart.tzinfo is not None:
                    v += "Z"
                p = "UNTIL=" + v
            parts.append(p)
        return du_rrule.rrulestr("RRULE:" + ";".join(parts), dtstart=dtstart, forceset=True)


def occurrences(event, range_start, range_end):
    """All occurrences overlapping [range_start, range_end) (naive local)."""
    dur = event.duration
    if not event.rrule:
        s, e = to_local_naive(event.start), to_local_naive(event.end)
        if s < range_end and e > range_start:
            return [Occurrence(event, s, e, event.start)]
        return []
    try:
        rs = _rule(event)
    except (ValueError, TypeError):
        s, e = to_local_naive(event.start), to_local_naive(event.end)
        return [Occurrence(event, s, e, event.start)] if s < range_end and e > range_start else []
    if event.all_day:
        a, b = range_start - dur, range_end
    else:
        a = local_aware(range_start - dur).astimezone(timezone.utc)
        b = local_aware(range_end).astimezone(timezone.utc)
    excluded = set()
    for x in event.exdates:
        try:
            excluded.add(to_local_naive(parse_api_datetime(x, event.tz)).replace(second=0))
        except ValueError:
            pass
    out = []
    for occ in rs.between(a, b, inc=True):
        s = to_local_naive(occ)
        if s.replace(second=0) in excluded:
            continue
        e = to_local_naive(occ + dur) if not event.all_day else occ + dur
        if s < range_end and e > range_start:
            out.append(Occurrence(event, s, e, occ))
        if len(out) > 2000:
            break
    return out


# --------------------------------------------------------------------------
# simple recurrence presets used by the editor
# --------------------------------------------------------------------------
WEEKDAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]


def preset_rule(kind, start):
    if kind == "daily":
        return "FREQ=DAILY"
    if kind == "weekly":
        return f"FREQ=WEEKLY;BYDAY={WEEKDAYS[start.weekday()]}"
    if kind == "weekdays":
        return "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR"
    if kind == "monthly":
        return f"FREQ=MONTHLY;BYMONTHDAY={start.day}"
    if kind == "yearly":
        return f"FREQ=YEARLY;BYMONTH={start.month};BYMONTHDAY={start.day}"
    return ""


def split_rule(rule):
    """-> (base rule without COUNT/UNTIL, count or None, until date or None)"""
    base, count, until = [], None, None
    for p in (rule or "").split(";"):
        if not p:
            continue
        k, _, v = p.partition("=")
        k = k.upper()
        if k == "COUNT":
            try:
                count = int(v)
            except ValueError:
                pass
        elif k == "UNTIL":
            try:
                until = date(int(v[0:4]), int(v[4:6]), int(v[6:8]))
            except (ValueError, IndexError):
                pass
        else:
            base.append(f"{k}={v}")
    return ";".join(base), count, until


def join_rule(base, count=None, until=None):
    if not base:
        return ""
    if count:
        return f"{base};COUNT={int(count)}"
    if until:
        return f"{base};UNTIL={until.strftime('%Y%m%d')}T235959Z"
    return base


def classify_rule(base, start):
    for kind in ("daily", "weekly", "weekdays", "monthly", "yearly"):
        if base == preset_rule(kind, start):
            return kind
    return "custom" if base else "none"
