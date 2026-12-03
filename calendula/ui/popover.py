"""The small details card shown when an event is clicked."""

from datetime import timedelta

from gi.repository import Gtk, Gdk, Gio, GLib, Pango

from .common import color_swatch, fmt_time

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
            return s.strftime("%A %-d %B %Y") + " · all day"
        return f"{s.strftime('%a %-d %b')} – {last.strftime('%a %-d %b %Y')} · all day"
    if s.date() == e.date():
        return f"{s.strftime('%A %-d %B %Y')}\n{fmt_time(s)} – {fmt_time(e)}"
    return f"{s.strftime('%a %-d %b %H:%M')} – {e.strftime('%a %-d %b %H:%M')}"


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


class EventPopover(Gtk.Popover):
    def __init__(self, ctl, occ, relative_to, rect):
        super().__init__()
        self.set_relative_to(relative_to)
        self.set_pointing_to(rect)
        self.set_position(Gtk.PositionType.RIGHT)
        self.ctl, self.occ = ctl, occ
        ev = occ.event
        cal = ctl.store.calendar(ev.calendar_id) or {"name": "?", "color": None}

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_border_width(14)
        box.set_size_request(320, -1)

        head = Gtk.Box(spacing=8)
        head.pack_start(color_swatch(ctl.color_for(ev), 14), False, False, 0)
        title = Gtk.Label(label=ev.title or "(no title)", xalign=0)
        title.get_style_context().add_class("cal-pop-title")
        title.set_line_wrap(True)
        title.set_max_width_chars(34)
        head.pack_start(title, True, True, 0)
        box.pack_start(head, False, False, 0)

        box.pack_start(self._label(when_text(occ)), False, False, 0)
        if ev.is_recurring:
            box.pack_start(self._label("⟳ " + describe_rule(ev.rrule), dim=True), False, False, 0)
        box.pack_start(self._label(f"Calendar: {cal['name']}", dim=True), False, False, 0)
        if ev.location:
            box.pack_start(self._label("📍 " + ev.location), False, False, 0)

        if ev.meet_url:
            mrow = Gtk.Box(spacing=6)
            join = Gtk.Button(label="Join kMeet meeting")
            join.get_style_context().add_class("suggested-action")
            join.connect("clicked", lambda *a: (Gio.AppInfo.launch_default_for_uri(ev.meet_url, None), self.popdown()))
            mrow.pack_start(join, False, False, 0)
            copy = Gtk.Button.new_from_icon_name("edit-copy-symbolic", Gtk.IconSize.BUTTON)
            copy.set_tooltip_text("Copy meeting link")
            copy.connect("clicked", self._copy_link)
            mrow.pack_start(copy, False, False, 0)
            box.pack_start(mrow, False, False, 0)
            link = self._label(ev.meet_url, dim=True)
            link.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            box.pack_start(link, False, False, 0)
        elif ev.kmeet_pending:
            box.pack_start(self._label("🎥 kMeet link will be created at the next sync", dim=True), False, False, 0)

        guests = [a for a in ev.attendees if a.get("address")]
        if guests:
            box.pack_start(self._label(f"<b>{len(guests)} participant(s)</b>", markup=True), False, False, 0)
            for a in guests:
                sym, word = STATE_LABEL.get(str(a.get("state", "")).upper(), ("•", ""))
                name = a.get("name") or a.get("address")
                extra = " (organizer)" if a.get("organizer") else ""
                txt = f"{sym}  {GLib.markup_escape_text(name)}{extra}  <span alpha='60%'>{word}</span>"
                box.pack_start(self._label(txt, markup=True), False, False, 0)

        if ev.description:
            desc = self._label(ev.description.strip())
            desc.set_lines(8)
            desc.set_ellipsize(Pango.EllipsizeMode.END)
            desc.set_selectable(True)
            box.pack_start(desc, False, False, 0)

        if ev.error:
            box.pack_start(self._label(f"⚠ Infomaniak refused the last change: {ev.error}", cls="cal-error"),
                           False, False, 0)
        elif ev.dirty:
            box.pack_start(self._label("Saved on this PC – waiting to sync", dim=True), False, False, 0)

        btns = Gtk.Box(spacing=6)
        btns.set_margin_top(4)
        if ctl.can_edit(ev):
            edit = Gtk.Button(label="Edit")
            edit.connect("clicked", lambda *a: (self.popdown(), ctl.edit_event(occ)))
            btns.pack_end(edit, False, False, 0)
            delete = Gtk.Button(label="Delete")
            delete.get_style_context().add_class("destructive-action")
            delete.connect("clicked", lambda *a: (self.popdown(), ctl.delete_occurrence(occ)))
            btns.pack_end(delete, False, False, 0)
            if ev.error:
                discard = Gtk.Button(label="Discard my change")
                discard.connect("clicked", lambda *a: (self.popdown(), ctl.discard_change(ev)))
                btns.pack_start(discard, False, False, 0)
        else:
            btns.pack_start(self._label("Read-only calendar", dim=True), False, False, 0)
        box.pack_start(btns, False, False, 0)
        self.add(box)
        box.show_all()

    @staticmethod
    def _label(text, dim=False, markup=False, cls=None):
        lab = Gtk.Label(xalign=0)
        if markup:
            lab.set_markup(text)
        else:
            lab.set_text(text)
        lab.set_line_wrap(True)
        lab.set_max_width_chars(42)
        if dim:
            lab.get_style_context().add_class("cal-dim")
        if cls:
            lab.get_style_context().add_class(cls)
        return lab

    def _copy_link(self, *a):
        cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        cb.set_text(self.occ.event.meet_url, -1)
        cb.store()
