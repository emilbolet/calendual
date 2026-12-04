"""The application: owns the database, sync thread, reminders, notifications and the window."""

import getpass
import hashlib
import logging
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

from . import APP_ID, APP_NAME, __version__, secrets
from .config import Settings, ensure_dirs, LOG_FILE, DATA_DIR
from .model import occurrences
from .qt import QtCore, QtGui, QtWidgets, QtNetwork, Signal, BINDING
from .store import Store
from .sync import SyncEngine
from .system import OS

log = logging.getLogger("calendula")

PACKAGING = Path(__file__).resolve().parent.parent / "packaging"   # icon when run from source


def _server_name():
    """One running Calendula per user and data folder (so a mock run never talks to the real one)."""
    tag = hashlib.sha1(str(DATA_DIR).encode()).hexdigest()[:10]
    return f"{APP_ID}-{getpass.getuser()}-{tag}"


GTK_DESKTOPS = ("X-CINNAMON", "CINNAMON", "GNOME", "MATE", "XFCE", "UNITY", "BUDGIE", "PANTHEON", "LXDE")


def _follow_gtk_theme(env=os.environ):
    """On GTK desktops (Mint's Cinnamon, GNOME, MATE, Xfce), use Qt's gtk3 platform theme so Calendula takes
    the desktop's colours, fonts, dark mode and file dialogs. Must run before QApplication exists.
    Needs qt6-gtk-platformtheme; without it Qt quietly keeps its own theme."""
    if OS != "linux" or env.get("QT_QPA_PLATFORMTHEME"):
        return
    desktop = env.get("XDG_CURRENT_DESKTOP", "").upper().split(":")
    if any(d in GTK_DESKTOPS for d in desktop):
        env["QT_QPA_PLATFORMTHEME"] = "gtk3"


class CalendulaApp(QtCore.QObject):
    _status = Signal(object)     # from the sync thread, delivered on the UI thread
    _changed = Signal()

    def __init__(self, argv=None):
        _follow_gtk_theme()
        self.qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(list(argv or sys.argv))
        super().__init__()
        self.qapp.setApplicationName(APP_NAME)
        self.qapp.setApplicationVersion(__version__)
        self.qapp.setOrganizationDomain("calendula.org")
        self.qapp.setDesktopFileName(APP_ID)
        self.qapp.setQuitOnLastWindowClosed(False)   # the window decides: hide (background) or quit
        self.window = None
        self.tray = None
        self.notifier = None
        self.server = None
        self.started = False

    # -- lifecycle -----------------------------------------------------------------
    def run(self, argv):
        """Returns the process exit status."""
        background = "--background" in argv[1:]
        if self._forward(b"background" if background else b"activate"):
            return 0
        self._listen()
        self.startup()
        if not background:
            self.activate()
        try:
            return self.qapp.exec()
        finally:
            self.shutdown()

    def startup(self):
        ensure_dirs()
        logging.basicConfig(filename=str(LOG_FILE), level=logging.INFO,
                            format="%(asctime)s %(levelname)s %(name)s: %(message)s")
        log.info("Calendula %s starting (%s, Qt binding %s)", __version__, OS, BINDING)
        self.icon, self.notify_icon = self._icon()
        self.qapp.setWindowIcon(self.icon)
        self.settings = Settings()
        self.store = Store()
        self._status.connect(self._on_status)
        self._changed.connect(self._on_changed)
        self.engine = SyncEngine(self.store, self.settings, secrets.get_token,
                                 on_status=self._status.emit, on_changed=self._changed.emit)
        self.actions = {}
        for name, text, cb, keys in (
                ("sync", "Sync now", lambda: self.engine.request(), "Ctrl+R"),
                ("preferences", "Preferences", lambda: self._win().show_preferences(), "Ctrl+,"),
                ("account", "Infomaniak account…", lambda: self._win().show_account(), None),
                ("web", "Open kSuite calendar on the web",
                 lambda: QtGui.QDesktopServices.openUrl(QtCore.QUrl("https://ksuite.infomaniak.com/calendar")), None),
                ("shortcuts", "Keyboard shortcuts", self._shortcuts, "Ctrl+?"),
                ("about", "About Calendula", self._about, None),
                ("new", "New event", lambda: self._win().new_event(), "Ctrl+N"),
                ("meeting", "New kMeet meeting", lambda: self._win().new_meeting(), "Ctrl+M"),
                ("quit", "Quit", self.quit, "Ctrl+Q")):
            act = QtGui.QAction(text, self)
            act.triggered.connect(lambda checked=False, cb=cb: cb())
            if keys:
                act.setShortcut(QtGui.QKeySequence(keys))
                act.setShortcutContext(QtCore.Qt.ShortcutContext.WindowShortcut)
            self.actions[name] = act
        self.actions["preferences"].setMenuRole(QtGui.QAction.MenuRole.PreferencesRole)
        self.actions["about"].setMenuRole(QtGui.QAction.MenuRole.AboutRole)
        self.actions["quit"].setMenuRole(QtGui.QAction.MenuRole.QuitRole)
        self.notifier = self._make_notifier()
        self._watch_network()
        self.engine.start()
        self.store.prune_fired()
        self._reminder_timer = QtCore.QTimer(self)
        self._reminder_timer.timeout.connect(self.check_reminders)
        self._reminder_timer.start(30_000)
        QtCore.QTimer.singleShot(5_000, self.check_reminders)
        self.update_background()
        self.started = True

    def activate(self):
        win = self._win()
        win.show()
        if win.isMinimized():
            win.showNormal()
        win.raise_()
        win.activateWindow()
        if not secrets.get_token():
            QtCore.QTimer.singleShot(400, win.show_account)

    def quit(self):
        self.qapp.quit()

    def shutdown(self):
        if not self.started:
            return
        self.started = False
        if self.window:
            self.window._save_size()
        self.engine.stop()
        if self.notifier:
            self.notifier.close()
        if self.server:
            self.server.close()
        if self.tray:
            self.tray.hide()
        self.store.close()

    def _win(self):
        if self.window is None:
            from .ui.window import MainWindow
            self.window = MainWindow(self)
            self.window.set_status(self.engine.status)
        return self.window

    # -- single instance -----------------------------------------------------------------
    def _forward(self, message):
        """Hand the request to an already running Calendula. True if one answered."""
        sock = QtNetwork.QLocalSocket()
        sock.connectToServer(_server_name())
        if not sock.waitForConnected(500):
            return False
        sock.write(message)
        sock.flush()
        sock.waitForBytesWritten(1000)
        sock.disconnectFromServer()
        return True

    def _listen(self):
        QtNetwork.QLocalServer.removeServer(_server_name())   # stale socket after a crash
        self.server = QtNetwork.QLocalServer(self)
        self.server.newConnection.connect(self._incoming)
        if not self.server.listen(_server_name()):
            log.warning("single-instance server: %s", self.server.errorString())

    def _incoming(self):
        while self.server.hasPendingConnections():
            conn = self.server.nextPendingConnection()
            conn.readyRead.connect(lambda c=conn: self._message(c))

    def _message(self, conn):
        msg = bytes(conn.readAll()).strip()
        conn.disconnectFromServer()
        if msg == b"activate":
            self.activate()

    # -- background, tray, network ---------------------------------------------------------------
    def update_background(self):
        """Keep running hidden for reminders? On Windows and macOS a tray icon shows that we do."""
        want = bool(self.settings.get("run_in_background"))
        if OS != "linux":
            tray = self._tray()
            if tray is not None:
                tray.setVisible(want)

    def _tray(self):
        if self.tray is None and QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QtWidgets.QSystemTrayIcon(self.icon, self)
            self.tray.setToolTip(APP_NAME)
            menu = QtWidgets.QMenu()
            menu.addAction("Open Calendula", self.activate)
            menu.addAction(self.actions["new"])
            menu.addAction(self.actions["sync"])
            menu.addSeparator()
            menu.addAction(self.actions["quit"])
            self.tray.setContextMenu(menu)
            self._tray_menu = menu
            self.tray.activated.connect(
                lambda reason: reason == QtWidgets.QSystemTrayIcon.ActivationReason.Trigger and self.activate())
        return self.tray

    def _make_notifier(self):
        from .ui.notify import make_notifier
        if OS != "linux":
            tray = self._tray()
            return make_notifier(APP_NAME, self.notify_icon, lambda: tray)
        return make_notifier(APP_NAME, self.notify_icon, self._tray)

    def _watch_network(self):
        NI = getattr(QtNetwork, "QNetworkInformation", None)
        if NI is None:
            return
        try:
            loaded = NI.loadDefaultBackend() if hasattr(NI, "loadDefaultBackend") \
                else NI.load(NI.Feature.Reachability)
            inst = NI.instance() if loaded else None
            if inst is not None:
                inst.reachabilityChanged.connect(self._reachability)
        except Exception:
            log.info("no network information backend")

    def _reachability(self, reach):
        NI = QtNetwork.QNetworkInformation
        if reach == NI.Reachability.Online:
            self.engine.request(2.0)

    def _icon(self):
        """(QIcon for windows, icon name or file for notifications)."""
        if QtGui.QIcon.hasThemeIcon("calendula"):
            return QtGui.QIcon.fromTheme("calendula"), "calendula"
        svg = PACKAGING / "calendula.svg"
        if svg.is_file():                 # running from source: the icon is not installed
            return QtGui.QIcon(str(svg)), str(svg)
        return QtGui.QIcon(), "calendula"

    # -- sync callbacks ---------------------------------------------------------------
    def _on_status(self, st):
        if self.window:
            if st.get("state") == "ok":
                self.window.rebuild_calendars()
            self.window.set_status(st)

    def _on_changed(self):
        if self.window:
            self.window.data_changed()

    # -- reminders ----------------------------------------------------------------------
    def check_reminders(self):
        try:
            self._check_reminders()
        except Exception:
            log.exception("reminder check failed")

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
        if self.notifier is None:
            log.warning("no way to show the reminder for %s", ev.title)
            return
        day = occ.start.date()

        def open_day():
            self.activate()
            self._win().goto_date(day)
        actions = []
        if ev.meet_url:
            actions.append(("join", "Join kMeet",
                            lambda url=ev.meet_url: QtGui.QDesktopServices.openUrl(QtCore.QUrl(url))))
        actions.append(("default", "Open", open_day))
        try:
            self.notifier.show(ev.title or "Event", body, actions)
        except Exception:
            log.exception("could not show notification")

    # -- small dialogs ------------------------------------------------------------------
    def _about(self):
        QtWidgets.QMessageBox.about(
            self.window, f"About {APP_NAME}",
            f"<h3>{APP_NAME} {__version__}</h3>"
            "<p>A native calendar for Infomaniak kSuite with offline sync and kMeet meetings.</p>"
            f"<p>MIT licence · Qt {QtCore.qVersion()} ({BINDING})</p>")

    def _shortcuts(self):
        text = ("Ctrl+N  New event\nCtrl+M  New kMeet meeting\nCtrl+R  Sync now\n"
                "← / →  Previous / next\nT  Today\nD / X / W / M  Day / work week / week / month view\n"
                "Ctrl+,  Preferences\nCtrl+Q  Quit\n\n"
                "Mouse: drag an event to move it, drag its bottom edge to change the end time, "
                "drag across empty time to create an event, double-click an empty slot for a 1-hour event.")
        if OS == "macos":
            text = text.replace("Ctrl+", "⌘")
        QtWidgets.QMessageBox.information(self.window, "Keyboard and mouse", text)
