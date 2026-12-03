"""Drive the real app under Xvfb against the mock server and save screenshots.

usage: xvfb-run -s "-screen 0 1400x900x24" python3 tests/ui_driver.py OUTDIR
"""

import os
import sys
import tempfile
import traceback
from datetime import date, datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/shots"
os.makedirs(OUT, exist_ok=True)
home = tempfile.mkdtemp()
os.environ.update({"HOME": home, "XDG_CONFIG_HOME": f"{home}/.config", "XDG_DATA_HOME": f"{home}/.local/share",
                   "TZ": "Europe/Copenhagen", "CALENDULA_TOKEN": "test-token", "GTK_THEME": os.environ.get("GTK_THEME", "Adwaita")})

import runpy  # noqa: E402
mock = runpy.run_path(os.path.join(ROOT, "tests", "mock_server.py"), run_name="mock")
fake = mock["FakeInfomaniak"]()
today = date.today()
monday = today - timedelta(days=today.weekday())
d = lambda off, hm: f"{monday + timedelta(days=off)} {hm}:00"
fake.add(calendar_id=101, title="Morning run", start=d(0, "07:30"), end=d(0, "08:15"), rrule="FREQ=WEEKLY;BYDAY=MO,WE,FR")
fake.add(calendar_id=102, title="Team stand-up", start=d(0, "09:30"), end=d(0, "09:45"),
         rrule="FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", meet_room_url="https://kmeet.infomaniak.com/standup-demo")
fake.add(calendar_id=102, title="Project review", start=d(1, "13:00"), end=d(1, "14:30"), location="Room 2",
         attendees=[{"className": "Attendee", "address": "anna@example.com", "name": "Anna Jensen", "state": "ACCEPTED", "organizer": False},
                    {"className": "Attendee", "address": "bo@example.com", "name": "Bo Larsen", "state": "TENTATIVE", "organizer": False},
                    {"className": "Attendee", "address": "me@example.com", "name": "Me Myself", "state": "ACCEPTED", "organizer": True}],
         meet_room_url="https://kmeet.infomaniak.com/review-demo", description="Quarterly status and next steps.")
fake.add(calendar_id=102, title="Client call", start=d(1, "13:30"), end=d(1, "14:00"))
fake.add(calendar_id=101, title="Dentist", start=d(2, "16:00"), end=d(2, "17:00"), location="Nørrebrogade 12")
fake.add(calendar_id=101, title="Christmas market", start=d(4, "00:00"), end=d(6, "00:00"), fullday=True)
fake.add(calendar_id=102, title="Planning workshop", start=d(3, "10:00"), end=d(3, "12:00"))
fake.add(calendar_id=101, title="Dinner with Sofie", start=d(4, "18:30"), end=d(4, "21:00"))
fake.add(calendar_id=102, title="1:1 with Anna", start=d(2, "11:00"), end=d(2, "11:30"), meet_room_url="https://kmeet.infomaniak.com/oneonone")
fake.add(calendar_id=101, title="Birthday Mum", start=d(9, "00:00"), end=d(10, "00:00"), fullday=True)
srv, url = mock["serve"](fake)
os.environ["CALENDULA_API_BASE"] = url

import importlib  # noqa: E402
import calendula.config  # noqa: E402
importlib.reload(calendula.config)
import calendula.api  # noqa: E402
calendula.api.API_BASE = url

import gi  # noqa: E402
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk, GLib  # noqa: E402
from calendula.app import CalendulaApp  # noqa: E402
from calendula.model import Event, local_aware  # noqa: E402

app = CalendulaApp()
steps = []
errors = []


def shot(name, widget=None):
    def f():
        w = widget() if callable(widget) else (widget or app.window)
        gw = w.get_window()
        pb = Gdk.pixbuf_get_from_window(gw, 0, 0, gw.get_width(), gw.get_height())
        pb.savev(os.path.join(OUT, name + ".png"), "png", [], [])
    return f


def step(fn, delay=700):
    steps.append((fn, delay))


def run_steps(i=0):
    if i >= len(steps):
        srv.shutdown()
        app.quit()
        return False
    fn, delay = steps[i]
    try:
        fn()
    except Exception:
        errors.append(traceback.format_exc())
        traceback.print_exc()
    GLib.timeout_add(delay, run_steps, i + 1)
    return False


win = lambda: app.window

step(lambda: win().resize(1360, 860), 2500)        # wait for first sync
step(lambda: win().view_buttons["week"].set_active(True), 600)
step(lambda: win().view.scroll_to_hour(7), 400)
step(shot("1-week"))
step(lambda: win().view_buttons["workweek"].set_active(True), 600)


def check_workweek():
    days = win().view.days()
    if [d.weekday() for d in days] != [0, 1, 2, 3, 4] or days[0] != monday:
        errors.append(f"work week shows {days}, expected Monday–Friday of this week")
    win().step(1)
    if win().view.days()[0] != monday + timedelta(days=7):
        errors.append(f"work week → went to {win().view.days()[0]}, expected next Monday")
    win().step(-1)


step(check_workweek, 300)
step(lambda: win().view.scroll_to_hour(7), 400)
step(shot("1b-workweek"))
step(lambda: os.system(f"import -window root {OUT}/0-root.png"), 1500)
step(lambda: win().view_buttons["month"].set_active(True))
step(shot("2-month"))
step(lambda: win().goto_day(monday + timedelta(days=1)))
step(lambda: win().view.scroll_to_hour(8), 400)
step(shot("3-day"))


def open_popover():
    w = win()
    w.view_buttons["week"].set_active(True)
    w.view.refresh()
    occ = [o for o in w.occurrences(*w.view.range()) if o.event.title == "Project review"][0]
    v = w.view
    seg = [s for s in v.segs if s.occ.event.title == "Project review"][0]
    from calendula.ui.common import rect
    w.view.scroll_to_hour(8)
    w.show_event(occ, v.grid, rect(*v.seg_rect(seg)))


step(open_popover, 900)
step(shot("4-popover"))
step(lambda: win()._popover.popdown(), 400)


def open_editor():
    w = win()
    s = datetime.combine(monday + timedelta(days=3), datetime.min.time()) + timedelta(hours=14)

    def later():
        dlgs = [t for t in Gtk.Window.list_toplevels() if t.get_visible() and t.__class__.__name__ == "EventEditor"]
        dlg = dlgs[0]
        dlg.title.set_text("Design sync with Anna")
        dlg.location.set_text("kMeet")
        dlg._add_email("anna@example.com")
        dlg.repeat.set_active_id("weekly")
        dlg.kopts["lobby_enabled"].set_active(True)
        GLib.timeout_add(500, lambda: (shot("5-editor", dlg)(), False)[1])
        GLib.timeout_add(900, lambda: (dlg.response(Gtk.ResponseType.OK), False)[1])
        return False
    GLib.timeout_add(600, later)
    w.create_event(s, s + timedelta(minutes=45), False, with_kmeet=True)


step(open_editor, 800)
step(lambda: None, 3000)                           # let sync push the kMeet room
step(lambda: (win().view.refresh(), win().view.scroll_to_hour(7)), 600)
step(shot("6-week-after-create"))


def check_created():
    created = [e for e in fake.events.values() if e.get("title") == "Design sync with Anna"]
    assert created, "event not created on server"
    e = created[0]
    print("SERVER EVENT:", {k: e.get(k) for k in ("start", "end", "rrule", "meet_room_url", "notifyAttendees")})
    print("ATTENDEES:", [a["address"] for a in e["attendees"]])
    rooms = [l for l in fake.log if l[1] == "/1/kmeet/rooms"]
    print("ROOM OPTIONS:", rooms[0][3]["options"])


step(check_created, 300)


def dark():
    s = Gtk.Settings.get_default()
    s.set_property("gtk-application-prefer-dark-theme", True)


step(dark, 800)
step(lambda: win().view_buttons["month"].set_active(True), 600)
step(shot("7-month-dark"))


def offline_edit():
    srv.shutdown()
    srv.server_close()
    st = app.engine.sync_now()
    print("OFFLINE STATE:", st["state"])


step(offline_edit, 1500)
step(lambda: win().set_status(app.engine.status), 300)
step(lambda: (Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", False),
              win().view_buttons["week"].set_active(True)), 600)
step(shot("8-offline"))


def startup():
    app.window or app.activate()
    GLib.timeout_add(500, run_steps)


GLib.timeout_add(1500, run_steps)
app.run(["calendula"])
print("ERRORS:", len(errors))
for e in errors:
    print(e)
