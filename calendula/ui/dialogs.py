"""Account (API token) and preferences dialogs."""

import os
import shutil
import threading
from pathlib import Path

from gi.repository import Gtk, Gio, GLib

from .. import secrets
from ..api import InfomaniakAPI, ApiError, AuthError, NetworkError
from ..config import MANAGER_URL, TOKEN_HELP, TOKEN_SCOPES
from .editor import REMINDERS


class AccountDialog(Gtk.Dialog):
    def __init__(self, parent, on_connected):
        super().__init__(title="Connect Infomaniak", transient_for=parent, modal=True, use_header_bar=True)
        self.on_connected = on_connected
        self.set_default_size(560, -1)
        self.add_button("Cancel", Gtk.ResponseType.CANCEL)
        self.connect_btn = self.add_button("Connect", Gtk.ResponseType.OK)
        self.connect_btn.get_style_context().add_class("suggested-action")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_border_width(20)
        intro = Gtk.Label(xalign=0, wrap=True, max_width_chars=60)
        intro.set_markup(
            "Calendula talks to your kSuite calendar through the Infomaniak API. "
            "It needs a personal <b>API token</b>, which you create once:\n\n"
            "1.  Open the Infomaniak Manager and go to the <b>API tokens</b> page "
            "(in the Developer section).\n"
            "2.  Click <b>Create a token</b> and tick these scopes:\n"
            f"      <tt>{TOKEN_SCOPES}</tt>\n"
            "3.  Confirm with your password, then copy the token and paste it below.\n\n"
            "The token is kept in your desktop keyring (the same place as your Wi-Fi passwords).")
        box.pack_start(intro, False, False, 0)
        links = Gtk.Box(spacing=8)
        for label, url in (("Open Infomaniak Manager", MANAGER_URL), ("Infomaniak's guide to tokens", TOKEN_HELP)):
            b = Gtk.Button(label=label)
            b.connect("clicked", lambda w, u=url: Gio.AppInfo.launch_default_for_uri(u, None))
            links.pack_start(b, False, False, 0)
        box.pack_start(links, False, False, 0)
        self.entry = Gtk.Entry(placeholder_text="Paste your API token here", visibility=False,
                               activates_default=True)
        self.entry.set_icon_from_icon_name(Gtk.EntryIconPosition.SECONDARY, "view-reveal-symbolic")
        self.entry.connect("icon-press", lambda e, *a: e.set_visibility(not e.get_visibility()))
        if secrets.get_token():
            self.entry.set_placeholder_text("A token is already saved – paste a new one to replace it")
        box.pack_start(self.entry, False, False, 0)
        self.status = Gtk.Label(xalign=0, wrap=True, max_width_chars=60)
        self.spinner = Gtk.Spinner()
        srow = Gtk.Box(spacing=8)
        srow.pack_start(self.spinner, False, False, 0)
        srow.pack_start(self.status, True, True, 0)
        box.pack_start(srow, False, False, 0)
        self.get_content_area().pack_start(box, True, True, 0)
        self.set_default_response(Gtk.ResponseType.OK)
        self.connect("response", self._response)
        self.show_all()

    def _response(self, dlg, resp):
        if resp != Gtk.ResponseType.OK:
            self.destroy()
            return
        self.stop_emission_by_name("response")
        token = self.entry.get_text().strip()
        if not token:
            self.status.set_text("Please paste a token first.")
            return
        self.connect_btn.set_sensitive(False)
        self.spinner.start()
        self.status.set_text("Checking the token with Infomaniak…")
        threading.Thread(target=self._check, args=(token,), daemon=True).start()

    def _check(self, token):
        api = InfomaniakAPI(token)
        try:
            prof = api.profile()
            cals = api.calendars()
            msg, ok = f"Connected as {prof.get('email') or prof.get('display_name')}: {len(cals)} calendar(s) found.", True
        except AuthError as e:
            msg, ok = f"Infomaniak refused this token. Check that it has the scopes {TOKEN_SCOPES}. ({e})", False
        except NetworkError as e:
            msg, ok = f"Could not reach Infomaniak – are you online? ({e})", False
        except ApiError as e:
            msg, ok = f"Unexpected answer: {e}", False
        GLib.idle_add(self._done, token, ok, msg)

    def _done(self, token, ok, msg):
        self.spinner.stop()
        self.connect_btn.set_sensitive(True)
        self.status.set_text(msg)
        if ok:
            where = secrets.set_token(token)
            if where == "file":
                self.status.set_text(msg + "\n(No keyring found – the token was saved in a private file.)")
            self.on_connected()
            GLib.timeout_add(1200, lambda: (self.destroy(), False)[1])
        return False


AUTOSTART = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "autostart" / "calendula.desktop"


def set_autostart(enabled):
    if enabled:
        AUTOSTART.parent.mkdir(parents=True, exist_ok=True)
        AUTOSTART.write_text(
            "[Desktop Entry]\nType=Application\nName=Calendula\nExec=calendula --background\n"
            "Icon=calendula\nX-GNOME-Autostart-enabled=true\nNoDisplay=false\n"
            "Comment=Calendar reminders\n")
    elif AUTOSTART.exists():
        AUTOSTART.unlink()


class PreferencesDialog(Gtk.Dialog):
    def __init__(self, win):
        super().__init__(title="Preferences", transient_for=win, modal=True, use_header_bar=True)
        self.win = win
        s = win.settings
        self.set_default_size(480, -1)
        g = Gtk.Grid(column_spacing=14, row_spacing=12)
        g.set_border_width(20)
        r = 0

        def label(t):
            lab = Gtk.Label(label=t, xalign=1)
            return lab

        rem = Gtk.ComboBoxText()
        for val, text in REMINDERS[1:]:
            rem.append(str(val), text)
        rem.set_active_id(str(s.get("default_reminder")))
        rem.connect("changed", lambda c: (s.set("default_reminder", int(c.get_active_id())), win.reminders_changed()))
        g.attach(label("Default reminder"), 0, r, 1, 1)
        g.attach(rem, 1, r, 1, 1)
        r += 1

        ws = Gtk.ComboBoxText()
        ws.append("0", "Monday")
        ws.append("6", "Sunday")
        ws.set_active_id(str(s.get("week_start")))
        ws.connect("changed", lambda c: (s.set("week_start", int(c.get_active_id())), win.refresh_view()))
        g.attach(label("Week starts on"), 0, r, 1, 1)
        g.attach(ws, 1, r, 1, 1)
        r += 1

        dh = Gtk.SpinButton.new_with_range(0, 12, 1)
        dh.set_value(s.get("day_start_hour"))
        dh.connect("value-changed", lambda b: s.set("day_start_hour", b.get_value_as_int()))
        g.attach(label("Scroll day view to (hour)"), 0, r, 1, 1)
        g.attach(dh, 1, r, 1, 1)
        r += 1

        si = Gtk.SpinButton.new_with_range(1, 60, 1)
        si.set_value(s.get("sync_interval"))
        si.connect("value-changed", lambda b: s.set("sync_interval", b.get_value_as_int()))
        g.attach(label("Sync every (minutes)"), 0, r, 1, 1)
        g.attach(si, 1, r, 1, 1)
        r += 1

        bg = Gtk.Switch(active=s.get("run_in_background"), halign=Gtk.Align.START)
        bg.connect("notify::active", lambda w, p: win.set_background(w.get_active()))
        g.attach(label("Keep running when closed\n(for reminders)"), 0, r, 1, 1)
        g.attach(bg, 1, r, 1, 1)
        r += 1

        al = Gtk.Switch(active=AUTOSTART.exists(), halign=Gtk.Align.START)
        al.connect("notify::active", lambda w, p: (set_autostart(w.get_active()), s.set("start_at_login", w.get_active())))
        g.attach(label("Start at login"), 0, r, 1, 1)
        g.attach(al, 1, r, 1, 1)
        r += 1

        g.attach(Gtk.Separator(), 0, r, 2, 1)
        r += 1
        acc = Gtk.Button(label="Change Infomaniak token…")
        acc.connect("clicked", lambda *a: win.show_account())
        reset = Gtk.Button(label="Re-download everything")
        reset.set_tooltip_text("Clears the local copy and fetches all calendars again. "
                               "Changes that have not been synced yet are lost.")
        reset.connect("clicked", self._reset)
        bb = Gtk.Box(spacing=8)
        bb.pack_start(acc, False, False, 0)
        bb.pack_start(reset, False, False, 0)
        g.attach(bb, 0, r, 2, 1)
        self.get_content_area().pack_start(g, True, True, 0)
        self.show_all()

    def _reset(self, *a):
        pending = self.win.store.pending_count()
        msg = "Delete the local copy and download your calendars again?"
        if pending:
            msg += f"\n\n{pending} change(s) not synced yet will be lost."
        d = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.WARNING,
                              buttons=Gtk.ButtonsType.OK_CANCEL, text=msg)
        if d.run() == Gtk.ResponseType.OK:
            self.win.store.clear_all()
            self.win.data_changed()
            self.win.engine.request()
        d.destroy()
