"""The small details card shown when an event is clicked."""

import html
from datetime import timedelta

from ..qt import QtCore, QtGui, QtWidgets, Qt
from .common import ColorSwatch, fmt_time, fmt_date, dim, error_style, copy_text, open_url, themed_icon

STATE_LABEL = {
    "ACCEPTED": ("✔", "accepted"),
    "DECLINED": ("✘", "declined"),
    "TENTATIVE": ("?", "maybe"),
    "NEEDS-ACTION": ("…", "no answer yet"),
    "DELEGATED": ("→", "delegated"),
}


def when_text(occ):
    s, e = occ.start, occ.end
    if occ.all_day:
        last = e - timedelta(days=1)
        if last.date() <= s.date():
            return fmt_date(s, "%A %-d %B %Y") + " · all day"
        return f"{fmt_date(s, '%a %-d %b')} – {fmt_date(last, '%a %-d %b %Y')} · all day"
    if s.date() == e.date():
        return f"{fmt_date(s, '%A %-d %B %Y')}\n{fmt_time(s)} – {fmt_time(e)}"
    return f"{fmt_date(s, '%a %-d %b %H:%M')} – {fmt_date(e, '%a %-d %b %H:%M')}"


def describe_rule(rule):
    if not rule:
        return ""
    parts = dict(p.split("=", 1) for p in rule.split(";") if "=" in p)
    freq = parts.get("FREQ", "").lower()
    n = int(parts.get("INTERVAL", "1") or 1)
    unit = {"daily": "day", "weekly": "week", "monthly": "month", "yearly": "year"}.get(freq, freq)
    txt = f"Repeats every {unit}" if n == 1 else f"Repeats every {n} {unit}s"
    if parts.get("BYDAY"):
        names = {"MO": "Mon", "TU": "Tue", "WE": "Wed", "TH": "Thu", "FR": "Fri", "SA": "Sat", "SU": "Sun"}
        txt += " on " + ", ".join(names.get(d[-2:], d) for d in parts["BYDAY"].split(","))
    if parts.get("COUNT"):
        txt += f", {parts['COUNT']} times"
    if parts.get("UNTIL"):
        u = parts["UNTIL"]
        txt += f", until {u[6:8]}.{u[4:6]}.{u[0:4]}"
    return txt


class EventPopover(QtWidgets.QFrame):
    """A popup next to the clicked event. Closes on a click outside (Qt.Popup)."""

    WIDTH = 340

    def __init__(self, ctl, occ, anchor_widget, rect):
        super().__init__(anchor_widget.window(), Qt.WindowType.Popup)
        self.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
        self.setAutoFillBackground(True)
        self.ctl, self.occ = ctl, occ
        self._anchor, self._rect = anchor_widget, rect
        ev = occ.event
        cal = ctl.store.calendar(ev.calendar_id) or {"name": "?", "color": None}

        box = QtWidgets.QVBoxLayout(self)
        box.setContentsMargins(14, 14, 14, 14)
        box.setSpacing(8)
        self.setFixedWidth(self.WIDTH)

        head = QtWidgets.QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(ColorSwatch(ctl.color_for(ev), 14), 0, Qt.AlignmentFlag.AlignTop)
        title = self._label(ev.title or "(no title)")
        f = title.font()
        f.setPointSizeF(f.pointSizeF() * 1.25)
        f.setBold(True)
        title.setFont(f)
        title.setObjectName("pop-title")
        head.addWidget(title, 1)
        box.addLayout(head)

        box.addWidget(self._label(when_text(occ)))
        if ev.is_recurring:
            box.addWidget(self._label("⟳ " + describe_rule(ev.rrule), dim_=True))
        box.addWidget(self._label(f"Calendar: {cal['name']}", dim_=True))
        if ev.location:
            box.addWidget(self._label("📍 " + ev.location))

        if ev.meet_url:
            mrow = QtWidgets.QHBoxLayout()
            join = QtWidgets.QPushButton("Join kMeet meeting")
            join.setDefault(True)
            join.clicked.connect(lambda: (open_url(ev.meet_url), self.close()))
            mrow.addWidget(join)
            copy = QtWidgets.QToolButton()
            copy.setIcon(themed_icon(["edit-copy-symbolic", "edit-copy"]))
            if copy.icon().isNull():
                copy.setText("Copy")
            copy.setToolTip("Copy meeting link")
            copy.clicked.connect(lambda: copy_text(ev.meet_url))
            mrow.addWidget(copy)
            mrow.addStretch(1)
            box.addLayout(mrow)
            link = self._label("", dim_=True, wrap=False)
            fm = link.fontMetrics()
            link.setText(fm.elidedText(ev.meet_url, Qt.TextElideMode.ElideMiddle, self.WIDTH - 30))
            link.setToolTip(ev.meet_url)
            box.addWidget(link)
        elif ev.kmeet_pending:
            box.addWidget(self._label("🎥 kMeet link will be created at the next sync", dim_=True))

        guests = [a for a in ev.attendees if a.get("address")]
        weak = self.palette().color(QtGui.QPalette.ColorRole.PlaceholderText).name()
        if guests:
            box.addWidget(self._label(f"<b>{len(guests)} participant(s)</b>", rich=True))
            for a in guests:
                sym, word = STATE_LABEL.get(str(a.get("state", "")).upper(), ("•", ""))
                name = a.get("name") or a.get("address")
                extra = " (organizer)" if a.get("organizer") else ""
                txt = (f"{sym}&nbsp;&nbsp;{html.escape(name)}{extra}&nbsp;&nbsp;"
                       f"<span style='color: {weak}'>{word}</span>")
                box.addWidget(self._label(txt, rich=True))

        if ev.description:
            text = ev.description.strip()
            lines = text.splitlines()
            if len(lines) > 8:
                text = "\n".join(lines[:8]) + " …"
            desc = self._label(text)
            desc.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            box.addWidget(desc)

        if ev.error:
            box.addWidget(error_style(self._label(f"⚠ Infomaniak refused the last change: {ev.error}")))
        elif ev.dirty:
            box.addWidget(self._label("Saved on this PC – waiting to sync", dim_=True))

        btns = QtWidgets.QHBoxLayout()
        btns.setContentsMargins(0, 4, 0, 0)
        if ctl.can_edit(ev):
            if ev.error:
                discard = QtWidgets.QPushButton("Discard my change")
                discard.clicked.connect(lambda: (self.close(), ctl.discard_change(ev)))
                btns.addWidget(discard)
            btns.addStretch(1)
            delete = QtWidgets.QPushButton("Delete")
            delete.clicked.connect(lambda: (self.close(), ctl.delete_occurrence(occ)))
            btns.addWidget(delete)
            edit = QtWidgets.QPushButton("Edit")
            edit.clicked.connect(lambda: (self.close(), ctl.edit_event(occ)))
            btns.addWidget(edit)
        else:
            btns.addWidget(self._label("Read-only calendar", dim_=True))
        box.addLayout(btns)

    @staticmethod
    def _label(text, dim_=False, rich=False, wrap=True):
        lab = QtWidgets.QLabel()
        lab.setTextFormat(Qt.TextFormat.RichText if rich else Qt.TextFormat.PlainText)
        lab.setText(text)
        lab.setWordWrap(wrap)
        if dim_:
            dim(lab)
        return lab

    def popup(self):
        """Show to the right of the event rectangle, or to the left when there is no room."""
        self.adjustSize()
        x, y, w, h = self._rect
        top_left = self._anchor.mapToGlobal(QtCore.QPoint(int(x), int(y)))
        screen = (self._anchor.screen() or QtGui.QGuiApplication.primaryScreen()).availableGeometry()
        size = self.sizeHint()
        px = top_left.x() + int(w) + 8
        if px + size.width() > screen.right():
            px = top_left.x() - size.width() - 8
        px = max(screen.left(), px)
        py = min(max(screen.top(), top_left.y()), screen.bottom() - size.height())
        self.move(px, py)
        self.show()

    def popdown(self):
        self.close()
