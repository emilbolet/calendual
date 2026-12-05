"""Main window: toolbar, sidebar with calendars, and the day/week/month views."""

import sys
from datetime import date, datetime, timedelta

from .. import APP_NAME, secrets
from ..model import Event, occurrences, local_aware, split_rule, join_rule, guest_attendees
from ..qt import QtCore, QtGui, QtWidgets, Qt
from ..sync import PAST_DAYS, FUTURE_DAYS
from .common import ColorSwatch, dim, themed_icon
from .dialogs import AccountDialog, PreferencesDialog
from .editor import EventEditor, RESPONSE_DELETE
from .popover import EventPopover
from .views import TimeGridView, MonthView

CANCEL, OK, DELETE_ALL, DELETE_LATER, NO, YES = range(6)
_ROLE = {CANCEL: "RejectRole", NO: "RejectRole", DELETE_ALL: "DestructiveRole", DELETE_LATER: "DestructiveRole"}


def _qdate(d):
    return QtCore.QDate(d.year, d.month, d.day)


class InfoBar(QtWidgets.QFrame):
    """A coloured message strip above the calendar, with one optional action button."""
    COLORS = {"info": "53, 132, 228", "warning": "229, 165, 10", "error": "192, 28, 40"}

    def __init__(self, on_action):
        super().__init__()
        self.setObjectName("infobar")
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(12, 6, 6, 6)
        self.label = QtWidgets.QLabel()
        self.label.setWordWrap(True)
        lay.addWidget(self.label, 1)
        self.action = QtWidgets.QPushButton()
        self.action.clicked.connect(lambda: (self.hide(), on_action()))
        lay.addWidget(self.action)
        close = QtWidgets.QToolButton()
        close.setAutoRaise(True)
        close.setText("✕")
        close.setToolTip("Close")
        close.clicked.connect(self.hide)
        lay.addWidget(close)
        self.hide()

    def show_message(self, text, kind, action):
        self.label.setText(text)
        self.setStyleSheet(f"#infobar {{ background: rgba({self.COLORS[kind]}, 0.22); "
                           f"border-bottom: 1px solid rgba({self.COLORS[kind]}, 0.5); }}")
        self.action.setVisible(bool(action))
        if action:
            self.action.setText(action)
        self.show()


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.settings, self.store, self.engine = app.settings, app.store, app.engine
        self.setWindowTitle(APP_NAME)
        w, h = self.settings.get("window_size") or (1200, 800)
        self.resize(w, h)
        self._occ_cache = {}
        self._popover = None
        self._status = {}
        self._info_kind = None

        # -- toolbar -------------------------------------------------------------------
        tb = QtWidgets.QToolBar("Main")
        tb.setMovable(False)
        tb.setFloatable(False)
        tb.toggleViewAction().setEnabled(False)
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        tb.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        if sys.platform.startswith("linux"):
            tb.setIconSize(QtCore.QSize(16, 16))  # GTK size for symbolic icons; Qt would scale them to 24
        self.addToolBar(tb)
        self.setUnifiedTitleAndToolBarOnMac(True)

        def tbutton(text, tip, cb, icons=(), fallback=None, checkable=False):
            b = QtWidgets.QToolButton()
            icon = themed_icon(list(icons), fallback) if icons or fallback else QtGui.QIcon()
            if not icon.isNull():
                b.setIcon(icon)
            if text:
                b.setText(text)
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon if text and not icon.isNull()
                                 else (Qt.ToolButtonStyle.ToolButtonTextOnly if text else Qt.ToolButtonStyle.ToolButtonIconOnly))
            b.setToolTip(tip)
            b.setCheckable(checkable)
            if cb:
                b.clicked.connect(cb)
            return b

        SP = QtWidgets.QStyle.StandardPixmap
        tb.addWidget(tbutton("", "Previous (←)", lambda: self.step(-1), ["go-previous-symbolic", "go-previous"],
                             SP.SP_ArrowBack))
        tb.addWidget(tbutton("Today", "Go to today (T)", lambda: self.goto_date(date.today())))
        tb.addWidget(tbutton("", "Next (→)", lambda: self.step(1), ["go-next-symbolic", "go-next"],
                             SP.SP_ArrowForward))
        tb.addSeparator()
        self.view_buttons = {}
        self.view_group = QtWidgets.QButtonGroup(self)
        self.view_group.setExclusive(True)
        for key, label, keyhint in (("day", "Day", "D"), ("workweek", "Work week", "X"), ("week", "Week", "W"),
                                    ("month", "Month", "M")):
            b = tbutton(label, f"{label} view ({keyhint})", None, checkable=True)
            b.toggled.connect(lambda on, k=key: on and self._view_toggled(k))
            self.view_group.addButton(b)
            self.view_buttons[key] = b
            tb.addWidget(b)

        title_box = QtWidgets.QWidget()
        tl = QtWidgets.QVBoxLayout(title_box)
        tl.setContentsMargins(12, 0, 12, 0)
        tl.setSpacing(0)
        self.title_label = QtWidgets.QLabel()
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        f = self.title_label.font()
        f.setBold(True)
        self.title_label.setFont(f)
        self.subtitle_label = dim(QtWidgets.QLabel())
        self.subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sf = self.subtitle_label.font()
        sf.setPointSizeF(sf.pointSizeF() * 0.85)
        self.subtitle_label.setFont(sf)
        tl.addWidget(self.title_label)
        tl.addWidget(self.subtitle_label)
        title_box.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Preferred)
        tb.addWidget(title_box)

        new = tbutton("Event", "New event (Ctrl+N)", self.new_event, ["list-add-symbolic", "list-add"])
        tb.addWidget(new)
        tb.addWidget(tbutton("Meeting", "New kMeet video meeting (Ctrl+M)", self.new_meeting,
                             ["camera-web-symbolic", "camera-web"]))
        self.sync_btn = tbutton("", "Sync now (Ctrl+R)", lambda: self.engine.request(),
                                ["emblem-synchronizing-symbolic", "view-refresh"], SP.SP_BrowserReload)
        tb.addWidget(self.sync_btn)
        menu_btn = tbutton("", "Menu", None, ["open-menu-symbolic", "open-menu"])
        if menu_btn.icon().isNull():
            menu_btn.setText("☰")
            menu_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        menu = QtWidgets.QMenu(self)
        for name in ("sync", "preferences", "account", "web"):
            menu.addAction(app.actions[name])
        menu.addSeparator()
        for name in ("shortcuts", "about", "quit"):
            menu.addAction(app.actions[name])
        menu_btn.setMenu(menu)
        menu_btn.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
        tb.addWidget(menu_btn)
        for a in app.actions.values():        # shortcuts work while the window is active
            self.addAction(a)

        # -- body ------------------------------------------------------------------
        central = QtWidgets.QWidget()
        root = QtWidgets.QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.setCentralWidget(central)
        self.infobar = InfoBar(self._info_response)
        root.addWidget(self.infobar)

        split = QtWidgets.QSplitter()
        split.setChildrenCollapsible(False)
        root.addWidget(split, 1)
        side = QtWidgets.QWidget()
        sl = QtWidgets.QVBoxLayout(side)
        sl.setContentsMargins(8, 8, 8, 8)
        sl.setSpacing(6)
        self.mini = QtWidgets.QCalendarWidget()
        self.mini.setVerticalHeaderFormat(QtWidgets.QCalendarWidget.VerticalHeaderFormat.ISOWeekNumbers)
        for child, names in (("qt_calendar_prevmonth", ["go-previous-symbolic"]),
                             ("qt_calendar_nextmonth", ["go-next-symbolic"])):
            btn = self.mini.findChild(QtWidgets.QToolButton, child)
            icon = themed_icon(names)
            if btn is not None and not icon.isNull():
                btn.setIcon(icon)
        self.mini.setGridVisible(False)
        self.mini.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.mini.selectionChanged.connect(self._mini_picked)
        self.mini.currentPageChanged.connect(lambda *a: self._mark_mini())
        self._apply_week_start()
        sl.addWidget(self.mini)
        head = dim(QtWidgets.QLabel("Calendars"))
        hf = head.font()
        hf.setBold(True)
        head.setFont(hf)
        head.setContentsMargins(0, 8, 0, 0)
        sl.addWidget(head)
        self.cal_list = QtWidgets.QVBoxLayout()
        self.cal_list.setSpacing(2)
        sl.addLayout(self.cal_list)
        sl.addStretch(1)
        sl.addWidget(self._legend())
        side.setMinimumWidth(self.settings.get("sidebar_width"))
        side.setMaximumWidth(self.settings.get("sidebar_width") + 120)
        split.addWidget(side)

        self.stack = QtWidgets.QStackedWidget()
        self.views = {"day": TimeGridView(self, 1), "workweek": TimeGridView(self, 5, workweek=True),
                      "week": TimeGridView(self, 7), "month": MonthView(self)}
        for v in self.views.values():
            self.stack.addWidget(v)
        split.addWidget(self.stack)
        split.setStretchFactor(1, 1)

        self.status_label = dim(QtWidgets.QLabel())
        self.statusBar().addWidget(self.status_label, 1)
        self.statusBar().setSizeGripEnabled(False)

        for keys, cb in ((("Left", "PgUp"), lambda: self.step(-1)), (("Right", "PgDown"), lambda: self.step(1)),
                         (("T",), lambda: self.goto_date(date.today())),
                         (("D",), lambda: self.view_buttons["day"].setChecked(True)),
                         (("W",), lambda: self.view_buttons["week"].setChecked(True)),
                         (("X",), lambda: self.view_buttons["workweek"].setChecked(True)),
                         (("M",), lambda: self.view_buttons["month"].setChecked(True))):
            for k in keys:
                sc = QtGui.QShortcut(QtGui.QKeySequence(k), self)
                sc.setContext(Qt.ShortcutContext.WindowShortcut)
                sc.activated.connect(cb)

        self._size_timer = QtCore.QTimer(self)
        self._size_timer.setSingleShot(True)
        self._size_timer.timeout.connect(self._save_size)
        self.current = None
        start_view = self.settings.get("view") or "week"
        self.view_buttons.get(start_view, self.view_buttons["week"]).setChecked(True)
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
        lab = dim(QtWidgets.QLabel("Drag events to move them · drag the bottom edge to resize · "
                                   "double-click an empty slot to add an event"))
        lab.setWordWrap(True)
        f = lab.font()
        f.setPointSizeF(f.pointSizeF() * 0.85)
        lab.setFont(f)
        return lab

    def _apply_week_start(self):
        self.mini.setFirstDayOfWeek(Qt.DayOfWeek.Sunday if self.week_start == 6 else Qt.DayOfWeek.Monday)

    def week_start_changed(self):
        self._apply_week_start()
        self.refresh_view()

    def rebuild_calendars(self):
        while self.cal_list.count():
            item = self.cal_list.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        cals = self.store.calendars()
        for c in cals:
            row = QtWidgets.QWidget()
            rl = QtWidgets.QHBoxLayout(row)
            rl.setContentsMargins(0, 0, 0, 0)
            rl.setSpacing(8)
            cb = QtWidgets.QCheckBox()
            cb.setChecked(bool(c["visible"]))
            cb.toggled.connect(lambda on, cid=c["id"]: (self.store.set_visible(cid, on), self.data_changed()))
            rl.addWidget(cb)
            rl.addWidget(ColorSwatch(c["color"], 12))
            name = c["name"] + ("" if c["writable"] else "  (read-only)")
            lab = QtWidgets.QLabel(name)
            lab.setToolTip(name)
            lab.setMinimumWidth(10)
            lab.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
            lab.mousePressEvent = lambda ev, b=cb: b.toggle()
            rl.addWidget(lab, 1)
            self.cal_list.addWidget(row)
        if not cals:
            self.cal_list.addWidget(dim(QtWidgets.QLabel("No calendars yet")))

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
            self._popover.close()
            self._popover.deleteLater()
        self._popover = EventPopover(self, occ, widget, rect)
        self._popover.popup()

    def goto_day(self, d):
        for v in self.views.values():
            v.anchor = d
        self.view_buttons["day"].setChecked(True)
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
        for v in self.views.values():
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
        if self.view.anchor != date.today():
            base = datetime.combine(self.view.anchor, datetime.min.time()) + timedelta(hours=9)
        else:
            base = (datetime.now() + timedelta(minutes=30)).replace(second=0, microsecond=0)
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
        self.editor = dlg                 # for the UI driver
        resp = dlg.exec()
        self.editor = None
        if resp == QtWidgets.QDialog.DialogCode.Accepted.value or resp == QtWidgets.QDialog.DialogCode.Accepted:
            new, notify, kmeet, only_local = dlg.result_event()
            if only_local:
                self.store.set_local_reminder(new.local_id, new.reminder)
            else:
                self.store.save_local(new, notify=notify, kmeet=kmeet)
                self.settings.set("default_calendar", new.calendar_id)
                self.engine.request(1.0)
            self.data_changed()
        elif resp == RESPONSE_DELETE:
            self.delete_occurrence(occ) if occ else self._delete_event(ev)
        dlg.deleteLater()

    def _ask(self, title, text, buttons, check_label=None):
        """buttons: [(label, code)]. Returns (code, checkbox state)."""
        MB = QtWidgets.QMessageBox
        box = MB(MB.Icon.Question, title, title, parent=self)
        box.setWindowTitle(APP_NAME)
        if text:
            box.setInformativeText(text)
        by_button = {}
        for label, code in buttons:
            role = getattr(MB.ButtonRole, _ROLE.get(code, "AcceptRole"))
            b = box.addButton(label, role)
            by_button[id(b)] = code
            if code == CANCEL or code == NO:
                box.setEscapeButton(b)
        check = None
        if check_label:
            check = QtWidgets.QCheckBox(check_label)
            check.setChecked(True)
            box.setCheckBox(check)
        box.exec()
        clicked = box.clickedButton()
        code = by_button.get(id(clicked), CANCEL) if clicked else CANCEL
        return code, (check.isChecked() if check else False)

    def _message(self, title, text):
        QtWidgets.QMessageBox.information(self, title, f"{title}\n\n{text}" if text else title)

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
        buttons = [("Cancel", CANCEL), ("Delete all occurrences", DELETE_ALL)]
        if not is_first:
            buttons.insert(1, ("This and all later ones", DELETE_LATER))
        resp, notify = self._ask(f"Delete “{ev.title}”?",
                                 "This is a repeating event.", buttons, self._guests_label(ev))
        if resp == DELETE_ALL:
            self.store.delete_local(ev.local_id, notify=notify)
        elif resp == DELETE_LATER:
            base, count, until = split_rule(ev.rrule)
            ev.rrule = join_rule(base, None, occ.start.date() - timedelta(days=1))
            self.store.save_local(ev, notify=notify)
        else:
            return
        self.engine.request(1.0)
        self.data_changed()

    def _delete_event(self, ev):
        resp, notify = self._ask(f"Delete “{ev.title}”?", "", [("Cancel", CANCEL), ("Delete", DELETE_ALL)],
                                 self._guests_label(ev))
        if resp == DELETE_ALL:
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
                                [("Cancel", CANCEL), ("Move all", OK)])
            if resp != OK:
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
        if self._guests_label(ev):
            resp, _ = self._ask("Send an update to the participants?", "", [("Don't send", NO), ("Send", YES)])
            notify = resp == YES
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
        if self.current is None:
            return
        v = self.view
        v.refresh()
        self.title_label.setText(v.title())
        self.setWindowTitle(f"{v.title()} – {APP_NAME}")
        self.subtitle_label.setText(self._status_text())
        a, b = v.range()
        today = datetime.now()
        if a < today - timedelta(days=PAST_DAYS) or b > today + timedelta(days=FUTURE_DAYS):
            self.engine.request_range(a.date(), b.date())
        anchor = v.anchor
        self.mini.blockSignals(True)
        self.mini.setSelectedDate(_qdate(anchor))
        self.mini.setCurrentPage(anchor.year, anchor.month)
        self.mini.blockSignals(False)
        self._mark_mini()

    def _mark_mini(self):
        """Days with events in bold, like Gtk.Calendar marks."""
        self.mini.setDateTextFormat(QtCore.QDate(), QtGui.QTextCharFormat())   # clear all
        y, m = self.mini.yearShown(), self.mini.monthShown()
        first = datetime(y, m, 1)
        nxt = datetime(y + m // 12, m % 12 + 1, 1)
        bold = QtGui.QTextCharFormat()
        bold.setFontWeight(QtGui.QFont.Weight.Bold)
        for o in self.occurrences(first, nxt):
            d = o.start
            while d < o.end and d < nxt:
                if d >= first:
                    self.mini.setDateTextFormat(_qdate(d.date()), bold)
                d = datetime.combine(d.date() + timedelta(days=1), datetime.min.time())

    def _mini_picked(self):
        q = self.mini.selectedDate()
        self.goto_date(date(q.year(), q.month(), q.day()))

    def _view_toggled(self, key):
        anchor = self.view.anchor if self.current else date.today()
        self.current = key
        self.views[key].anchor = anchor
        self.settings.set("view", key)
        self.stack.setCurrentWidget(self.views[key])
        self.refresh_view()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._size_timer.start(500)

    def _save_size(self):
        if not (self.isMaximized() or self.isFullScreen()):
            size = [self.width(), self.height()]
            if size != self.settings.get("window_size"):
                self.settings.set("window_size", size)

    def closeEvent(self, ev):
        self._save_size()
        if self.settings.get("run_in_background"):
            self.hide()
            ev.ignore()
            return
        ev.accept()
        self.app.quit()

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
        self.sync_btn.setEnabled(state != "syncing")
        self.subtitle_label.setText(self._status_text())
        msg = st.get("message") or ""
        if state == "offline":
            self.status_label.setText(msg)
        elif state == "ok":
            self.status_label.setText(msg or "All changes are saved on Infomaniak.")
        else:
            self.status_label.setText(msg if state != "syncing" else "")
        warn = self.store.meta("kmeet_warning")
        if state in ("auth", "no-account"):
            self._show_info(msg, "warning", "Connect")
        elif state == "error":
            self._show_info(msg, "error", "Retry")
        elif warn and state == "ok":
            self._show_info(warn, "info", None)
            self.store.set_meta("kmeet_warning", None)
        elif state == "ok":
            self.infobar.hide()
        tip = {"offline": "Offline – will retry automatically", "auth": "Token refused"}.get(state, "Sync now (Ctrl+R)")
        self.sync_btn.setToolTip(tip)

    def _show_info(self, text, kind, action):
        self._info_kind = action
        self.infobar.show_message(text, kind, action)

    def _info_response(self):
        if self._info_kind == "Connect":
            self.show_account()
        else:
            self.engine.request()

    def show_account(self):
        AccountDialog(self, lambda: (self.engine.request(), self.infobar.hide()))

    def show_preferences(self):
        d = PreferencesDialog(self)
        d.exec()
        d.deleteLater()

    def set_background(self, enabled):
        self.settings.set("run_in_background", bool(enabled))
        self.app.update_background()
