"""Command line entry point.

  calendula               open the calendar
  calendula --background  start hidden (reminders only), used for "start at login"
  calendula --probe       write ~/calendula-probe.json: anonymised API answers for troubleshooting
  calendula --forget-token
  calendula --version
"""

import json
import locale
import sys
from datetime import datetime, timedelta
from pathlib import Path


REDACT = {"title", "description", "location", "name", "address", "email", "display_name", "summary",
          "firstname", "lastname", "phone", "login"}


def _redact(obj):
    if isinstance(obj, dict):
        return {k: ("<redacted>" if k in REDACT and isinstance(v, str) and v else _redact(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_redact(x) for x in obj]
    if isinstance(obj, str) and "@" in obj:
        return "<redacted-email>"
    return obj


def _redact_emails(obj):
    if isinstance(obj, dict):
        return {k: _redact_emails(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_redact_emails(x) for x in obj]
    if isinstance(obj, str) and "@" in obj:
        return "<redacted-email>"
    return obj


def _error_info(e):
    """ApiError -> dict with the server answer, which names the field that failed.
    Error texts are kept (they are the point); only e-mail addresses are hidden."""
    info = {"error": str(e), "status": e.status}
    if e.body:
        try:
            info["body"] = _redact_emails(json.loads(e.body))
        except (ValueError, TypeError):
            info["body"] = "<not JSON>"
    return info


def probe():
    from .api import InfomaniakAPI, ApiError
    from .secrets import get_token
    token = get_token()
    if not token:
        print("No token saved yet – open Calendula and connect your account first.")
        return 1
    api = InfomaniakAPI(token)
    out = {"generated": datetime.now().isoformat()}

    def attempt(key, fn):
        try:
            out[key] = _redact(fn())
            return out[key]
        except ApiError as e:
            out[key] = _error_info(e)
            return None

    try:
        raw_prof = api.profile()
        tz = ((raw_prof.get("preferences") or {}).get("timezone") or {}).get("name") or "UTC"
        out["profile"] = _redact(raw_prof)
        out["profile_timezone_name"] = tz
    except ApiError as e:
        out["profile"] = _error_info(e)
        tz = "UTC"
    cals = attempt("calendars", api.calendars) or []
    if cals:
        cid = cals[0].get("id")
        now = datetime.now()

        def sample(items):
            out["events_count"] = len(items)
            out["events_sample"] = _redact(items[:4])
            if items:
                attempt("event_get", lambda: api.event(items[0]["id"]))
            rec = [i for i in items if i.get("rrule")]
            if rec:
                rid = rec[0]["id"]
                out["recurring_list_items"] = _redact([i for i in items if i.get("id") == rid][:4])
                attempt("recurring_get", lambda: api.event(rid))

        try:
            # same range size as the sync (CHUNK_DAYS): the API refuses long ranges
            sample(api.events(cid, (now - timedelta(days=14)).strftime("%Y-%m-%d 00:00:00"),
                              (now + timedelta(days=14)).strftime("%Y-%m-%d 00:00:00")))
        except ApiError as e:
            out["events"] = _error_info(e)
            # Find out which part of the list request the server rejects.
            today = now.replace(hour=0, minute=0, second=0, microsecond=0)
            variants = {
                "7_days": (today, today + timedelta(days=7), "%Y-%m-%d %H:%M:%S"),
                "92_days_like_sync": (today - timedelta(days=92), today, "%Y-%m-%d %H:%M:%S"),
                "31_days": (today, today + timedelta(days=31), "%Y-%m-%d %H:%M:%S"),
                "7_days_iso_T": (today, today + timedelta(days=7), "%Y-%m-%dT%H:%M:%S"),
                "7_days_date_only": (today, today + timedelta(days=7), "%Y-%m-%d"),
            }
            tries = out["events_variants"] = {}
            for name, (a, b, fmt) in variants.items():
                try:
                    items = api.events(cid, a.strftime(fmt), b.strftime(fmt))
                    tries[name] = {"from": a.strftime(fmt), "to": b.strftime(fmt), "count": len(items)}
                    if "events_sample" not in out:
                        sample(items)
                except ApiError as e2:
                    tries[name] = dict(_error_info(e2), **{"from": a.strftime(fmt), "to": b.strftime(fmt)})
    attempt("contacts_count", lambda: len(api.contacts()))
    path = Path.home() / "calendula-probe.json"
    path.write_text(json.dumps(out, indent=2, default=str))
    print(f"Wrote {path} (titles, names and e-mail addresses are replaced by <redacted>).")
    return 0


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass
    args = argv[1:]
    if "--version" in args:
        from . import __version__
        print(f"Calendula {__version__}")
        return 0
    if "--probe" in args:
        return probe()
    if "--forget-token" in args:
        from .secrets import clear_token
        clear_token()
        print("Token removed.")
        return 0
    from .app import CalendulaApp
    return CalendulaApp().run(argv)


if __name__ == "__main__":
    sys.exit(main())
