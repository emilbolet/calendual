"""End-to-end sync tests against the fake Infomaniak server.

Run: python3 -m unittest tests.test_sync -v   (from the project root)
"""

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.name != "nt":
    os.environ["TZ"] = "Europe/Copenhagen"
# Windows' C runtime cannot read IANA names in TZ: CI sets the system zone with tzutil instead.

from tests.mock_server import FakeInfomaniak, serve, TOKEN   # noqa: E402
from calendula.api import InfomaniakAPI                        # noqa: E402
from calendula.config import Settings, LOCAL_TZ_NAME           # noqa: E402
from calendula.model import Event, occurrences, local_aware     # noqa: E402
from calendula.store import Store                              # noqa: E402
from calendula.sync import SyncEngine                          # noqa: E402


def wall(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.fake = FakeInfomaniak()
        self.srv, self.url = serve(self.fake)
        self.store = Store(os.path.join(self.tmp.name, "db.sqlite3"))
        self.settings = Settings(os.path.join(self.tmp.name, "s.json"))
        self.online = True
        self.engine = SyncEngine(self.store, self.settings, lambda: TOKEN,
                                 api_factory=lambda t: InfomaniakAPI(t, self.url if self.online else "http://127.0.0.1:9", timeout=3))
        self.today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)

    def tearDown(self):
        self.srv.shutdown()
        self.store.close()
        self.tmp.cleanup()

    def sync(self):
        st = self.engine.sync_now()
        return st["state"]

    def test_pull_basic_and_recurring(self):
        t = self.today + timedelta(days=1, hours=10)
        self.fake.add(calendar_id=101, title="Single", start=wall(t), end=wall(t + timedelta(hours=1)))
        self.fake.add(calendar_id=102, title="Standup", start=wall(t), end=wall(t + timedelta(minutes=15)),
                      rrule="FREQ=DAILY;COUNT=5")
        self.assertEqual(self.sync(), "ok")
        evs = {e.title: e for e in self.store.events()}
        self.assertEqual(set(evs), {"Single", "Standup"})
        self.assertEqual(evs["Standup"].rrule, "FREQ=DAILY;COUNT=5")
        occ = occurrences(evs["Standup"], self.today, self.today + timedelta(days=30))
        self.assertEqual(len(occ), 5)
        self.assertEqual(occ[0].start, t)
        self.assertEqual(len(self.store.calendars()), 2)
        self.assertTrue(self.store.contacts())

    def test_pull_respects_list_range_limit(self):
        # Real API: a from/to range of 92 days or more is refused with 422 (31 days works).
        far = self.today + timedelta(days=300, hours=9)
        self.fake.add(calendar_id=101, title="Far ahead", start=wall(far), end=wall(far + timedelta(hours=1)))
        self.assertEqual(self.sync(), "ok")
        self.assertEqual([e.title for e in self.store.events()], ["Far ahead"])
        lists = [q for m, path, q, _ in self.fake.log if m == "GET" and path == "/1/calendar/pim/event"]
        self.assertTrue(lists)
        for q in lists:
            a = datetime.strptime(q["from"], "%Y-%m-%d %H:%M:%S")
            b = datetime.strptime(q["to"], "%Y-%m-%d %H:%M:%S")
            self.assertLessEqual((b - a).days, 31, q)

    def test_pull_keeps_attendees(self):
        # Real API: the event list has no attendees, only GET /event/{id} has them.
        t = self.today + timedelta(days=2, hours=9)
        guests = [{"className": "Attendee", "address": "me@example.com", "name": "Me Myself",
                   "state": "ACCEPTED", "organizer": True},
                  {"className": "Attendee", "address": "anna@example.com", "name": "Anna Jensen",
                   "state": "NEEDS-ACTION", "organizer": False}]
        sid = self.fake.add(calendar_id=101, title="Meeting", start=wall(t), end=wall(t + timedelta(hours=1)),
                            attendees=guests)
        self.assertEqual(self.sync(), "ok")
        row = self.store.by_server_id(sid)
        self.assertEqual(len(self.store.get(row["local_id"]).attendees), 2, "attendees after first pull")
        # Editing the title must not touch the guests on the server, also after further pulls.
        ev = self.store.get(row["local_id"])
        ev.title = "Meeting (moved room)"
        self.store.save_local(ev)
        self.assertEqual(self.sync(), "ok")
        self.assertEqual(self.sync(), "ok")
        self.assertEqual([a["address"] for a in self.fake.events[sid]["attendees"]],
                         ["me@example.com", "anna@example.com"])
        self.assertEqual(len(self.store.get(row["local_id"]).attendees), 2, "attendees after later pulls")

    def test_offline_create_then_sync(self):
        self.online = False
        self.assertEqual(self.sync(), "offline")
        t = local_aware(self.today + timedelta(days=2, hours=14))
        ev = Event(calendar_id=101, title="Offline idea", start=t, end=t + timedelta(hours=1))
        self.store.save_local(ev)
        self.assertEqual(self.store.pending_count(), 1)
        self.online = True
        self.assertEqual(self.sync(), "ok")
        self.assertEqual(self.store.pending_count(), 0)
        srv = [e for e in self.fake.events.values() if e["title"] == "Offline idea"]
        self.assertEqual(len(srv), 1)
        self.assertEqual(srv[0]["start"], wall(self.today + timedelta(days=2, hours=14)))
        self.assertEqual(srv[0]["timezone_start"], LOCAL_TZ_NAME)   # Europe/Paris on Windows CI
        self.assertIsNotNone(self.store.get(ev.local_id).server_id)

    def test_three_way_merge(self):
        t = self.today + timedelta(days=3, hours=9)
        sid = self.fake.add(calendar_id=101, title="Old title", start=wall(t), end=wall(t + timedelta(hours=1)),
                            location="Old place")
        self.sync()
        row = self.store.by_server_id(sid)
        ev = self.store.get(row["local_id"])
        # offline: change title locally ...
        ev.title = "New title"
        self.store.save_local(ev)
        # ... while someone changes the location on the web
        self.fake.events[sid]["location"] = "New place"
        self.assertEqual(self.sync(), "ok")
        self.assertEqual(self.fake.events[sid]["title"], "New title")
        self.assertEqual(self.fake.events[sid]["location"], "New place")
        self.assertEqual(self.fake.events[sid]["alarms"], [{"trigger": "-PT15M"}], "server alarms preserved")
        self.assertEqual(self.store.get(row["local_id"]).location, "New place")

    def test_delete_both_directions(self):
        t = self.today + timedelta(days=4, hours=9)
        a = self.fake.add(calendar_id=101, title="A", start=wall(t), end=wall(t + timedelta(hours=1)))
        b = self.fake.add(calendar_id=101, title="B", start=wall(t), end=wall(t + timedelta(hours=1)))
        self.sync()
        # delete A locally, B on the server
        self.store.delete_local(self.store.by_server_id(a)["local_id"])
        del self.fake.events[b]
        self.assertEqual(self.sync(), "ok")
        self.assertNotIn(a, self.fake.events)
        self.assertEqual([e.title for e in self.store.events()], [])

    def test_move_and_calendar_change(self):
        t = self.today + timedelta(days=5, hours=9)
        sid = self.fake.add(calendar_id=101, title="Move me", start=wall(t), end=wall(t + timedelta(hours=1)))
        self.sync()
        ev = self.store.get(self.store.by_server_id(sid)["local_id"])
        ev.start += timedelta(days=1, hours=2)
        ev.end += timedelta(days=1, hours=2)
        ev.calendar_id = 102
        self.store.save_local(ev)
        self.assertEqual(self.sync(), "ok")
        self.assertEqual(self.fake.events[sid]["start"], wall(t + timedelta(days=1, hours=2)))
        self.assertEqual(int(self.fake.events[sid]["calendar_id"]), 102)
        self.assertEqual(self.sync(), "ok")
        self.assertEqual(len(self.store.events()), 1)

    def test_kmeet_room_with_options(self):
        t = local_aware(self.today + timedelta(days=6, hours=15))
        ev = Event(calendar_id=102, title="Video chat", start=t, end=t + timedelta(minutes=30),
                   attendees=[{"className": "Attendee", "address": "anna@example.com", "name": "Anna",
                               "state": "NEEDS-ACTION", "organizer": False}])
        self.store.save_local(ev, notify=True, kmeet={"options": {"lobby_enabled": True}})
        self.assertEqual(self.sync(), "ok")
        local = self.store.get(ev.local_id)
        self.assertTrue(local.meet_url.startswith("https://kmeet.infomaniak.com/room-"))
        srv = self.fake.events[local.server_id]
        self.assertEqual(srv["attendees"][0]["address"], "anna@example.com")
        self.assertTrue(srv["notifyAttendees"])
        posts = [l for l in self.fake.log if l[1] == "/1/kmeet/rooms"]
        self.assertEqual(posts[0][3]["options"]["lobby_enabled"], True)
        self.assertEqual(posts[0][3]["starting_at"], wall(self.today + timedelta(days=6, hours=15)))

    def test_all_day(self):
        d = self.today + timedelta(days=7)
        ev = Event(calendar_id=101, title="Holiday", start=d, end=d + timedelta(days=2), all_day=True)
        self.store.save_local(ev)
        self.assertEqual(self.sync(), "ok")
        srv = [e for e in self.fake.events.values() if e["title"] == "Holiday"][0]
        self.assertTrue(srv["fullday"])
        self.assertEqual(srv["start"], wall(d))
        self.assertEqual(srv["end"], wall(d + timedelta(days=2)))
        self.assertEqual(self.sync(), "ok")
        local = self.store.get(ev.local_id)
        self.assertTrue(local.all_day)
        self.assertEqual(local.start, d)

    def test_local_reminder_survives_pull(self):
        t = self.today + timedelta(days=1, hours=8)
        sid = self.fake.add(calendar_id=101, title="R", start=wall(t), end=wall(t + timedelta(hours=1)))
        self.sync()
        lid = self.store.by_server_id(sid)["local_id"]
        self.store.set_local_reminder(lid, 30)
        self.fake.events[sid]["title"] = "R2"
        self.sync()
        ev = self.store.get(lid)
        self.assertEqual((ev.title, ev.reminder), ("R2", 30))
        self.assertEqual(self.store.pending_count(), 0)

    def test_bad_token(self):
        self.engine.token_getter = lambda: "wrong"
        self.assertEqual(self.sync(), "auth")

    def test_server_rejects_change(self):
        t = local_aware(self.today + timedelta(days=1, hours=8))
        ev = Event(calendar_id=101, title="X", start=t, end=t + timedelta(hours=1))
        self.store.save_local(ev)
        # Break the request: remove title on the wire by monkeypatching
        orig = Event.to_api
        Event.to_api = lambda self, base_raw=None, notify=False: {k: v for k, v in orig(self, base_raw, notify).items() if k != "title"}
        try:
            self.assertEqual(self.sync(), "ok")
        finally:
            Event.to_api = orig
        self.assertEqual(len(self.store.error_rows()), 1)
        self.assertEqual(self.sync(), "ok")
        self.assertEqual(len(self.store.error_rows()), 0)


if __name__ == "__main__":
    unittest.main()
