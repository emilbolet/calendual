"""Create / edit event dialog."""

from datetime import date, datetime, time, timedelta

from gi.repository import Gtk, Gdk, Gio, GLib

from ..config import LOCAL_TZ_NAME
from ..model import (build_attendees, classify_rule, join_rule, local_aware, preset_rule,
                     random_kmeet_url, split_rule)
from .common import color_swatch

REMINDERS = [(None, "Default"), (-1, "No reminder"), (0, "At start time"), (5, "5 minutes before"),
             (10, "10 minutes before"), (15, "15 minutes before"), (30, "30 minutes before"),
             (60, "1 hour before"), (120, "2 hours before"), (1440, "1 day before"), (2880, "2 days before")]

RESPONSE_DELETE = 10


class DateButton(Gtk.MenuButton):
    def __init__(self, d, on_change=None):
        super().__init__()
        self._date = d
        self.on_change = on_change
        self.cal = Gtk.Calendar()
        self.cal.connect("day-selected", self._picked)
        pop = Gtk.Popover()
        pop.add(self.cal)
        self.cal.show()
        self.set_popover(pop)
        self._sync(False)

    def _sync(self, notify=True):
        self.set_label(self._date.strftime("%a %-d %b %Y"))
        self.cal.handler_block_by_func(self._picked)
        self.cal.select_month(self._date.month - 1, self._date.year)
        self.cal.select_day(self._date.day)
        self.cal.handler_unblock_by_func(self._picked)
        if notify and self.on_change:
            self.on_change(self)

    def _picked(self, cal):
        y, m, d = cal.get_date()
        nd = date(y, m + 1, d)
        if nd != self._date:
            self._date = nd
            self._sync()
            self.get_popover().popdown()

    def get_date(self):
        return self._date

    def set_date(self, d, notify=False):
        self._date = d
        self._sync(notify)


class TimeCombo(Gtk.ComboBoxText):
    def __init__(self, t, on_change=None):
        super().__init__(has_entry=True)
        for h in range(24):
            for m in (0, 15, 30, 45):
                self.append_text(f"{h:02d}:{m:02d}")
        self.get_child().set_width_chars(6)
        self.on_change = on_change
        self.set_time(t)
        self.connect("changed", lambda *a: self.on_change and self.get_time() and self.on_change(self))

    def get_time(self):
        txt = self.get_child().get_text().strip().replace(".", ":").replace(" ", "")
        try:
            if ":" in txt:
                h, m = txt.split(":", 1)
            elif len(txt) in (3, 4):
                h, m = txt[:-2], txt[-2:]
            else:
                h, m = txt, "0"
            return time(int(h), int(m))
        except ValueError:
            return None

    def set_time(self, t):
        self.get_child().set_text(f"{t.hour:02d}:{t.minute:02d}")


def _row_label(text):
    lab = Gtk.Label(label=text, xalign=1)
    lab.get_style_context().add_class("cal-dim")
    lab.set_valign(Gtk.Align.CENTER)
    return lab


class EventEditor(Gtk.Dialog):
    def __init__(self, ctl, parent, event, occ=None, is_new=False, with_kmeet=False):
        super().__init__(title="New event" if is_new else "Edit event", transient_for=parent, modal=True,
                         use_header_bar=True)
        self.ctl, self.orig, self.occ, self.is_new = ctl, event, occ, is_new
        self.ev = event.copy()
        self.set_default_size(600, 760)
        self.add_button("Cancel", Gtk.ResponseType.CANCEL)
        if not is_new:
            self.add_button("Delete", RESPONSE_DELETE).get_style_context().add_class("destructive-action")
        save = self.add_button("Save", Gtk.ResponseType.OK)
        save.get_style_context().add_class("suggested-action")
        self.set_default_response(Gtk.ResponseType.OK)

        start = occ.start if occ else self._naive(event.start)
        end = occ.end if occ else self._naive(event.end)
        if event.all_day:
            end = end - timedelta(days=1)

        g = Gtk.Grid(column_spacing=12, row_spacing=10)
        g.set_border_width(18)
        row = 0

        self.title = Gtk.Entry(text=event.title, placeholder_text="Event title", activates_default=True)
        self.title.set_hexpand(True)
        g.attach(self.title, 0, row, 2, 1)
        row += 1

        # calendar
        self.cal_combo = Gtk.ComboBoxText()
        cals = [c for c in ctl.store.calendars() if c["writable"] or c["id"] == event.calendar_id]
        for c in cals:
            self.cal_combo.append(str(c["id"]), c["name"])
        self.cal_combo.set_active_id(str(event.calendar_id))
        if self.cal_combo.get_active() < 0 and cals:
            self.cal_combo.set_active(0)
        cbox = Gtk.Box(spacing=8)
        self.cal_swatch_box = Gtk.Box()
        cbox.pack_start(self.cal_swatch_box, False, False, 0)
        cbox.pack_start(self.cal_combo, False, False, 0)
        self.cal_combo.connect("changed", lambda *a: self._update_swatch())
        g.attach(_row_label("Calendar"), 0, row, 1, 1)
        g.attach(cbox, 1, row, 1, 1)
        row += 1

        self.all_day = Gtk.CheckButton(label="All day", active=event.all_day)
        self.all_day.connect("toggled", lambda *a: self._update_sensitivity())
        g.attach(self.all_day, 1, row, 1, 1)
        row += 1

        self.sdate = DateButton(start.date(), self._start_changed)
        self.stime = TimeCombo(start.time() if not event.all_day else time(9), self._start_changed)
        self.edate = DateButton(end.date())
        self.etime = TimeCombo(end.time() if not event.all_day else time(10))
        for lbl, d, t in (("Starts", self.sdate, self.stime), ("Ends", self.edate, self.etime)):
            b = Gtk.Box(spacing=6)
            b.pack_start(d, False, False, 0)
            b.pack_start(t, False, False, 0)
            g.attach(_row_label(lbl), 0, row, 1, 1)
            g.attach(b, 1, row, 1, 1)
            row += 1
        self._last_start = self._start_value()
        self.time_error = Gtk.Label(xalign=0)
        self.time_error.get_style_context().add_class("cal-error")
        g.attach(self.time_error, 1, row, 1, 1)
        row += 1

        # repeat
        base, count, until = split_rule(event.rrule)
        kind = classify_rule(base, start)
        self.repeat = Gtk.ComboBoxText()
        self._fill_repeat(start.date())
        self.repeat.set_active_id(kind)
        self.repeat.connect("changed", lambda *a: self._update_sensitivity())
        self.custom_rule = Gtk.Entry(text=base if kind == "custom" else "",
                                     placeholder_text="e.g. FREQ=WEEKLY;INTERVAL=2;BYDAY=TU")
        self.ends = Gtk.ComboBoxText()
        for k, t in (("never", "Forever"), ("until", "Until"), ("count", "Number of times")):
            self.ends.append(k, t)
        self.ends.set_active_id("count" if count else ("until" if until else "never"))
        self.ends.connect("changed", lambda *a: self._update_sensitivity())
        self.until = DateButton(until or (start.date() + timedelta(days=90)))
        self.count = Gtk.SpinButton.new_with_range(1, 999, 1)
        self.count.set_value(count or 10)
        rbox = Gtk.Box(spacing=6)
        rbox.pack_start(self.repeat, False, False, 0)
        rbox.pack_start(self.ends, False, False, 0)
        rbox.pack_start(self.until, False, False, 0)
        rbox.pack_start(self.count, False, False, 0)
        g.attach(_row_label("Repeat"), 0, row, 1, 1)
        g.attach(rbox, 1, row, 1, 1)
        row += 1
        g.attach(self.custom_rule, 1, row, 1, 1)
        self.custom_row = row
        row += 1
        if occ is not None and event.is_recurring:
            note = Gtk.Label(xalign=0, label="This is a repeating event: changes apply to all its occurrences.")
            note.get_style_context().add_class("cal-dim")
            note.set_line_wrap(True)
            g.attach(note, 1, row, 1, 1)
            row += 1

        # reminder (local)
        self.reminder = Gtk.ComboBoxText()
        default = ctl.settings.get("default_reminder")
        for val, text in REMINDERS:
            if val is None:
                text = "Default (" + (dict(REMINDERS).get(default, f"{default} min") if default is not None and default >= 0
                                      else "none") + ")"
            self.reminder.append("d" if val is None else str(val), text)
        self.reminder.set_active_id("d" if event.reminder is None else str(event.reminder))
        if self.reminder.get_active() < 0:
            self.reminder.append(str(event.reminder), f"{event.reminder} minutes before")
            self.reminder.set_active_id(str(event.reminder))
        g.attach(_row_label("Reminder"), 0, row, 1, 1)
        rb = Gtk.Box(spacing=8)
        rb.pack_start(self.reminder, False, False, 0)
        hint = Gtk.Label(label="notification on this PC")
        hint.get_style_context().add_class("cal-dim")
        rb.pack_start(hint, False, False, 0)
        g.attach(rb, 1, row, 1, 1)
        row += 1

        self.location = Gtk.Entry(text=event.location, placeholder_text="Add a place")
        g.attach(_row_label("Location"), 0, row, 1, 1)
        g.attach(self.location, 1, row, 1, 1)
        row += 1

        # kMeet
        g.attach(Gtk.Separator(), 0, row, 2, 1)
        row += 1
        self.kmeet = Gtk.CheckButton(label="Add a kMeet video meeting",
                                     active=bool(event.meet_url or event.kmeet_pending or with_kmeet))
        self.kmeet.connect("toggled", lambda *a: self._update_sensitivity())
        g.attach(_row_label("Video"), 0, row, 1, 1)
        g.attach(self.kmeet, 1, row, 1, 1)
        row += 1
        self.kmeet_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.kopts = {}
        if is_new:
            for key, text in (("lobby_enabled", "Waiting room – you let people in"),
                              ("password_enabled", "Require a password"),
                              ("start_audio_muted", "Microphones muted when people join"),
                              ("e2ee_enabled", "End-to-end encryption")):
                cb = Gtk.CheckButton(label=text)
                self.kopts[key] = cb
                self.kmeet_box.pack_start(cb, False, False, 0)
            info = Gtk.Label(xalign=0, label="The meeting room is created on Infomaniak at the next sync.")
            info.get_style_context().add_class("cal-dim")
            self.kmeet_box.pack_start(info, False, False, 0)
        elif event.meet_url:
            lb = Gtk.Box(spacing=6)
            link = Gtk.Label(label=event.meet_url, xalign=0, selectable=True)
            link.set_ellipsize(3)
            lb.pack_start(link, True, True, 0)
            for icon, tip, cb in (("edit-copy-symbolic", "Copy link", self._copy),
                                  ("camera-web-symbolic", "Join now", self._join)):
                b = Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
                b.set_tooltip_text(tip)
                b.connect("clicked", cb)
                lb.pack_start(b, False, False, 0)
            self.kmeet_box.pack_start(lb, False, False, 0)
        g.attach(self.kmeet_box, 1, row, 1, 1)
        row += 1

        # participants
        g.attach(Gtk.Separator(), 0, row, 2, 1)
        row += 1
        self.emails = [a.get("address") for a in event.attendees if a.get("address")]
        self.att_entry = Gtk.Entry(placeholder_text="Name or e-mail, then Enter")
        self.att_entry.set_hexpand(True)
        self.att_entry.connect("activate", self._add_typed)
        comp = Gtk.EntryCompletion()
        store = Gtk.ListStore(str, str)
        for c in ctl.store.contacts():
            for e in c["emails"]:
                store.append([f"{c['name']} <{e}>" if c["name"] else e, e])
        comp.set_model(store)
        comp.set_text_column(0)
        comp.set_match_func(lambda c, key, it, _: key.lower() in store[it][0].lower(), None)
        comp.connect("match-selected", self._picked_contact)
        self.att_entry.set_completion(comp)
        add = Gtk.Button(label="Add")
        add.connect("clicked", self._add_typed)
        ab = Gtk.Box(spacing=6)
        ab.pack_start(self.att_entry, True, True, 0)
        ab.pack_start(add, False, False, 0)
        g.attach(_row_label("Participants"), 0, row, 1, 1)
        g.attach(ab, 1, row, 1, 1)
        row += 1
        self.att_list = Gtk.ListBox()
        self.att_list.set_selection_mode(Gtk.SelectionMode.NONE)
        g.attach(self.att_list, 1, row, 1, 1)
        row += 1
        self.notify = Gtk.CheckButton(label="Send invitations / updates by e-mail", active=is_new)
        g.attach(self.notify, 1, row, 1, 1)
        row += 1

        self.desc = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.desc.get_buffer().set_text(event.description or "")
        self.desc.set_left_margin(6)
        self.desc.set_top_margin(6)
        dsw = Gtk.ScrolledWindow()
        dsw.set_min_content_height(110)
        dsw.set_shadow_type(Gtk.ShadowType.IN)
        dsw.add(self.desc)
        g.attach(_row_label("Notes"), 0, row, 1, 1)
        g.attach(dsw, 1, row, 1, 1)
        row += 1

        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.add(g)
        self.get_content_area().pack_start(sw, True, True, 0)
        self.show_all()
        self._refresh_attendees()
        self._update_swatch()
        self._update_sensitivity()
        self.title.grab_focus()

    # -- helpers ----------------------------------------------------------------
    @staticmethod
    def _naive(d):
        from ..model import to_local_naive
        return to_local_naive(d)

    def _fill_repeat(self, d):
        self.repeat.remove_all()
        for k, t in (("none", "Does not repeat"), ("daily", "Every day"),
                     ("weekly", f"Every week on {d.strftime('%A')}"),
                     ("weekdays", "Every weekday (Mon–Fri)"),
                     ("monthly", f"Every month on day {d.day}"),
                     ("yearly", f"Every year on {d.strftime('%-d %B')}"), ("custom", "Custom rule…")):
            self.repeat.append(k, t)

    def _start_value(self):
        t = self.stime.get_time() or time(9)
        return datetime.combine(self.sdate.get_date(), t if not self.all_day.get_active() else time(0))

    def _end_value(self):
        t = self.etime.get_time() or time(10)
        return datetime.combine(self.edate.get_date(), t if not self.all_day.get_active() else time(0))

    def _start_changed(self, *a):
        new = self._start_value()
        delta = new - self._last_start
        if delta:
            e = self._end_value() + delta
            self.edate.set_date(e.date())
            if not self.all_day.get_active():
                self.etime.set_time(e.time())
        self._last_start = new
        kind = self.repeat.get_active_id()
        self._fill_repeat(new.date())
        self.repeat.set_active_id(kind)

    def _update_swatch(self):
        for c in self.cal_swatch_box.get_children():
            self.cal_swatch_box.remove(c)
        cid = self.cal_combo.get_active_id()
        cal = self.ctl.store.calendar(int(cid)) if cid else None
        sw = color_swatch((cal or {}).get("color"), 14)
        self.cal_swatch_box.pack_start(sw, False, False, 0)
        sw.show()

    def _update_sensitivity(self):
        ad = self.all_day.get_active()
        self.stime.set_visible(not ad)
        self.etime.set_visible(not ad)
        kind = self.repeat.get_active_id()
        rep = kind not in (None, "none")
        self.ends.set_visible(rep)
        self.until.set_visible(rep and self.ends.get_active_id() == "until")
        self.count.set_visible(rep and self.ends.get_active_id() == "count")
        self.custom_rule.set_visible(kind == "custom")
        self.kmeet_box.set_visible(self.kmeet.get_active())

    def _copy(self, *a):
        cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        cb.set_text(self.ev.meet_url, -1)
        cb.store()

    def _join(self, *a):
        Gio.AppInfo.launch_default_for_uri(self.ev.meet_url, None)

    # -- attendees ------------------------------------------------------------------
    def _picked_contact(self, comp, model, it):
        self._add_email(model[it][1])
        GLib.idle_add(self.att_entry.set_text, "")
        return True

    def _add_typed(self, *a):
        txt = self.att_entry.get_text().strip()
        if "<" in txt and ">" in txt:
            txt = txt[txt.index("<") + 1:txt.index(">")]
        for part in txt.replace(";", ",").split(","):
            part = part.strip()
            if "@" in part:
                self._add_email(part)
        self.att_entry.set_text("")

    def _add_email(self, email):
        if email.lower() not in (e.lower() for e in self.emails):
            self.emails.append(email)
            self._refresh_attendees()

    def _remove_email(self, email):
        self.emails = [e for e in self.emails if e != email]
        self._refresh_attendees()

    def _refresh_attendees(self):
        for c in self.att_list.get_children():
            self.att_list.remove(c)
        by_addr = {str(a.get("address", "")).lower(): a for a in self.orig.attendees}
        names = {}
        for c in self.ctl.store.contacts():
            for e in c["emails"]:
                names[e.lower()] = c["name"]
        from .popover import STATE_LABEL
        for e in self.emails:
            a = by_addr.get(e.lower(), {})
            sym, word = STATE_LABEL.get(str(a.get("state", "")).upper(), ("•", "new"))
            name = a.get("name") or names.get(e.lower()) or e
            text = f"{sym}  {name}" + (f"  ‹{e}›" if name != e else "") + \
                   (" – organizer" if a.get("organizer") else f" – {word}")
            box = Gtk.Box(spacing=6)
            box.pack_start(Gtk.Label(label=text, xalign=0), True, True, 0)
            rm = Gtk.Button.new_from_icon_name("window-close-symbolic", Gtk.IconSize.MENU)
            rm.set_relief(Gtk.ReliefStyle.NONE)
            rm.connect("clicked", lambda b, em=e: self._remove_email(em))
            box.pack_start(rm, False, False, 0)
            self.att_list.add(box)
        self.att_list.show_all()
        self.att_list.set_visible(bool(self.emails))

    # -- result ------------------------------------------------------------------------
    def validate(self):
        s, e = self._start_value(), self._end_value()
        if self.all_day.get_active():
            ok = e >= s
        else:
            ok = e > s
        if self.stime.get_time() is None or self.etime.get_time() is None:
            self.time_error.set_text("Please enter times as HH:MM.")
            return False
        if not ok:
            self.time_error.set_text("The event must end after it starts.")
            return False
        if self.repeat.get_active_id() == "custom" and "FREQ=" not in self.custom_rule.get_text().upper():
            self.time_error.set_text("A custom repeat rule needs FREQ=… (RFC 5545).")
            return False
        self.time_error.set_text("")
        return True

    def result(self):
        """-> (event, notify, kmeet_request or None, only_local_change)"""
        ev = self.ev
        if self.att_entry.get_text().strip():
            self._add_typed()
        ev.title = self.title.get_text().strip() or "New event"
        ev.calendar_id = int(self.cal_combo.get_active_id())
        ad = self.all_day.get_active()
        s, e = self._start_value(), self._end_value()
        if ad:
            new_start, new_end = s, e + timedelta(days=1)
        else:
            new_start, new_end = local_aware(s), local_aware(e)
        if self.occ is not None and self.orig.is_recurring:
            # shift the series by the change made to this occurrence
            occ_start = self.occ.start if self.orig.all_day else local_aware(self.occ.start)
            if ad == self.orig.all_day:
                delta = new_start - occ_start
                ev.start = self.orig.start + delta
            else:
                ev.start = new_start
            ev.end = ev.start + (new_end - new_start)
        else:
            ev.start, ev.end = new_start, new_end
        if not ad and (self.orig.all_day or not ev.tz):
            ev.tz = LOCAL_TZ_NAME
        ev.all_day = ad
        kind = self.repeat.get_active_id()
        if kind == "custom":
            base = self.custom_rule.get_text().strip().upper()
            if base.startswith("RRULE:"):
                base = base[6:]
            base = split_rule(base)[0]
        else:
            base = preset_rule(kind, self._start_value())
        ends = self.ends.get_active_id()
        ev.rrule = join_rule(base, self.count.get_value_as_int() if ends == "count" else None,
                             self.until.get_date() if ends == "until" else None)
        if self.orig.rrule and split_rule(self.orig.rrule)[0] == base and ends == "never" and not self.orig.rrule.count("COUNT") \
                and not self.orig.rrule.count("UNTIL"):
            ev.rrule = self.orig.rrule
        ev.location = self.location.get_text().strip()
        buf = self.desc.get_buffer()
        ev.description = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
        profile = self.ctl.store.meta("profile", {}) or {}
        ev.attendees = build_attendees(self.emails, self.orig.attendees, self.ctl.store.contacts(), profile)
        kmeet_req = None
        if self.kmeet.get_active():
            if self.is_new:
                ev.meet_url = ""
                kmeet_req = {"options": {k: cb.get_active() for k, cb in self.kopts.items()}}
            elif not ev.meet_url:
                ev.meet_url = random_kmeet_url()
        else:
            ev.meet_url = ""
        rid = self.reminder.get_active_id()
        ev.reminder = None if rid == "d" else int(rid)
        only_local = (not self.is_new and self._same_except_reminder(self.orig, ev))
        return ev, self.notify.get_active(), kmeet_req, only_local

    @staticmethod
    def _same_except_reminder(a, b):
        da, db = a.to_dict(), b.to_dict()
        da.pop("reminder", None)
        db.pop("reminder", None)
        return da == db
