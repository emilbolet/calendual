"""Desktop notifications for reminders.

  Linux    libnotify through PyGObject, with "Join kMeet" / "Open" buttons. Qt's event loop on Linux runs on
           GLib, so libnotify's action callbacks arrive without a GLib main loop of our own.
  others   the tray icon's showMessage (Windows toast / macOS notification). A click opens the day.
"""

import logging

log = logging.getLogger(__name__)


class LibnotifyNotifier:
    def __init__(self, app_name, icon):
        import gi
        gi.require_version("Notify", "0.7")
        from gi.repository import Notify
        if not Notify.init(app_name):
            raise RuntimeError("libnotify init failed")
        self._n = Notify
        self._icon = icon
        self._live = []   # keep Python references, or the action callbacks are collected

    def show(self, title, body, actions):
        """actions: [(key, label, callback)]; key "default" is a click on the notification itself."""
        n = self._n.Notification.new(title, body, self._icon)
        n.set_urgency(self._n.Urgency.NORMAL)
        for key, label, cb in actions:
            n.add_action(key, label, lambda n_, a, cb=cb: cb())
        n.connect("closed", lambda n_: n_ in self._live and self._live.remove(n_))
        self._live.append(n)
        n.show()

    def close(self):
        try:
            self._n.uninit()
        except Exception:
            pass


class TrayNotifier:
    def __init__(self, tray):
        self._tray = tray
        self._click = None
        tray.messageClicked.connect(lambda: self._click and self._click())

    def show(self, title, body, actions):
        self._click = next((cb for key, _, cb in actions if key == "default"), None)
        self._tray.showMessage(title, body, self._tray.icon(), 15000)

    def close(self):
        pass


def make_notifier(app_name, icon_name, tray_factory):
    """libnotify where it works, otherwise the tray icon (created on demand by tray_factory)."""
    try:
        return LibnotifyNotifier(app_name, icon_name)
    except Exception as e:   # not Linux, or gir1.2-notify missing
        log.info("libnotify unavailable (%s), using tray notifications", e)
    tray = tray_factory()
    return TrayNotifier(tray) if tray is not None else None
