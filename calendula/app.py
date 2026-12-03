"""Gtk.Application: owns the database, sync thread, reminders and the window."""

import logging
from datetime import datetime, timedelta
from pathlib import Path

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Notify", "0.7")
from gi.repository import Gtk, Gio, GLib, Notify  # noqa: E402

from . import APP_ID, APP_NAME, __version__, secrets  # noqa: E402
from .config import Settings, ensure_dirs, LOG_FILE  # noqa: E402
from .model import occurrences  # noqa: E402
from .store import Store  # noqa: E402
from .sync import SyncEngine  # noqa: E402

log = logging.getLogger("calendula")


class CalendulaApp(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.window = None
        self._held = False
        self._notes = []

    # -- lifecycle -----------------------------------------------------------------
    def do_startup(self):
        Gtk.Application.do_startup(self)
        ensure_dirs()
        logging.basicConfig(filename=str(LOG_FILE), level=logging.INFO,
                            format="%(asctime)s %(levelname)s %(name)s: %(message)s")
        from .ui.common import install_css
        install_css()
        # Run from source, the icon is not installed: use packaging/calendula.svg.
        # Appended, so an installed icon still wins.
        self.notify_icon = "calendula"
        src_icons = Path(__file__).resolve().parent.parent / "packaging"
        if (src_icons / "calendula.svg").is_file():
            Gtk.IconTheme.get_default().append_search_path(str(src_icons))
            info = Gtk.IconTheme.get_default().lookup_icon("calendula", 48, 0)
            if info and (info.get_filename() or "").startswith(str(src_icons)):
                # not installed: the notification daemon can't see our search path, give it the file
                self.notify_icon = str(src_icons / "calendula.svg")
        Gtk.Window.set_default_icon_name("calendula")
        self.settings = Settings()
        self.store = Store()
        self.engine = SyncEngine(self.store, self.settings, secrets.get_token,
                                 on_status=lambda st: GLib.idle_add(self._on_status, st),
                                 on_changed=lambda: GLib.idle_add(self._on_changed))
        for name, cb, accel in (
                ("sync", lambda *a: self.engine.request(), "<Ctrl>r"),
                ("preferences", lambda *a: self._win().show_preferences(), "<Ctrl>comma"),
                ("account", lambda *a: self._win().show_account(), None),
                ("web", lambda *a: Gio.AppInfo.launch_default_for_uri("https://ksuite.infomaniak.com/calendar", None), None),
                ("shortcuts", lambda *a: self._shortcuts(), "<Ctrl>question"),
                ("about", lambda *a: self._about(), None),
                ("new", lambda *a: self._win().new_event(), "<Ctrl>n"),
                ("meeting", lambda *a: self._win().new_meeting(), "<Ctrl>m"),
                ("quit", lambda *a: self.quit(), "<Ctrl>q")):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self.add_action(act)
            if accel:
                self.set_accels_for_action(f"app.{name}", [accel])
        try:
            Notify.init(APP_NAME)
        except Exception:
            log.warning("notifications unavailable")
        self.monitor = Gio.NetworkMonitor.get_default()
        self.monitor.connect("network-changed", lambda m, up: up and self.engine.request(2.0))
        self.engine.start()
        self.store.prune_fired()
        GLib.timeout_add_seconds(30, self.check_reminders)
        GLib.timeout_add_seconds(5, self.check_reminders)
        self.update_hold()

    def do_command_line(self, cmd):
        args = cmd.get_arguments()[1:]
        if "--background" in args and self.window is None:
            self.update_hold()
            if not self._held:
                self.hold()
                self._held = True
        else:
            self.do_activate()
        return 0

    def do_activate(self):
        win = self._win()
        win.present()
        if not secrets.get_token():
            GLib.timeout_add(400, lambda: (win.show_account(), False)[1])

    def do_shutdown(self):
        self.engine.stop()
        try:
            Notify.uninit()
        except Exception:
            pass
        Gtk.Application.do_shutdown(self)

    def _win(self):
        if self.window is None:
            from .ui.window import MainWindow
            self.window = MainWindow(self)
            self.window.connect("delete-event", self._on_close)
            self.window.set_status(self.engine.status)
        return self.window

    def _on_close(self, win, ev):
        if self.settings.get("run_in_background"):
            win.hide()
            return True
        self.quit()
        return False

    def update_hold(self):
        want = bool(self.settings.get("run_in_background"))
        if want and not self._held:
            self.hold()
            self._held = True
        elif not want and self._held:
            self.release()
            self._held = False

    # -- sync callbacks ---------------------------------------------------------------
    def _on_status(self, st):
        if self.window:
            if st.get("state") == "ok":
                self.window.rebuild_calendars()
            self.window.set_status(st)
        return False

    def _on_changed(self):
        if self.window:
            self.window.data_changed()
        return False

    # -- reminders ----------------------------------------------------------------------
    def check_reminders(self):
        try:
            self._check_reminders()
        except Exception:
            log.exception("reminder check failed")
        return True

    def _check_reminders(self):
        now = datetime.now()
        default = self.settings.get("default_reminder")
        visible = {c["id"] for c in self.store.calendars() if c["visible"]}
        a, b = now - timedelta(minutes=10), now + timedelta(days=3)
        for ev in self.store.events():
            if ev.calendar_id not in visible:
                continue
            for o in occurrences(ev, a, b):
                m = ev.reminder if ev.reminder is not None else (default if not ev.all_day else -1)
                if m is None or m < 0:
                    continue
                trigger = o.start - timedelta(minutes=m)
                late = o.start + (timedelta(hours=12) if ev.all_day else timedelta(minutes=5))
                if trigger <= now <= late:
                    key = f"{o.key}|{m}"
                    if not self.store.was_fired(key):
                        self.store.set_fired(key)
                        self._notify(o, m)

    def _notify(self, occ, minutes):
        ev = occ.event
        if ev.all_day:
            when = "All day"
        else:
            delta = int((occ.start - datetime.now()).total_seconds() // 60)
            when = f"{occ.start:%H:%M}–{occ.end:%H:%M}"
            when += f" · in {delta} min" if delta > 0 else " · now"
        body = when + (f"\n{ev.location}" if ev.location else "")
        try:
            n = Notify.Notification.new(ev.title or "Event", body, self.notify_icon)
            n.set_urgency(Notify.Urgency.NORMAL)
            if ev.meet_url:
                n.add_action("join", "Join kMeet", lambda n_, a, url: Gio.AppInfo.launch_default_for_uri(url, None),
                             ev.meet_url)
            n.add_action("default", "Open", lambda n_, a, d: (self._win().goto_date(d), self._win().present()),
                         occ.start.date())
            n.connect("closed", lambda n_: n_ in self._notes and self._notes.remove(n_))
            self._notes.append(n)
            n.show()
        except Exception:
            log.exception("could not show notification")

    # -- small dialogs ------------------------------------------------------------------
    def _about(self):
        d = Gtk.AboutDialog(transient_for=self.window, modal=True, program_name=APP_NAME, version=__version__,
                            logo_icon_name="calendula",
                            comments="A native calendar for Infomaniak kSuite with offline sync and kMeet meetings.",
                            license_type=Gtk.License.MIT_X11)
        d.run()
        d.destroy()

    def _shortcuts(self):
        text = ("Ctrl+N  New event\nCtrl+M  New kMeet meeting\nCtrl+R  Sync now\n"
                "← / →  Previous / next\nT  Today\nD / X / W / M  Day / work week / week / month view\n"
                "Ctrl+,  Preferences\nCtrl+Q  Quit\n\n"
                "Mouse: drag an event to move it, drag its bottom edge to change the end time, "
                "drag across empty time to create an event, double-click an empty slot for a 1-hour event.")
        d = Gtk.MessageDialog(transient_for=self.window, modal=True, message_type=Gtk.MessageType.INFO,
                              buttons=Gtk.ButtonsType.CLOSE, text="Keyboard and mouse")
        d.format_secondary_text(text)
        d.run()
        d.destroy()
