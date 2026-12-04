"""Drive the real app against the mock server and save screenshots.

usage: QT_QPA_PLATFORM=offscreen python3 tests/ui_driver.py OUTDIR
       (offscreen needs no display; under Xvfb or a real desktop leave QT_QPA_PLATFORM unset)
"""

import os
import sys
import tempfile
import traceback
from datetime import date, datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
OUT = sys.argv[1] if len(sys.argv) > 1 else "build/shots"
os.makedirs(OUT, exist_ok=True)
home = tempfile.mkdtemp()
os.environ.update({"HOME": home, "XDG_CONFIG_HOME": f"{home}/.config", "XDG_DATA_HOME": f"{home}/.local/share",
                   "CALENDULA_TOKEN": "test-token"})
if os.name != "nt":   # Windows' C runtime cannot read IANA names in TZ: CI sets the system zone instead
    os.environ["TZ"] = "Europe/Copenhagen"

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

from calendula.qt import QtCore, QtGui, QtWidgets, BINDING  # noqa: E402
from calendula.app import CalendulaApp  # noqa: E402

app = CalendulaApp(["calendula"])
QtWidgets.QApplication.setStyle("Fusion")       # same look on every machine, so screenshots compare
LIGHT = QtWidgets.QApplication.style().standardPalette()
app.qapp.setPalette(LIGHT)
steps = []
errors = []
win = lambda: app.window


def dark_palette():
    p = QtGui.QPalette()
    R = QtGui.QPalette.ColorRole
    for role, c in ((R.Window, "#2b2b2b"), (R.WindowText, "#eeeeec"), (R.Base, "#1e1e1e"), (R.AlternateBase, "#2b2b2b"),
                    (R.Text, "#eeeeec"), (R.Button, "#353535"), (R.ButtonText, "#eeeeec"), (R.Highlight, "#3584e4"),
                    (R.HighlightedText, "#ffffff"), (R.ToolTipBase, "#353535"), (R.ToolTipText, "#eeeeec"),
                    (R.PlaceholderText, "#9a9996"), (R.Mid, "#555555")):
        p.setColor(role, QtGui.QColor(c))
    return p


def shot(name, widget=None, overlay=None):
    def f():
        w = widget() if callable(widget) else (widget or win())
        img = w.grab()
        if overlay is not None:   # a popup is its own window: paint it where it sits over the main window
            o = overlay()
            if o is not None and o.isVisible():
                p = QtGui.QPainter(img)
                p.drawPixmap(w.mapFromGlobal(o.pos()), o.grab())
                p.end()
        img.save(os.path.join(OUT, name + ".png"))
    return f


def step(fn, delay=500):
    steps.append((fn, delay))


def run_steps(i=0):
    if i >= len(steps):
        srv.shutdown()
        app.quit()
        return
    fn, delay = steps[i]
    try:
        fn()
    except Exception:
        errors.append(traceback.format_exc())
        traceback.print_exc()
    QtCore.QTimer.singleShot(delay, lambda: run_steps(i + 1))


def view(key):
    return lambda: win().view_buttons[key].setChecked(True)


step(lambda: win().resize(1360, 860), 2500)        # wait for first sync
step(view("week"), 400)
step(lambda: win().view.scroll_to_hour(7), 300)
step(shot("1-week"))
step(view("workweek"), 400)


def check_workweek():
    days = win().view.days()
    if [d.weekday() for d in days] != [0, 1, 2, 3, 4] or days[0] != monday:
        errors.append(f"work week shows {days}, expected Monday–Friday of this week")
    win().step(1)
    if win().view.days()[0] != monday + timedelta(days=7):
        errors.append(f"work week → went to {win().view.days()[0]}, expected next Monday")
    win().step(-1)


step(check_workweek, 300)
step(lambda: win().view.scroll_to_hour(7), 300)
step(shot("1b-workweek"))
step(view("month"))
step(shot("2-month"))
step(lambda: win().goto_day(monday + timedelta(days=1)))
step(lambda: win().view.scroll_to_hour(8), 300)
step(shot("3-day"))


def open_popover():
    w = win()
    w.view_buttons["week"].setChecked(True)
    w.view.refresh()
    w.view.scroll_to_hour(8)
    occ = [o for o in w.occurrences(*w.view.range()) if o.event.title == "Project review"][0]
    v = w.view
    seg = [s for s in v.segs if s.occ.event.title == "Project review"][0]
    w.show_event(occ, v.grid, v.seg_rect(seg))


step(open_popover, 700)
step(shot("4-popover", overlay=lambda: win()._popover))
step(lambda: win()._popover.popdown(), 300)


def mouse(widget, kind, x, y, buttons=True):
    """Send a real Qt mouse event to a view canvas."""
    T = QtCore.QEvent.Type
    etype = {"press": T.MouseButtonPress, "move": T.MouseMove, "release": T.MouseButtonRelease}[kind]
    left = QtCore.Qt.MouseButton.LeftButton
    pos = QtCore.QPointF(x, y)
    ev = QtGui.QMouseEvent(etype, pos, QtCore.QPointF(widget.mapToGlobal(pos.toPoint())),
                           QtCore.Qt.MouseButton.NoButton if kind == "move" else left,
                           left if (buttons and kind != "release") else QtCore.Qt.MouseButton.NoButton,
                           QtCore.Qt.KeyboardModifier.NoModifier)
    QtWidgets.QApplication.sendEvent(widget, ev)


def dentist():
    v = win().view
    seg = [s for s in v.segs if s.occ.event.title == "Dentist"][0]
    x, y, w, h = v.seg_rect(seg)
    return v, seg, x + w / 2, y + 10


def click_event():
    win().view_buttons["week"].setChecked(True)
    win().view.refresh()
    v, seg, x, y = dentist()
    mouse(v.grid, "press", x, y)
    mouse(v.grid, "release", x, y)
    pop = win()._popover
    if not (pop and pop.isVisible() and pop.occ.event.title == "Dentist"):
        errors.append("clicking an event did not open its details popup")
    else:
        pop.popdown()


def drag_event():
    v, seg, x, y = dentist()
    start = seg.occ.start
    mouse(v.grid, "press", x, y)
    for i in range(1, 6):                       # one hour down, in steps
        mouse(v.grid, "move", x, y + i * v.HOUR_H / 5)
    mouse(v.grid, "release", x, y + v.HOUR_H)
    ev = [e for e in app.store.events() if e.title == "Dentist"][0]
    from calendula.model import to_local_naive
    moved = to_local_naive(ev.start)
    if moved != start + timedelta(hours=1):
        errors.append(f"dragging Dentist one hour down moved it to {moved}, expected {start + timedelta(hours=1)}")


step(click_event, 400)
step(drag_event, 400)
step(lambda: (win().view.refresh(), win().view.scroll_to_hour(13)), 400)
step(shot("4b-week-after-drag"))


def open_editor():
    w = win()
    s = datetime.combine(monday + timedelta(days=3), datetime.min.time()) + timedelta(hours=14)

    def later():
        dlg = w.editor
        dlg.title.setText("Design sync with Anna")
        dlg.location.setText("kMeet")
        dlg._add_email("anna@example.com")
        dlg.repeat.set_active_id("weekly")
        dlg.kopts["lobby_enabled"].setChecked(True)
        QtCore.QTimer.singleShot(400, shot("5-editor", dlg))
        QtCore.QTimer.singleShot(800, dlg.accept)
    QtCore.QTimer.singleShot(500, later)
    w.create_event(s, s + timedelta(minutes=45), False, with_kmeet=True)   # runs the dialog's own loop


step(open_editor, 800)
step(lambda: None, 3000)                           # let sync push the kMeet room
step(lambda: (win().view.refresh(), win().view.scroll_to_hour(7)), 500)
step(shot("6-week-after-create"))


def check_created():
    created = [e for e in fake.events.values() if e.get("title") == "Design sync with Anna"]
    assert created, "event not created on server"
    e = created[0]
    print("SERVER EVENT:", {k: e.get(k) for k in ("start", "end", "rrule", "meet_room_url", "notifyAttendees")})
    print("ATTENDEES:", [a["address"] for a in e["attendees"]])
    rooms = [entry for entry in fake.log if entry[1] == "/1/kmeet/rooms"]
    assert rooms, "kMeet room not created"
    print("ROOM OPTIONS:", rooms[0][3]["options"])
    assert rooms[0][3]["options"].get("lobby_enabled") is True, "lobby option lost"


step(check_created, 300)
step(lambda: app.qapp.setPalette(dark_palette()), 500)
step(view("month"), 400)
step(shot("7-month-dark"))
step(view("week"), 400)
step(lambda: win().view.scroll_to_hour(7), 300)
step(shot("7b-week-dark"))


def offline_edit():
    srv.shutdown()
    srv.server_close()
    st = app.engine.sync_now()
    print("OFFLINE STATE:", st["state"])


step(offline_edit, 1500)
step(lambda: win().set_status(app.engine.status), 300)
step(lambda: (app.qapp.setPalette(LIGHT), win().view_buttons["week"].setChecked(True)), 500)
step(shot("8-offline"))

QtCore.QTimer.singleShot(1500, run_steps)
code = app.run(["calendula"])
print("BINDING:", BINDING)
print("ERRORS:", len(errors))
for e in errors:
    print(e)
sys.exit(1 if errors else code)
