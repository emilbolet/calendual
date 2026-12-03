"""Main window: header bar, sidebar with calendars, and the day/week/month views."""

from datetime import date, datetime, timedelta

from gi.repository import Gtk, Gdk, Gio, GLib

from .. import APP_NAME, secrets
from ..model import Event, occurrences, local_aware, split_rule, join_rule, guest_attendees
from ..sync import PAST_DAYS, FUTURE_DAYS
from .common import color_swatch
from .dialogs import AccountDialog, PreferencesDialog
from .editor import EventEditor, RESPONSE_DELETE
from .popover import EventPopover
from .views import TimeGridView, MonthView


class MainWindow(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title=APP_NAME)
        self.app = app
        self.settings, self.store, self.engine = app.settings, app.store, app.engine
        w, h = self.settings.get("window_size") or (1200, 800)
        self.set_default_size(w, h)
        self.set_icon_name("calendula")
        self._occ_cache = {}
        self._popover = None
        self._status = {}

        # -- header bar ---------------------------------------------------------------
        hb = Gtk.HeaderBar(show_close_button=True)
        self.hb = hb
        self.set_titlebar(hb)
        nav = Gtk.Box()
        nav.get_style_context().add_class("linked")
        for icon, tip, cb in (("go-previous-symbolic", "Previous (←)", lambda *a: self.step(-1)),):
            b = Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
            b.set_tooltip_text(tip)
            b.connect("clicked", cb)
            nav.pack_start(b, False, False, 0)
        today = Gtk.Button(label="Today")
        today.set_tooltip_text("Go to today (T)")
        today.connect("clicked", lambda *a: self.goto_date(date.today()))
        nav.pack_start(today, False, False, 0)
        nxt = Gtk.Button.new_from_icon_name("go-next-symbolic", Gtk.IconSize.BUTTON)
        nxt.set_tooltip_text("Next (→)")
        nxt.connect("clicked", lambda *a: self.step(1))
        nav.pack_start(nxt, False, False, 0)
        hb.pack_start(nav)

        switch = Gtk.Box()
        switch.get_style_context().add_class("linked")
        self.view_buttons = {}
        group = None
        for key, label in (("day", "Day"), ("workweek", "Work week"), ("week", "Week"), ("month", "Month")):
            rb = Gtk.RadioButton.new_with_label_from_widget(group, label)
            rb.set_mode(False)
            group = group or rb
            rb.connect("toggled", self._view_toggled, key)
            self.view_buttons[key] = rb
            switch.pack_start(rb, False, False, 0)
        hb.pack_start(switch)

        menu_btn = Gtk.MenuButton()
        menu_btn.set_image(Gtk.Image.new_from_icon_name("open-menu-symbolic", Gtk.IconSize.BUTTON))
        menu = Gio.Menu()
        menu.append("Sync now", "app.sync")
        menu.append("Preferences", "app.preferences")
        menu.append("Infomaniak account…", "app.account")
        menu.append("Open kSuite calendar on the web", "app.web")
        sec = Gio.Menu()
        sec.append("Keyboard shortcuts", "app.shortcuts")
        sec.append("About Calendula", "app.about")
        sec.append("Quit", "app.quit")
        menu.append_section(None, sec)
        menu_btn.set_menu_model(menu)
        hb.pack_end(menu_btn)

        self.sync_btn = Gtk.Button()
        self.sync_stack = Gtk.Stack()
        self.sync_icon = Gtk.Image.new_from_icon_name("emblem-synchronizing-symbolic", Gtk.IconSize.BUTTON)
        self.sync_spinner = Gtk.Spinner()
        self.sync_stack.add_named(self.sync_icon, "icon")
        self.sync_stack.add_named(self.sync_spinner, "spin")
        self.sync_btn.add(self.sync_stack)
        self.sync_btn.set_tooltip_text("Sync now (Ctrl+R)")
        self.sync_btn.connect("clicked", lambda *a: self.engine.request())
        hb.pack_end(self.sync_btn)

        meet = Gtk.Button()
        mb = Gtk.Box(spacing=6)
        mb.pack_start(Gtk.Image.new_from_icon_name("camera-web-symbolic", Gtk.IconSize.BUTTON), False, False, 0)
        mb.pack_start(Gtk.Label(label="Meeting"), False, False, 0)
        meet.add(mb)
        meet.set_tooltip_text("New kMeet video meeting (Ctrl+M)")
        meet.connect("clicked", lambda *a: self.new_meeting())
        hb.pack_end(meet)
        new = Gtk.Button()
        nb = Gtk.Box(spacing=6)
        nb.pack_start(Gtk.Image.new_from_icon_name("list-add-symbolic", Gtk.IconSize.BUTTON), False, False, 0)
        nb.pack_start(Gtk.Label(label="Event"), False, False, 0)
        new.add(nb)
        new.get_style_context().add_class("suggested-action")
        new.set_tooltip_text("New event (Ctrl+N)")
        new.connect("clicked", lambda *a: self.new_event())
        hb.pack_end(new)

        # -- body ------------------------------------------------------------------
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(root)
        self.infobar = Gtk.InfoBar(show_close_button=True)
        self.info_label = Gtk.Label(xalign=0, wrap=True)
        self.infobar.get_content_area().add(self.info_label)
        self.info_action = self.infobar.add_button("Connect", 1)
        self.infobar.connect("response", self._info_response)
        self.infobar.set_no_show_all(True)
        root.pack_start(self.infobar, False, False, 0)

        paned = Gtk.Paned()
        root.pack_start(paned, True, True, 0)
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        side.get_style_context().add_class("cal-sidebar")
        side.set_size_request(self.settings.get("sidebar_width"), -1)
        self.mini = Gtk.Calendar()
        self.mini.set_display_options(Gtk.CalendarDisplayOptions.SHOW_HEADING |
                                      Gtk.CalendarDisplayOptions.SHOW_DAY_NAMES |
                                      Gtk.CalendarDisplayOptions.SHOW_WEEK_NUMBERS)
        self._mini_handler = self.mini.connect("day-selected", self._mini_picked)
        self.mini.connect("month-changed", lambda *a: self._mark_mini())
        side.pack_start(self.mini, False, False, 0)
        head = Gtk.Label(label="Calendars", xalign=0)
        head.get_style_context().add_class("cal-heading")
        side.pack_start(head, False, False, 0)
        self.cal_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        side.pack_start(self.cal_list, False, False, 0)
        side.pack_end(self._legend(), False, False, 0)
        paned.pack1(side, False, False)

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=120)
        self.views = {"day": TimeGridView(self, 1), "workweek": TimeGridView(self, 5, workweek=True),
                      "week": TimeGridView(self, 7), "month": MonthView(self)}
        for k, v in self.views.items():
            self.stack.add_named(v, k)
        frame = Gtk.Frame(shadow_type=Gtk.ShadowType.NONE)
        frame.add(self.stack)
        paned.pack2(frame, True, False)

        bar = Gtk.Box(spacing=8)
        bar.get_style_context().add_class("cal-status")
        self.status_label = Gtk.Label(xalign=0)
        self.status_label.get_style_context().add_class("cal-dim")
        bar.pack_start(self.status_label, True, True, 0)
        root.pack_start(Gtk.Separator(), False, False, 0)
        root.pack_start(bar, False, False, 0)

        hb.show_all()
        self.connect("key-press-event", self._key)
        self.connect("configure-event", self._remember_size)
        root.show_all()
        self.current = self.settings.get("view") or "week"
        self.view_buttons.get(self.current, self.view_buttons["week"]).set_active(True)
        self.stack.set_visible_child_name(self.current)
        self.rebuild_calendars()
        self.refresh_view()

    # ------------------------------------------------------------------------------
    @property
    def week_start(self):
        return int(self.settings.get("week_start") or 0)

    @property
    def view(self):
        return self.views[self.current]

    def _legend(self):
        lab = Gtk.Label(xalign=0, wrap=True)
        lab.set_markup("<small>Drag events to move them · drag the bottom edge to resize · "
                       "double-click an empty slot to add an event</small>")
        lab.get_style_context().add_class("cal-dim")
        return lab

    def rebuild_calendars(self):
        for c in self.cal_list.get_children():
            self.cal_list.remove(c)
        cals = self.store.calendars()
        for c in cals:
            row = Gtk.Box(spacing=8)
            cb = Gtk.CheckButton(active=bool(c["visible"]))
            cb.connect("toggled", lambda b, cid=c["id"]: (self.store.set_visible(cid, b.get_active()), self.data_changed()))
            row.pack_start(cb, False, False, 0)
            row.pack_start(color_swatch(c["color"], 12), False, False, 0)
            name = c["name"] + ("" if c["writable"] else "  (read-only)")
            lab = Gtk.Label(label=name, xalign=0)
            lab.set_ellipsize(3)
            row.pack_start(lab, True, True, 0)
            self.cal_list.pack_start(row, False, False, 0)
        if not cals:
            lab = Gtk.Label(label="No calendars yet", xalign=0)
            lab.get_style_context().add_class("cal-dim")
            self.cal_list.pack_start(lab, False, False, 0)
        self.cal_list.show_all()

    # -- controller API used by the views ------------------------------------------------------
    def occurrences(self, a, b):
        vis = tuple(sorted(c["id"] for c in self.store.calendars() if c["visible"]))
        key = (self.store.revision, a, b, vis)
        if key in self._occ_cache:
            return self._occ_cache[key]
        if len(self._occ_cache) > 30:
            self._occ_cache.clear()
        visible = set(vis)
        out = []
        for ev in self.store.events():
            if ev.calendar_id in visible:
                out.extend(occurrences(ev, a, b))
        out.sort(key=lambda o: (o.start, o.end))
        self._occ_cache[key] = out
        return out

    def color_for(self, ev):
        cal = self.store.calendar(ev.calendar_id)
        return (cal or {}).get("color") or ev.color

    def can_edit(self, ev):
        cal = self.store.calendar(ev.calendar_id)
        return bool(cal and cal["writable"])

    def show_event(self, occ, widget, rect):
        if self._popover:
            self._popover.destroy()
        self._popover = EventPopover(self, occ, widget, rect)
        self._popover.popup()

    def goto_day(self, d):
        for v in self.views.values():
            v.anchor = d
        self.view_buttons["day"].set_active(True)
        self.refresh_view()

    def goto_date(self, d):
        for v in self.views.values():
            v.anchor = d
        self.refresh_view()
        if self.current in ("day", "workweek", "week") and d == date.today():
            self.view.scroll_to_hour(max(0, datetime.now().hour - 2))

    def step(self, direction):
        self.view.step(direction)
        a = self.view.anchor
        for k, v in self.views.items():
            if v is not self.view:
                v.anchor = a
        self.refresh_view()

    # -- event actions -------------------------------------------------------------------------
    def _default_calendar(self):
        cals = [c for c in self.store.calendars() if c["writable"]]
        if not cals:
            return None
        pref = self.settings.get("default_calendar")
        for c in cals:
            if c["id"] == pref:
                return c["id"]
        for c in cals:
            if c["is_default"]:
                return c["id"]
        return cals[0]["id"]

    def _next_slot(self, minutes=60):
        base = datetime.combine(self.view.anchor, datetime.now().time()) \
            if self.view.anchor != date.today() else datetime.now()
        if self.view.anchor != date.today():
            base = datetime.combine(self.view.anchor, datetime.min.time()) + timedelta(hours=9)
        else:
            base = (base + timedelta(minutes=30)).replace(second=0, microsecond=0)
            base = base.replace(minute=0 if base.minute < 30 else 30)
        return base, base + timedelta(minutes=minutes)

    def new_event(self):
        s, e = self._next_slot()
        self.create_event(s, e, False)

    def new_meeting(self):
        s, e = self._next_slot(30)
        self.create_event(s, e, False, with_kmeet=True)

    def create_event(self, start, end, all_day, with_kmeet=False):
        cid = self._default_calendar()
        if cid is None:
            if not secrets.get_token():
                self.show_account()
            else:
                self._message("No writable calendar yet", "Wait for the first sync to finish, then try again.")
            return
        if all_day:
            ev = Event(calendar_id=cid, title="", start=start, end=end, all_day=True)
        else:
            ev = Event(calendar_id=cid, title="", start=local_aware(start), end=local_aware(end))
        self._run_editor(ev, None, True, with_kmeet)

    def edit_event(self, occ):
        ev = self.store.get(occ.event.local_id)
        if ev:
            self._run_editor(ev, occ, False)

    def _run_editor(self, ev, occ, is_new, with_kmeet=False):
        dlg = EventEditor(self, self, ev, occ, is_new, with_kmeet)
        while True:
            resp = dlg.run()
            if resp == Gtk.ResponseType.OK:
                if not dlg.validate():
                    continue
                new, notify, kmeet, only_local = dlg.result()
                if only_local:
                    self.store.set_local_reminder(new.local_id, new.reminder)
                else:
                    self.store.save_local(new, notify=notify, kmeet=kmeet)
                    self.settings.set("default_calendar", new.calendar_id)
                    self.engine.request(1.0)
                self.data_changed()
            elif resp == RESPONSE_DELETE:
                dlg.destroy()
                self.delete_occurrence(occ) if occ else self._delete_event(ev)
                return
            break
        dlg.destroy()

    def _ask(self, title, text, buttons, check_label=None):
        d = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
                              text=title, secondary_text=text)
        for label, resp in buttons:
            b = d.add_button(label, resp)
            if resp == 2:
                b.get_style_context().add_class("destructive-action")
        check = None
        if check_label:
            check = Gtk.CheckButton(label=check_label, active=True)
            d.get_message_area().pack_start(check, False, False, 0)
            check.show()
        resp = d.run()
        checked = check.get_active() if check else False
        d.destroy()
        return resp, checked

    def _message(self, title, text):
        d = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.INFO,
                              buttons=Gtk.ButtonsType.OK, text=title, secondary_text=text)
        d.run()
        d.destroy()

    def _guests_label(self, ev):
        profile = self.store.meta("profile", {}) or {}
        n = len(guest_attendees(ev, profile))
        return f"Notify the {n} participant(s) by e-mail" if n else None

    def delete_occurrence(self, occ):
        ev = self.store.get(occ.event.local_id)
        if ev is None:
            return
        if not ev.is_recurring:
            return self._delete_event(ev)
        first = occurrences(ev, occ.start - timedelta(days=3650), occ.start + timedelta(seconds=1))
        is_first = bool(first) and first[0].start == occ.start
        buttons = [("Cancel", Gtk.ResponseType.CANCEL), ("Delete all occurrences", 2)]
        if not is_first:
            buttons.insert(1, ("This and all later ones", 3))
        resp, notify = self._ask(f"Delete “{ev.title}”?",
                                 "This is a repeating event.", buttons, self._guests_label(ev))
        if resp == 2:
            self.store.delete_local(ev.local_id, notify=notify)
        elif resp == 3:
            base, count, until = split_rule(ev.rrule)
            ev.rrule = join_rule(base, None, occ.start.date() - timedelta(days=1))
            self.store.save_local(ev, notify=notify)
        else:
            return
        self.engine.request(1.0)
        self.data_changed()

    def _delete_event(self, ev):
        resp, notify = self._ask(f"Delete “{ev.title}”?", "", [("Cancel", Gtk.ResponseType.CANCEL), ("Delete", 2)],
                                 self._guests_label(ev))
        if resp == 2:
            self.store.delete_local(ev.local_id, notify=notify)
            self.engine.request(1.0)
            self.data_changed()

    def move_occurrence(self, occ, new_start, new_end):
        ev = self.store.get(occ.event.local_id)
        if ev is None:
            return
        if ev.is_recurring:
            resp, _ = self._ask(f"Move “{ev.title}”?",
                                "This is a repeating event. Moving it moves all its occurrences.",
                                [("Cancel", Gtk.ResponseType.CANCEL), ("Move all", Gtk.ResponseType.OK)])
            if resp != Gtk.ResponseType.OK:
                self.refresh_view()
                return
        delta = new_start - occ.start
        dur = new_end - new_start
        if ev.is_recurring:
            ev.start = ev.start + delta
            ev.end = ev.start + dur
        elif ev.all_day:
            ev.start, ev.end = new_start, new_end
        else:
            ev.start, ev.end = local_aware(new_start), local_aware(new_end)
        notify = False
        label = self._guests_label(ev)
        if label:
            resp, notify = self._ask("Send an update to the participants?", "",
                                     [("Don't send", Gtk.ResponseType.NO), ("Send", Gtk.ResponseType.YES)])
            notify = resp == Gtk.ResponseType.YES
        self.store.save_local(ev, notify=notify)
        self.engine.request(1.0)
        self.data_changed()

    def discard_change(self, ev):
        self.store.discard_local_change(ev.local_id)
        self.engine.request()
        self.data_changed()

    # -- refresh -------------------------------------------------------------------------------
    def data_changed(self):
        self._occ_cache.clear()
        self.refresh_view()

    def reminders_changed(self):
        self.app.check_reminders()

    def refresh_view(self):
        v = self.view
        v.refresh()
        self.hb.set_title(v.title())
        self.hb.set_subtitle(self._status_text())
        a, b = v.range()
        today = datetime.now()
        if a < today - timedelta(days=PAST_DAYS) or b > today + timedelta(days=FUTURE_DAYS):
            self.engine.request_range(a.date(), b.date())
        self.mini.handler_block(self._mini_handler)
        anchor = v.anchor
        self.mini.select_month(anchor.month - 1, anchor.year)
        self.mini.select_day(anchor.day)
        self.mini.handler_unblock(self._mini_handler)
        self._mark_mini()

    def _mark_mini(self):
        self.mini.clear_marks()
        y, m, _ = self.mini.get_date()
        first = datetime(y, m + 1, 1)
        nxt = datetime(y + (m + 1) // 12, (m + 1) % 12 + 1, 1)
        for o in self.occurrences(first, nxt):
            d = o.start
            while d < o.end and d < nxt:
                if d >= first:
                    self.mini.mark_day(d.day)
                d = datetime.combine(d.date() + timedelta(days=1), datetime.min.time())

    def _mini_picked(self, cal):
        y, m, d = cal.get_date()
        self.goto_date(date(y, m + 1, d))

    def _view_toggled(self, btn, key):
        if not btn.get_active():
            return
        anchor = self.view.anchor if hasattr(self, "current") else date.today()
        self.current = key
        self.views[key].anchor = anchor
        self.settings.set("view", key)
        self.stack.set_visible_child_name(key)
        self.refresh_view()

    def _key(self, w, ev):
        focus = self.get_focus()
        if isinstance(focus, Gtk.Entry):
            return False
        k = Gdk.keyval_name(ev.keyval)
        if ev.state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK):
            return False
        if k in ("Left", "Page_Up"):
            self.step(-1)
        elif k in ("Right", "Page_Down"):
            self.step(1)
        elif k in ("t", "T"):
            self.goto_date(date.today())
        elif k in ("d", "D"):
            self.view_buttons["day"].set_active(True)
        elif k in ("w", "W"):
            self.view_buttons["week"].set_active(True)
        elif k in ("x", "X"):
            self.view_buttons["workweek"].set_active(True)
        elif k in ("m", "M"):
            self.view_buttons["month"].set_active(True)
        else:
            return False
        return True

    def _remember_size(self, *a):
        if not self.is_maximized():
            w, h = self.get_size()
            if [w, h] != self.settings.get("window_size"):
                GLib.timeout_add(500, self._save_size)
        return False

    def _save_size(self):
        if not self.is_maximized():
            self.settings.set("window_size", list(self.get_size()))
        return False

    # -- sync status ---------------------------------------------------------------------------
    def _status_text(self):
        st = self._status or self.engine.status
        state = st.get("state")
        pending = st.get("pending") or 0
        wait = f" · {pending} change(s) waiting" if pending else ""
        if state == "syncing":
            return "Syncing…"
        if state == "ok":
            t = datetime.fromtimestamp(st["last_sync"]).strftime("%H:%M") if st.get("last_sync") else ""
            err = f" · ⚠ {st.get('errors')} change(s) refused" if st.get("errors") else ""
            return f"Synced {t}{wait}{err}"
        if state == "offline":
            return f"Offline{wait}"
        if state == "auth":
            return "Not signed in"
        if state == "no-account":
            return "Not connected"
        if state == "error":
            return f"Sync problem{wait}"
        return ""

    def set_status(self, st):
        self._status = st
        state = st.get("state")
        if state == "syncing":
            self.sync_stack.set_visible_child_name("spin")
            self.sync_spinner.start()
        else:
            self.sync_spinner.stop()
            self.sync_stack.set_visible_child_name("icon")
        self.hb.set_subtitle(self._status_text())
        msg = st.get("message") or ""
        if state == "offline":
            self.status_label.set_text(msg)
        elif state == "ok":
            self.status_label.set_text(msg or "All changes are saved on Infomaniak.")
        else:
            self.status_label.set_text(msg if state != "syncing" else "")
        warn = self.store.meta("kmeet_warning")
        if state in ("auth", "no-account"):
            self._show_info(msg, Gtk.MessageType.WARNING, "Connect")
        elif state == "error":
            self._show_info(msg, Gtk.MessageType.ERROR, "Retry")
        elif warn and state == "ok":
            self._show_info(warn, Gtk.MessageType.INFO, None)
            self.store.set_meta("kmeet_warning", None)
        elif state == "ok":
            self.infobar.hide()
        tip = {"offline": "Offline – will retry automatically", "auth": "Token refused"}.get(state, "Sync now (Ctrl+R)")
        self.sync_btn.set_tooltip_text(tip)

    def _show_info(self, text, kind, action):
        self.info_label.set_text(text)
        self.infobar.set_message_type(kind)
        self._info_kind = action
        if action:
            self.info_action.set_label(action)
            self.info_action.show()
        else:
            self.info_action.hide()
        self.info_label.show()
        self.infobar.show()

    def _info_response(self, bar, resp):
        if resp == 1:
            if getattr(self, "_info_kind", None) == "Connect":
                self.show_account()
            else:
                self.engine.request()
        bar.hide()

    def show_account(self):
        AccountDialog(self, lambda: (self.engine.request(), self.infobar.hide()))

    def show_preferences(self):
        d = PreferencesDialog(self)
        d.run()
        d.destroy()

    def set_background(self, enabled):
        self.settings.set("run_in_background", enabled)
        self.app.update_hold()
