"""Day, week and month views, drawn with cairo."""

from datetime import date, datetime, timedelta

from gi.repository import Gtk, Gdk, GLib, Pango

from .common import Theme, hex_rgb, text_on, rounded, draw_text, rect, fmt_time

PRESS_MASK = (Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK |
              Gdk.EventMask.POINTER_MOTION_MASK)


def week_start_of(d, week_start):
    return d - timedelta(days=(d.weekday() - week_start) % 7)


def dt(d):
    return datetime(d.year, d.month, d.day)


class _Seg:
    __slots__ = ("occ", "start", "end", "col", "ncols", "day")

    def __init__(self, occ, start, end, day):
        self.occ, self.start, self.end, self.day = occ, start, end, day
        self.col, self.ncols = 0, 1


def layout_columns(segs):
    segs.sort(key=lambda s: (s.start, -(s.end - s.start).total_seconds()))
    cluster, columns, cluster_end = [], [], None

    def finish():
        for s in cluster:
            s.ncols = len(columns)

    for s in segs:
        if cluster and s.start >= cluster_end:
            finish()
            cluster, columns, cluster_end = [], [], None
        for ci, col in enumerate(columns):
            if col[-1].end <= s.start:
                col.append(s)
                s.col = ci
                break
        else:
            columns.append([s])
            s.col = len(columns) - 1
        cluster.append(s)
        cluster_end = s.end if cluster_end is None else max(cluster_end, s.end)
    finish()
    return segs


def assign_lanes(items, key_start, key_end):
    """Greedy lanes for multi-day bars. items get .lane via dict mapping."""
    lanes_end = []
    out = {}
    for it in sorted(items, key=lambda i: (key_start(i), -(key_end(i) - key_start(i)))):
        s, e = key_start(it), key_end(it)
        for li, le in enumerate(lanes_end):
            if le <= s:
                lanes_end[li] = e
                out[id(it)] = li
                break
        else:
            lanes_end.append(e)
            out[id(it)] = len(lanes_end) - 1
    return out, len(lanes_end)


class TimeGridView(Gtk.Box):
    HOUR_H = 46
    GUTTER = 58
    HEAD_H = 46
    LANE_H = 22
    SNAP = 15

    def __init__(self, ctl, ndays, workweek=False):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.ctl, self.ndays, self.workweek = ctl, ndays, workweek
        self.anchor = date.today()
        self.header = Gtk.DrawingArea()
        self.header.add_events(PRESS_MASK)
        self.header.connect("draw", self._draw_header)
        self.header.connect("button-press-event", self._hdr_press)
        self.header.connect("button-release-event", self._hdr_release)
        self.header.connect("motion-notify-event", self._hdr_motion)
        self.grid = Gtk.DrawingArea()
        self.grid.set_size_request(-1, 24 * self.HOUR_H + 1)
        self.grid.add_events(PRESS_MASK)
        self.grid.connect("draw", self._draw_grid)
        self.grid.connect("button-press-event", self._press)
        self.grid.connect("button-release-event", self._release)
        self.grid.connect("motion-notify-event", self._motion)
        self.grid.connect("size-allocate", lambda *a: self.header.queue_draw())
        self.sw = Gtk.ScrolledWindow()
        self.sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.sw.add(self.grid)
        self.pack_start(self.header, False, False, 0)
        self.pack_start(Gtk.Separator(), False, False, 0)
        self.pack_start(self.sw, True, True, 0)
        self.segs, self.bars, self.nlanes = [], [], 0
        self.rects, self.hdr_rects = [], []
        self.drag = None
        self.hdrag = None
        self._scrolled = False
        GLib.timeout_add_seconds(60, self._tick)
        self.grid.connect("map", lambda *a: GLib.idle_add(self._initial_scroll))

    # -- range -----------------------------------------------------------
    def first_day(self):
        if self.ndays == 1:
            return self.anchor
        first = week_start_of(self.anchor, self.ctl.week_start)
        if self.workweek:   # Monday–Friday of that week, whatever day the week starts on
            first += timedelta(days=-first.weekday() % 7)
        return first

    def days(self):
        f = self.first_day()
        return [f + timedelta(days=i) for i in range(self.ndays)]

    def range(self):
        f = self.first_day()
        return dt(f), dt(f + timedelta(days=self.ndays))

    def title(self):
        days = self.days()
        if self.ndays == 1:
            return days[0].strftime("%A %-d %B %Y")
        a, b = days[0], days[-1]
        wk = a.isocalendar()[1] if self.ctl.week_start == 0 else (a + timedelta(days=1)).isocalendar()[1]
        if a.month == b.month:
            return f"{a.strftime('%B %Y')} · week {wk}"
        return f"{a.strftime('%b')} – {b.strftime('%b %Y')} · week {wk}"

    def step(self, direction):
        self.anchor += timedelta(days=(1 if self.ndays == 1 else 7) * direction)

    def _tick(self):
        self.grid.queue_draw()
        self.header.queue_draw()
        return True

    def _initial_scroll(self):
        if not self._scrolled:
            self.scroll_to_hour(self.ctl.settings.get("day_start_hour") or 7)
            self._scrolled = True
        return False

    def scroll_to_hour(self, h):
        adj = self.sw.get_vadjustment()
        adj.set_value(max(0, h * self.HOUR_H - 8))

    # -- data -----------------------------------------------------------------
    def refresh(self):
        a, b = self.range()
        occs = self.ctl.occurrences(a, b)
        days = self.days()
        segs, bars = [], []
        for o in occs:
            if o.all_day or (o.end - o.start) >= timedelta(hours=24):
                bars.append(o)
                continue
            for i, d in enumerate(days):
                ds, de = dt(d), dt(d) + timedelta(days=1)
                s, e = max(o.start, ds), min(o.end, de)
                if s < e or (o.start == o.end and ds <= o.start < de):
                    segs.append(_Seg(o, s, max(e, s + timedelta(minutes=15)), i))
        by_day = {}
        for s in segs:
            by_day.setdefault(s.day, []).append(s)
        self.segs = []
        for lst in by_day.values():
            self.segs.extend(layout_columns(lst))
        first = dt(days[0])
        self.bar_span = {}
        for o in bars:
            s = max(0, (dt(o.start.date()) - first).days)
            end_day = o.end - timedelta(seconds=1) if o.all_day else o.end
            e = min(self.ndays, (dt(end_day.date()) - first).days + 1)
            self.bar_span[id(o)] = (s, max(s + 1, e))
        self.lanes, self.nlanes = assign_lanes(
            bars, lambda o: self.bar_span[id(o)][0], lambda o: self.bar_span[id(o)][1])
        self.bars = bars
        self.header.set_size_request(-1, self.HEAD_H + max(1, self.nlanes) * self.LANE_H + 6)
        self.header.queue_draw()
        self.grid.queue_draw()

    # -- geometry ------------------------------------------------------------------
    def colw(self):
        w = self.grid.get_allocated_width() or 700
        return (w - self.GUTTER) / self.ndays

    def xy_to_time(self, x, y, snap=True):
        cw = self.colw()
        di = int(max(0, min(self.ndays - 1, (x - self.GUTTER) // cw)))
        mins = max(0, min(24 * 60, y / self.HOUR_H * 60))
        if snap:
            mins = round(mins / self.SNAP) * self.SNAP
        return dt(self.days()[di]) + timedelta(minutes=mins), di

    def y_of(self, t):
        return (t.hour * 60 + t.minute) / 60 * self.HOUR_H

    def seg_rect(self, s, day_shift=0, start=None, end=None):
        cw = self.colw()
        start = start or s.start
        end = end or s.end
        x0 = self.GUTTER + (s.day + day_shift) * cw + 2
        width = (cw - 8) / s.ncols
        x = x0 + s.col * width
        y = self.y_of(start)
        mins = (end - start).total_seconds() / 60
        h = max(20, mins / 60 * self.HOUR_H - 2)
        return x, y + 1, max(8, width - 2), h

    # -- drawing ------------------------------------------------------------------
    def _draw_header(self, w, cr):
        th = Theme(w)
        W = self.grid.get_allocated_width() or w.get_allocated_width()
        H = w.get_allocated_height()
        cw = (W - self.GUTTER) / self.ndays
        cr.set_source_rgb(*th.bg)
        cr.paint()
        today = date.today()
        self.hdr_rects = []
        for i, d in enumerate(self.days()):
            x = self.GUTTER + i * cw
            if d.weekday() >= 5:
                cr.set_source_rgb(*th.weekend)
                cr.rectangle(x, 0, cw, H)
                cr.fill()
            th.line(cr)
            cr.rectangle(x, 0, 1, H)
            cr.fill()
            label = d.strftime("%A" if self.ndays == 1 else "%a").capitalize()
            draw_text(cr, th, label, x + 8, 6, cw - 12, size=9, alpha=0.7)
            num = str(d.day)
            if d == today:
                cr.set_source_rgb(*th.accent)
                cr.arc(x + 20, 32, 12, 0, 6.2832)
                cr.fill()
                draw_text(cr, th, num, x + 8, 22, 24, size=12, bold=True,
                          color=text_on(th.accent), align=Pango.Alignment.CENTER)
            else:
                draw_text(cr, th, num, x + 8, 22, 24, size=12, bold=True, align=Pango.Alignment.CENTER)
        draw_text(cr, th, "all-day", 4, self.HEAD_H + 3, self.GUTTER - 8, size=7.5, alpha=0.55,
                  align=Pango.Alignment.RIGHT)
        for o in self.bars:
            s, e = self.bar_span[id(o)]
            if self.hdrag and self.hdrag.get("occ") is o and self.hdrag.get("moved"):
                shift = self.hdrag["shift"]
                s, e = s + shift, e + shift
            lane = self.lanes[id(o)]
            x = self.GUTTER + s * cw + 2
            y = self.HEAD_H + lane * self.LANE_H + 1
            bw = (e - s) * cw - 4
            self._draw_bar(cr, th, o, x, y, bw, self.LANE_H - 3)
            self.hdr_rects.append(((x, y, bw, self.LANE_H - 3), o))
        th.line(cr, 0.18)
        cr.rectangle(0, H - 1, W, 1)
        cr.fill()

    def _draw_bar(self, cr, th, o, x, y, w, h):
        rgb = hex_rgb(self.ctl.color_for(o.event))
        cr.set_source_rgba(*rgb, 0.55 if o.event.dirty else 0.92)
        rounded(cr, x, y, w, h, 4)
        cr.fill()
        label = o.event.title or "(no title)"
        if not o.all_day:
            label = f"{fmt_time(o.start)} {label}"
        draw_text(cr, th, label, x + 6, y + 2, w - 10, size=8.5, bold=True, color=text_on(rgb))

    def _draw_grid(self, w, cr):
        th = Theme(w)
        W, H = w.get_allocated_width(), w.get_allocated_height()
        cw = (W - self.GUTTER) / self.ndays
        cr.set_source_rgb(*th.bg)
        cr.paint()
        days = self.days()
        for i, d in enumerate(days):
            if d.weekday() >= 5:
                cr.set_source_rgb(*th.weekend)
                cr.rectangle(self.GUTTER + i * cw, 0, cw, H)
                cr.fill()
        for h in range(24):
            y = h * self.HOUR_H
            th.line(cr, 0.13)
            cr.rectangle(self.GUTTER, y, W - self.GUTTER, 1)
            cr.fill()
            th.line(cr, 0.05)
            cr.rectangle(self.GUTTER, y + self.HOUR_H / 2, W - self.GUTTER, 1)
            cr.fill()
            if h:
                draw_text(cr, th, f"{h:02d}:00", 4, y - 8, self.GUTTER - 12, size=8, alpha=0.6,
                          align=Pango.Alignment.RIGHT)
        for i in range(self.ndays):
            th.line(cr, 0.13)
            cr.rectangle(self.GUTTER + i * cw, 0, 1, H)
            cr.fill()
        # selection
        if self.drag and self.drag["mode"] == "select" and self.drag.get("moved"):
            a, b = sorted([self.drag["t0"], self.drag["t1"]])
            if b == a:
                b = a + timedelta(minutes=self.SNAP)
            di = self.drag["day"]
            cr.set_source_rgba(*th.accent, 0.3)
            rounded(cr, self.GUTTER + di * cw + 2, self.y_of(a), cw - 6, self.y_of(b) - self.y_of(a) if b.date() == a.date() else H - self.y_of(a), 4)
            cr.fill()
            draw_text(cr, th, f"{fmt_time(a)} – {fmt_time(b)}", self.GUTTER + di * cw + 8, self.y_of(a) + 3,
                      cw - 14, size=8.5, bold=True)
        # events
        self.rects = []
        dragging = self.drag["seg"].occ if self.drag and self.drag["mode"] in ("move", "resize") else None
        for s in self.segs:
            x, y, ww, hh = self.seg_rect(s)
            if dragging is s.occ:
                self._draw_block(cr, th, s.occ, x, y, ww, hh, alpha=0.3, start=s.start, end=s.end)
                continue
            self._draw_block(cr, th, s.occ, x, y, ww, hh, start=s.start, end=s.end)
            self.rects.append(((x, y, ww, hh), s))
        if dragging is not None:
            s = self.drag["seg"]
            ns, ne = self.drag["new_start"], self.drag["new_end"]
            shift = (ns.date() - s.start.date()).days if self.drag["mode"] == "move" else 0
            shift = max(-s.day, min(self.ndays - 1 - s.day, shift))
            x, y, ww, hh = self.seg_rect(s, shift, ns, ne)
            x = self.GUTTER + (s.day + shift) * cw + 2
            self._draw_block(cr, th, s.occ, x, y, cw - 8, hh, alpha=0.85, start=ns, end=ne, outline=True)
        # now line
        now = datetime.now()
        for i, d in enumerate(days):
            if d == now.date():
                y = self.y_of(now)
                cr.set_source_rgb(*th.now)
                cr.rectangle(self.GUTTER + i * cw, y - 1, cw, 2)
                cr.fill()
                cr.arc(self.GUTTER + i * cw, y, 4, 0, 6.2832)
                cr.fill()

    def _draw_block(self, cr, th, o, x, y, w, h, alpha=None, start=None, end=None, outline=False):
        rgb = hex_rgb(self.ctl.color_for(o.event))
        a = alpha if alpha is not None else (0.6 if o.event.dirty else 0.92)
        cr.set_source_rgba(*rgb, a)
        rounded(cr, x, y, w, h, 5)
        cr.fill()
        if outline or o.event.error:
            cr.set_source_rgba(*(th.now if o.event.error else th.fg), 0.9)
            cr.set_line_width(1.5)
            rounded(cr, x + 0.75, y + 0.75, w - 1.5, h - 1.5, 5)
            cr.stroke()
        fg = text_on(rgb)
        title = o.event.title or "(no title)"
        if o.event.meet_url or o.event.kmeet_pending:
            title = "🎥 " + title
        if o.event.is_recurring:
            title += " ⟳"
        start, end = start or o.start, end or o.end
        if h < 34:
            draw_text(cr, th, f"{title}  {fmt_time(start)}", x + 5, y + 2, w - 8, size=8.5, bold=True, color=fg)
            return
        draw_text(cr, th, title, x + 5, y + 3, w - 8, h - 22, size=8.5, bold=True, color=fg, wrap=True)
        sub = f"{fmt_time(start)} – {fmt_time(end)}"
        if o.event.location:
            sub += f" · {o.event.location}"
        lines = 1 if h < 60 else 2
        draw_text(cr, th, sub, x + 5, y + h - 4 - 15 * lines, w - 8, 15 * lines, size=8, color=fg,
                  alpha=0.9, wrap=lines > 1)

    # -- grid interaction ------------------------------------------------------------------
    def _hit(self, x, y):
        for (rx, ry, rw, rh), s in reversed(self.rects):
            if rx <= x <= rx + rw and ry <= y <= ry + rh:
                return s, (rx, ry, rw, rh)
        return None, None

    def _press(self, w, ev):
        if ev.button != 1:
            return False
        if ev.type == Gdk.EventType._2BUTTON_PRESS:
            s, _ = self._hit(ev.x, ev.y)
            if s is None:
                t, di = self.xy_to_time(ev.x, ev.y)
                t = t.replace(minute=(t.minute // 30) * 30)
                self.drag = None
                self.ctl.create_event(t, t + timedelta(hours=1), False)
            return True
        s, r = self._hit(ev.x, ev.y)
        t, di = self.xy_to_time(ev.x, ev.y)
        if s is not None:
            editable = self.ctl.can_edit(s.occ.event)
            mode = "press"
            resize = editable and ev.y > r[1] + r[3] - 7 and s.end == s.occ.end
            self.drag = {"mode": mode, "seg": s, "rect": r, "x0": ev.x, "y0": ev.y, "t0": t,
                         "resize": resize, "editable": editable,
                         "new_start": s.occ.start, "new_end": s.occ.end}
        else:
            self.drag = {"mode": "select", "day": di, "t0": t, "t1": t, "x0": ev.x, "y0": ev.y, "moved": False}
        return True

    def _motion(self, w, ev):
        if not self.drag:
            s, r = self._hit(ev.x, ev.y)
            win = w.get_window()
            if win:
                name = "ns-resize" if (s and self.ctl.can_edit(s.occ.event) and ev.y > r[1] + r[3] - 7
                                       and s.end == s.occ.end) else ("pointer" if s else "default")
                win.set_cursor(Gdk.Cursor.new_from_name(w.get_display(), name))
            return False
        d = self.drag
        if d["mode"] == "select":
            t, _ = self.xy_to_time(ev.x, ev.y)
            t = dt(self.days()[d["day"]]) + (t - dt(t.date()))
            if abs(ev.y - d["y0"]) > 4:
                d["moved"] = True
            d["t1"] = t
            self.grid.queue_draw()
            return True
        if d["mode"] == "press" and d["editable"] and (abs(ev.x - d["x0"]) > 4 or abs(ev.y - d["y0"]) > 4):
            d["mode"] = "resize" if d["resize"] else "move"
        if d["mode"] in ("move", "resize"):
            t, di = self.xy_to_time(ev.x, ev.y)
            o = d["seg"].occ
            if d["mode"] == "move":
                delta = t - d["t0"]
                d["new_start"], d["new_end"] = o.start + delta, o.end + delta
            else:
                end = max(o.start + timedelta(minutes=self.SNAP), t)
                d["new_start"], d["new_end"] = o.start, end
            self.grid.queue_draw()
        return True

    def _release(self, w, ev):
        d, self.drag = self.drag, None
        if not d or ev.button != 1:
            return False
        if d["mode"] == "select":
            a, b = sorted([d["t0"], d["t1"]])
            if d["moved"] and b > a:
                self.ctl.create_event(a, b, False)
            self.grid.queue_draw()
        elif d["mode"] == "press":
            self.ctl.show_event(d["seg"].occ, self.grid, rect(*d["rect"]))
        elif d["mode"] in ("move", "resize"):
            o = d["seg"].occ
            if (d["new_start"], d["new_end"]) != (o.start, o.end):
                self.ctl.move_occurrence(o, d["new_start"], d["new_end"])
            self.grid.queue_draw()
        return True

    # -- header interaction ------------------------------------------------------------------
    def _hdr_hit(self, x, y):
        for (rx, ry, rw, rh), o in reversed(self.hdr_rects):
            if rx <= x <= rx + rw and ry <= y <= ry + rh:
                return o, (rx, ry, rw, rh)
        return None, None

    def _hdr_day(self, x):
        cw = self.colw()
        return int(max(0, min(self.ndays - 1, (x - self.GUTTER) // cw)))

    def _hdr_press(self, w, ev):
        if ev.button != 1:
            return False
        o, r = self._hdr_hit(ev.x, ev.y)
        if ev.type == Gdk.EventType._2BUTTON_PRESS:
            if o is None and ev.y > self.HEAD_H - 4:
                d = self.days()[self._hdr_day(ev.x)]
                self.hdrag = None
                self.ctl.create_event(dt(d), dt(d) + timedelta(days=1), True)
            return True
        if o is not None:
            self.hdrag = {"occ": o, "rect": r, "day0": self._hdr_day(ev.x), "shift": 0, "moved": False,
                          "editable": self.ctl.can_edit(o.event)}
        elif ev.y < self.HEAD_H and self.ndays > 1 and ev.x > self.GUTTER:
            self.ctl.goto_day(self.days()[self._hdr_day(ev.x)])
        return True

    def _hdr_motion(self, w, ev):
        if not self.hdrag or not self.hdrag["editable"]:
            return False
        shift = self._hdr_day(ev.x) - self.hdrag["day0"]
        if shift != self.hdrag["shift"]:
            self.hdrag["shift"] = shift
            self.hdrag["moved"] = True
            self.header.queue_draw()
        return True

    def _hdr_release(self, w, ev):
        d, self.hdrag = self.hdrag, None
        if not d:
            return False
        o = d["occ"]
        if d["moved"] and d["shift"]:
            delta = timedelta(days=d["shift"])
            self.ctl.move_occurrence(o, o.start + delta, o.end + delta)
        else:
            self.ctl.show_event(o, self.header, rect(*d["rect"]))
        self.header.queue_draw()
        return True


class MonthView(Gtk.DrawingArea):
    HEAD_H = 26
    CHIP_H = 18

    def __init__(self, ctl):
        super().__init__()
        self.ctl = ctl
        self.anchor = date.today()
        self.add_events(PRESS_MASK)
        self.connect("draw", self._draw)
        self.connect("button-press-event", self._press)
        self.connect("button-release-event", self._release)
        self.connect("motion-notify-event", self._motion)
        self.occs = []
        self.chip_rects, self.more_rects, self.num_rects = [], [], []
        self.drag = None

    def first_day(self):
        return week_start_of(self.anchor.replace(day=1), self.ctl.week_start)

    def range(self):
        f = self.first_day()
        return dt(f), dt(f + timedelta(days=42))

    def title(self):
        return self.anchor.strftime("%B %Y")

    def step(self, direction):
        y, m = self.anchor.year, self.anchor.month + direction
        y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
        self.anchor = date(y, m, 1)

    def refresh(self):
        a, b = self.range()
        self.occs = sorted(self.ctl.occurrences(a, b),
                           key=lambda o: (not (o.all_day or o.end - o.start >= timedelta(hours=24)), o.start,
                                          -(o.end - o.start).total_seconds()))
        self.queue_draw()

    def _cell(self, x, y):
        W, H = self.get_allocated_width(), self.get_allocated_height()
        cw, ch = W / 7, (H - self.HEAD_H) / 6
        c = int(max(0, min(6, x // cw)))
        r = int(max(0, min(5, (y - self.HEAD_H) // ch)))
        return self.first_day() + timedelta(days=r * 7 + c)

    def _draw(self, w, cr):
        th = Theme(w)
        W, H = w.get_allocated_width(), w.get_allocated_height()
        cw, ch = W / 7, (H - self.HEAD_H) / 6
        cr.set_source_rgb(*th.bg)
        cr.paint()
        first = self.first_day()
        for c in range(7):
            d = first + timedelta(days=c)
            draw_text(cr, th, d.strftime("%a").capitalize(), c * cw + 8, 5, cw - 12, size=9, alpha=0.65)
        per_day = {}
        for o in self.occs:
            end = o.end - timedelta(seconds=1) if o.end > o.start else o.end
            d = o.start.date()
            while d <= end.date():
                per_day.setdefault(d, []).append(o)
                d += timedelta(days=1)
        today = date.today()
        self.chip_rects, self.more_rects, self.num_rects = [], [], []
        drag_target = self._cell(*self.drag["pos"]) if self.drag and self.drag.get("moved") else None
        for r in range(6):
            for c in range(7):
                d = first + timedelta(days=r * 7 + c)
                x, y = c * cw, self.HEAD_H + r * ch
                if d.month != self.anchor.month:
                    cr.set_source_rgb(*th.weekend)
                    cr.rectangle(x, y, cw, ch)
                    cr.fill()
                if d == drag_target:
                    cr.set_source_rgba(*th.accent, 0.18)
                    cr.rectangle(x, y, cw, ch)
                    cr.fill()
                th.line(cr)
                cr.rectangle(x, y, cw, 1)
                cr.fill()
                cr.rectangle(x, y, 1, ch)
                cr.fill()
                alpha = 1.0 if d.month == self.anchor.month else 0.45
                if d == today:
                    cr.set_source_rgb(*th.accent)
                    cr.arc(x + 16, y + 13, 11, 0, 6.2832)
                    cr.fill()
                    draw_text(cr, th, str(d.day), x + 4, y + 4, 24, size=9.5, bold=True,
                              color=text_on(th.accent), align=Pango.Alignment.CENTER)
                else:
                    draw_text(cr, th, str(d.day), x + 4, y + 4, 24, size=9.5, bold=True, alpha=alpha,
                              align=Pango.Alignment.CENTER)
                self.num_rects.append(((x + 2, y + 1, 28, 24), d))
                items = per_day.get(d, [])
                avail = int((ch - 28) // (self.CHIP_H + 2))
                show = items if len(items) <= avail else items[:max(0, avail - 1)]
                cy = y + 26
                for o in show:
                    self._chip(cr, th, o, x + 3, cy, cw - 6, d)
                    self.chip_rects.append(((x + 3, cy, cw - 6, self.CHIP_H), o, d))
                    cy += self.CHIP_H + 2
                if len(show) < len(items):
                    n = len(items) - len(show)
                    draw_text(cr, th, f"+{n} more", x + 8, cy + 1, cw - 12, size=8, bold=True, alpha=0.7)
                    self.more_rects.append(((x + 3, cy, cw - 6, self.CHIP_H), d))

    def _chip(self, cr, th, o, x, y, w, d):
        rgb = hex_rgb(self.ctl.color_for(o.event))
        long_ = o.all_day or o.end - o.start >= timedelta(hours=24)
        title = o.event.title or "(no title)"
        if o.event.meet_url or o.event.kmeet_pending:
            title = "🎥 " + title
        if long_:
            cr.set_source_rgba(*rgb, 0.55 if o.event.dirty else 0.9)
            rounded(cr, x, y, w, self.CHIP_H, 4)
            cr.fill()
            draw_text(cr, th, title, x + 6, y + 1, w - 10, size=8.5, bold=True, color=text_on(rgb))
        else:
            cr.set_source_rgba(*rgb, 0.5 if o.event.dirty else 1)
            cr.arc(x + 6, y + self.CHIP_H / 2, 3.5, 0, 6.2832)
            cr.fill()
            draw_text(cr, th, f"<b>{fmt_time(o.start)}</b> {GLib.markup_escape_text(title)}",
                      x + 13, y + 1, w - 16, size=8.5, markup=True)

    @staticmethod
    def _inside(r, x, y):
        rx, ry, rw, rh = r
        return rx <= x <= rx + rw and ry <= y <= ry + rh

    def _press(self, w, ev):
        if ev.button != 1:
            return False
        if ev.type == Gdk.EventType._2BUTTON_PRESS:
            if not any(self._inside(r, ev.x, ev.y) for r, *_ in self.chip_rects):
                d = self._cell(ev.x, ev.y)
                self.drag = None
                self.ctl.create_event(dt(d) + timedelta(hours=9), dt(d) + timedelta(hours=10), False)
            return True
        for r, o, d in reversed(self.chip_rects):
            if self._inside(r, ev.x, ev.y):
                self.drag = {"occ": o, "rect": r, "day0": self._cell(ev.x, ev.y), "x0": ev.x, "y0": ev.y,
                             "pos": (ev.x, ev.y), "moved": False, "editable": self.ctl.can_edit(o.event)}
                return True
        for r, d in self.more_rects + self.num_rects:
            if self._inside(r, ev.x, ev.y):
                self.ctl.goto_day(d)
                return True
        return True

    def _motion(self, w, ev):
        if not self.drag or not self.drag["editable"]:
            return False
        if abs(ev.x - self.drag["x0"]) > 5 or abs(ev.y - self.drag["y0"]) > 5:
            self.drag["moved"] = True
        self.drag["pos"] = (ev.x, ev.y)
        self.queue_draw()
        return True

    def _release(self, w, ev):
        d, self.drag = self.drag, None
        if not d:
            return False
        if d["moved"]:
            shift = (self._cell(ev.x, ev.y) - d["day0"]).days
            if shift:
                o = d["occ"]
                self.ctl.move_occurrence(o, o.start + timedelta(days=shift), o.end + timedelta(days=shift))
            self.queue_draw()
        else:
            self.ctl.show_event(d["occ"], self, rect(*d["rect"]))
        return True
