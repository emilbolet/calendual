"""Create / edit event dialog."""

from datetime import date, datetime, time, timedelta

from ..config import LOCAL_TZ_NAME
from ..model import (build_attendees, classify_rule, join_rule, local_aware, preset_rule,
                     random_kmeet_url, split_rule)
from ..qt import QtCore, QtWidgets, Qt
from .common import ColorSwatch, fmt_date, dim, error_style, copy_text, open_url, themed_icon

REMINDERS = [(None, "Default"), (-1, "No reminder"), (0, "At start time"), (5, "5 minutes before"),
             (10, "10 minutes before"), (15, "15 minutes before"), (30, "30 minutes before"),
             (60, "1 hour before"), (120, "2 hours before"), (1440, "1 day before"), (2880, "2 days before")]

RESPONSE_DELETE = 10


def _qdate(d):
    return QtCore.QDate(d.year, d.month, d.day)


def _pydate(q):
    return date(q.year(), q.month(), q.day())


class Combo(QtWidgets.QComboBox):
    """QComboBox with string ids, like Gtk.ComboBoxText."""

    def append(self, key, text):
        self.addItem(text, key)

    def active_id(self):
        return self.currentData()

    def set_active_id(self, key):
        i = self.findData(key)
        if i >= 0:
            self.setCurrentIndex(i)
        return i >= 0


class DateButton(QtWidgets.QDateEdit):
    def __init__(self, d, on_change=None, week_start=0):
        super().__init__()
        self.setCalendarPopup(True)
        self.setDisplayFormat("ddd d MMM yyyy")
        self.calendarWidget().setFirstDayOfWeek(Qt.DayOfWeek.Sunday if week_start == 6 else Qt.DayOfWeek.Monday)
        self.setDate(_qdate(d))
        self.on_change = on_change
        self.dateChanged.connect(lambda *a: self.on_change and self.on_change(self))

    def get_date(self):
        return _pydate(self.date())

    def set_date(self, d, notify=False):
        self.blockSignals(not notify)
        self.setDate(_qdate(d))
        self.blockSignals(False)


class TimeCombo(QtWidgets.QComboBox):
    def __init__(self, t, on_change=None):
        super().__init__()
        self.setEditable(True)
        self.setInsertPolicy(QtWidgets.QComboBox.InsertPolicy.NoInsert)
        for h in range(24):
            for m in (0, 15, 30, 45):
                self.addItem(f"{h:02d}:{m:02d}")
        self.setMaxVisibleItems(12)
        self.lineEdit().setMaxLength(5)
        self.setMinimumContentsLength(5)
        self.on_change = None
        self.set_time(t)
        self.on_change = on_change
        self.currentTextChanged.connect(lambda *a: self.on_change and self.get_time() and self.on_change(self))

    def get_time(self):
        txt = self.currentText().strip().replace(".", ":").replace(" ", "")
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
        self.setEditText(f"{t.hour:02d}:{t.minute:02d}")


class EntryKeepsEnter(QtWidgets.QLineEdit):
    """A line edit whose Enter runs on_enter instead of pressing the dialog's default button."""

    def __init__(self, on_enter):
        super().__init__()
        self._on_enter = on_enter

    def keyPressEvent(self, ev):
        popup = self.completer() and self.completer().popup()
        if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (popup and popup.isVisible()) \
                and self.text().strip():
            self._on_enter()
            ev.accept()
            return
        super().keyPressEvent(ev)


def _row_label(text):
    lab = QtWidgets.QLabel(text)
    lab.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    return dim(lab)


def _hbox(*widgets, stretch_last=True, spacing=6):
    w = QtWidgets.QWidget()
    lay = QtWidgets.QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(spacing)
    for x in widgets:
        lay.addWidget(x)
    if stretch_last:
        lay.addStretch(1)
    return w


def _separator():
    line = QtWidgets.QFrame()
    line.setFrameShape(QtWidgets.QFrame.Shape.HLine)
    line.setFrameShadow(QtWidgets.QFrame.Shadow.Sunken)
    return line


class EventEditor(QtWidgets.QDialog):
    def __init__(self, ctl, parent, event, occ=None, is_new=False, with_kmeet=False):
        super().__init__(parent)
        self.setWindowTitle("New event" if is_new else "Edit event")
        self.setModal(True)
        self.ctl, self.orig, self.occ, self.is_new = ctl, event, occ, is_new
        self.ev = event.copy()
        self.resize(600, 760)
        week_start = ctl.week_start

        start = occ.start if occ else self._naive(event.start)
        end = occ.end if occ else self._naive(event.end)
        if event.all_day:
            end = end - timedelta(days=1)

        form = QtWidgets.QGridLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(10)
        form.setColumnStretch(1, 1)
        row = 0

        def add(label, widget):
            nonlocal row
            if label is not None:
                form.addWidget(_row_label(label), row, 0)
            form.addWidget(widget, row, 1)
            row += 1

        self.title = QtWidgets.QLineEdit(event.title)
        self.title.setPlaceholderText("Event title")
        f = self.title.font()
        f.setPointSizeF(f.pointSizeF() * 1.15)
        self.title.setFont(f)
        form.addWidget(self.title, row, 0, 1, 2)
        row += 1

        # calendar
        self.cal_combo = Combo()
        cals = [c for c in ctl.store.calendars() if c["writable"] or c["id"] == event.calendar_id]
        for c in cals:
            self.cal_combo.append(str(c["id"]), c["name"])
        if not self.cal_combo.set_active_id(str(event.calendar_id)) and cals:
            self.cal_combo.setCurrentIndex(0)
        self.cal_swatch = ColorSwatch(None, 14)
        self.cal_combo.currentIndexChanged.connect(lambda *a: self._update_swatch())
        add("Calendar", _hbox(self.cal_swatch, self.cal_combo, spacing=8))

        self.all_day = QtWidgets.QCheckBox("All day")
        self.all_day.setChecked(event.all_day)
        self.all_day.toggled.connect(lambda *a: self._update_sensitivity())
        add(None, self.all_day)

        self.sdate = DateButton(start.date(), self._start_changed, week_start)
        self.stime = TimeCombo(start.time() if not event.all_day else time(9), self._start_changed)
        self.edate = DateButton(end.date(), week_start=week_start)
        self.etime = TimeCombo(end.time() if not event.all_day else time(10))
        add("Starts", _hbox(self.sdate, self.stime))
        add("Ends", _hbox(self.edate, self.etime))
        self._last_start = self._start_value()
        self.time_error = error_style(QtWidgets.QLabel(""))
        self.time_error.hide()
        add(None, self.time_error)

        # repeat
        base, count, until = split_rule(event.rrule)
        kind = classify_rule(base, start)
        self.repeat = Combo()
        self._fill_repeat(start.date())
        self.repeat.set_active_id(kind)
        self.repeat.currentIndexChanged.connect(lambda *a: self._update_sensitivity())
        self.custom_rule = QtWidgets.QLineEdit(base if kind == "custom" else "")
        self.custom_rule.setPlaceholderText("e.g. FREQ=WEEKLY;INTERVAL=2;BYDAY=TU")
        self.ends = Combo()
        for k, t in (("never", "Forever"), ("until", "Until"), ("count", "Number of times")):
            self.ends.append(k, t)
        self.ends.set_active_id("count" if count else ("until" if until else "never"))
        self.ends.currentIndexChanged.connect(lambda *a: self._update_sensitivity())
        self.until = DateButton(until or (start.date() + timedelta(days=90)), week_start=week_start)
        self.count = QtWidgets.QSpinBox()
        self.count.setRange(1, 999)
        self.count.setValue(count or 10)
        add("Repeat", _hbox(self.repeat, self.ends, self.until, self.count))
        add(None, self.custom_rule)
        if occ is not None and event.is_recurring:
            note = dim(QtWidgets.QLabel("This is a repeating event: changes apply to all its occurrences."))
            note.setWordWrap(True)
            add(None, note)

        # reminder (local)
        self.reminder = Combo()
        default = ctl.settings.get("default_reminder")
        for val, text in REMINDERS:
            if val is None:
                text = "Default (" + (dict(REMINDERS).get(default, f"{default} min") if default is not None and default >= 0
                                      else "none") + ")"
            self.reminder.append("d" if val is None else str(val), text)
        rid = "d" if event.reminder is None else str(event.reminder)
        if not self.reminder.set_active_id(rid):
            self.reminder.append(rid, f"{event.reminder} minutes before")
            self.reminder.set_active_id(rid)
        add("Reminder", _hbox(self.reminder, dim(QtWidgets.QLabel("notification on this computer")), spacing=8))

        self.location = QtWidgets.QLineEdit(event.location)
        self.location.setPlaceholderText("Add a place")
        add("Location", self.location)

        # kMeet
        form.addWidget(_separator(), row, 0, 1, 2)
        row += 1
        self.kmeet = QtWidgets.QCheckBox("Add a kMeet video meeting")
        self.kmeet.setChecked(bool(event.meet_url or event.kmeet_pending or with_kmeet))
        self.kmeet.toggled.connect(lambda *a: self._update_sensitivity())
        add("Video", self.kmeet)
        self.kmeet_box = QtWidgets.QWidget()
        kl = QtWidgets.QVBoxLayout(self.kmeet_box)
        kl.setContentsMargins(0, 0, 0, 0)
        kl.setSpacing(4)
        self.kopts = {}
        if is_new:
            for key, text in (("lobby_enabled", "Waiting room – you let people in"),
                              ("password_enabled", "Require a password"),
                              ("start_audio_muted", "Microphones muted when people join"),
                              ("e2ee_enabled", "End-to-end encryption")):
                cb = QtWidgets.QCheckBox(text)
                self.kopts[key] = cb
                kl.addWidget(cb)
            kl.addWidget(dim(QtWidgets.QLabel("The meeting room is created on Infomaniak at the next sync.")))
        elif event.meet_url:
            link = QtWidgets.QLineEdit(event.meet_url)
            link.setReadOnly(True)
            buttons = [link]
            for icons, text, tip, cb in ((["edit-copy-symbolic", "edit-copy"], "Copy", "Copy link", self._copy),
                                         (["camera-web-symbolic", "camera-web"], "Join", "Join now", self._join)):
                b = QtWidgets.QToolButton()
                b.setIcon(themed_icon(icons))
                if b.icon().isNull():
                    b.setText(text)
                b.setToolTip(tip)
                b.clicked.connect(cb)
                buttons.append(b)
            row_w = _hbox(*buttons, stretch_last=False)
            row_w.layout().setStretch(0, 1)
            kl.addWidget(row_w)
        add(None, self.kmeet_box)

        # participants
        form.addWidget(_separator(), row, 0, 1, 2)
        row += 1
        self.emails = [a.get("address") for a in event.attendees if a.get("address")]
        self.att_entry = EntryKeepsEnter(self._add_typed)
        self.att_entry.setPlaceholderText("Name or e-mail, then Enter")
        self._contact_rows = {}
        for c in ctl.store.contacts():
            for e in c["emails"]:
                self._contact_rows[f"{c['name']} <{e}>" if c["name"] else e] = e
        comp = QtWidgets.QCompleter(sorted(self._contact_rows), self)
        comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        comp.setFilterMode(Qt.MatchFlag.MatchContains)
        comp.activated.connect(self._picked_contact)
        self.att_entry.setCompleter(comp)
        add_btn = QtWidgets.QPushButton("Add")
        add_btn.setAutoDefault(False)
        add_btn.clicked.connect(self._add_typed)
        ab = _hbox(self.att_entry, add_btn, stretch_last=False)
        ab.layout().setStretch(0, 1)
        add("Participants", ab)
        self.att_list = QtWidgets.QWidget()
        self.att_layout = QtWidgets.QVBoxLayout(self.att_list)
        self.att_layout.setContentsMargins(0, 0, 0, 0)
        self.att_layout.setSpacing(2)
        add(None, self.att_list)
        self.notify = QtWidgets.QCheckBox("Send invitations / updates by e-mail")
        self.notify.setChecked(is_new)
        add(None, self.notify)

        self.desc = QtWidgets.QPlainTextEdit(event.description or "")
        self.desc.setMinimumHeight(110)
        lab = _row_label("Notes")
        lab.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
        form.addWidget(lab, row, 0)
        form.addWidget(self.desc, row, 1)
        row += 1

        inner = QtWidgets.QWidget()
        inner.setLayout(form)
        form.setContentsMargins(18, 18, 18, 18)
        sw = QtWidgets.QScrollArea()
        sw.setWidget(inner)
        sw.setWidgetResizable(True)
        sw.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sw.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)

        bb = QtWidgets.QDialogButtonBox()
        BB = QtWidgets.QDialogButtonBox
        save = bb.addButton("Save", BB.ButtonRole.AcceptRole)
        save.setDefault(True)
        bb.addButton("Cancel", BB.ButtonRole.RejectRole)
        if not is_new:
            delete = bb.addButton("Delete", BB.ButtonRole.DestructiveRole)
            delete.clicked.connect(lambda: self.done(RESPONSE_DELETE))
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 12)
        outer.addWidget(sw, 1)
        bwrap = QtWidgets.QHBoxLayout()
        bwrap.setContentsMargins(18, 0, 18, 0)
        bwrap.addWidget(bb)
        outer.addLayout(bwrap)

        self._refresh_attendees()
        self._update_swatch()
        self._update_sensitivity()
        self.title.setFocus()

    # -- helpers ----------------------------------------------------------------
    @staticmethod
    def _naive(d):
        from ..model import to_local_naive
        return to_local_naive(d)

    def _fill_repeat(self, d):
        self.repeat.blockSignals(True)
        self.repeat.clear()
        for k, t in (("none", "Does not repeat"), ("daily", "Every day"),
                     ("weekly", f"Every week on {d.strftime('%A')}"),
                     ("weekdays", "Every weekday (Mon–Fri)"),
                     ("monthly", f"Every month on day {d.day}"),
                     ("yearly", f"Every year on {fmt_date(d, '%-d %B')}"), ("custom", "Custom rule…")):
            self.repeat.append(k, t)
        self.repeat.blockSignals(False)

    def _start_value(self):
        t = self.stime.get_time() or time(9)
        return datetime.combine(self.sdate.get_date(), t if not self.all_day.isChecked() else time(0))

    def _end_value(self):
        t = self.etime.get_time() or time(10)
        return datetime.combine(self.edate.get_date(), t if not self.all_day.isChecked() else time(0))

    def _start_changed(self, *a):
        new = self._start_value()
        delta = new - self._last_start
        if delta:
            e = self._end_value() + delta
            self.edate.set_date(e.date())
            if not self.all_day.isChecked():
                self.etime.set_time(e.time())
        self._last_start = new
        kind = self.repeat.active_id()
        self._fill_repeat(new.date())
        self.repeat.set_active_id(kind)

    def _update_swatch(self):
        cid = self.cal_combo.active_id()
        cal = self.ctl.store.calendar(int(cid)) if cid else None
        self.cal_swatch.set_color((cal or {}).get("color"))

    def _update_sensitivity(self):
        ad = self.all_day.isChecked()
        self.stime.setVisible(not ad)
        self.etime.setVisible(not ad)
        kind = self.repeat.active_id()
        rep = kind not in (None, "none")
        self.ends.setVisible(rep)
        self.until.setVisible(rep and self.ends.active_id() == "until")
        self.count.setVisible(rep and self.ends.active_id() == "count")
        self.custom_rule.setVisible(kind == "custom")
        self.kmeet_box.setVisible(self.kmeet.isChecked())

    def _copy(self, *a):
        copy_text(self.ev.meet_url)

    def _join(self, *a):
        open_url(self.ev.meet_url)

    # -- attendees ------------------------------------------------------------------
    def _picked_contact(self, text):
        email = self._contact_rows.get(text)
        if email:
            self._add_email(email)
        QtCore.QTimer.singleShot(0, self.att_entry.clear)

    def _add_typed(self, *a):
        txt = self.att_entry.text().strip()
        if txt in self._contact_rows:
            txt = self._contact_rows[txt]
        if "<" in txt and ">" in txt:
            txt = txt[txt.index("<") + 1:txt.index(">")]
        for part in txt.replace(";", ",").split(","):
            part = part.strip()
            if "@" in part:
                self._add_email(part)
        self.att_entry.clear()

    def _add_email(self, email):
        if email.lower() not in (e.lower() for e in self.emails):
            self.emails.append(email)
            self._refresh_attendees()

    def _remove_email(self, email):
        self.emails = [e for e in self.emails if e != email]
        self._refresh_attendees()

    def _refresh_attendees(self):
        while self.att_layout.count():
            item = self.att_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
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
            rm = QtWidgets.QToolButton()
            rm.setAutoRaise(True)
            rm.setIcon(themed_icon(["window-close-symbolic", "window-close"]))
            if rm.icon().isNull():
                rm.setText("✕")
            rm.setToolTip("Remove")
            rm.clicked.connect(lambda checked=False, em=e: self._remove_email(em))
            row = _hbox(QtWidgets.QLabel(text), rm, stretch_last=False)
            row.layout().setStretch(0, 1)
            self.att_layout.addWidget(row)
        self.att_list.setVisible(bool(self.emails))

    # -- result ------------------------------------------------------------------------
    def accept(self):
        if self.validate():
            super().accept()

    def validate(self):
        s, e = self._start_value(), self._end_value()
        if self.all_day.isChecked():
            ok = e >= s
        else:
            ok = e > s
        if self.stime.get_time() is None or self.etime.get_time() is None:
            self.time_error.setText("Please enter times as HH:MM.")
            self.time_error.show()
            return False
        if not ok:
            self.time_error.setText("The event must end after it starts.")
            self.time_error.show()
            return False
        if self.repeat.active_id() == "custom" and "FREQ=" not in self.custom_rule.text().upper():
            self.time_error.setText("A custom repeat rule needs FREQ=… (RFC 5545).")
            self.time_error.show()
            return False
        self.time_error.hide()
        return True

    def result_event(self):
        """-> (event, notify, kmeet_request or None, only_local_change)"""
        ev = self.ev
        if self.att_entry.text().strip():
            self._add_typed()
        ev.title = self.title.text().strip() or "New event"
        ev.calendar_id = int(self.cal_combo.active_id())
        ad = self.all_day.isChecked()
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
        kind = self.repeat.active_id()
        if kind == "custom":
            base = self.custom_rule.text().strip().upper()
            if base.startswith("RRULE:"):
                base = base[6:]
            base = split_rule(base)[0]
        else:
            base = preset_rule(kind, self._start_value())
        ends = self.ends.active_id()
        ev.rrule = join_rule(base, self.count.value() if ends == "count" else None,
                             self.until.get_date() if ends == "until" else None)
        if self.orig.rrule and split_rule(self.orig.rrule)[0] == base and ends == "never" and not self.orig.rrule.count("COUNT") \
                and not self.orig.rrule.count("UNTIL"):
            ev.rrule = self.orig.rrule
        ev.location = self.location.text().strip()
        ev.description = self.desc.toPlainText()
        profile = self.ctl.store.meta("profile", {}) or {}
        ev.attendees = build_attendees(self.emails, self.orig.attendees, self.ctl.store.contacts(), profile)
        kmeet_req = None
        if self.kmeet.isChecked():
            if self.is_new:
                ev.meet_url = ""
                kmeet_req = {"options": {k: cb.isChecked() for k, cb in self.kopts.items()}}
            elif not ev.meet_url:
                ev.meet_url = random_kmeet_url()
        else:
            ev.meet_url = ""
        rid = self.reminder.active_id()
        ev.reminder = None if rid == "d" else int(rid)
        only_local = (not self.is_new and self._same_except_reminder(self.orig, ev))
        return ev, self.notify.isChecked(), kmeet_req, only_local

    @staticmethod
    def _same_except_reminder(a, b):
        da, db = a.to_dict(), b.to_dict()
        da.pop("reminder", None)
        db.pop("reminder", None)
        return da == db
