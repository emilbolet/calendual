"""Shared drawing helpers: theme colours, text, rounded boxes, date formats."""

import configparser
import functools
import os
import re
import sys

from ..qt import QtCore, QtGui, QtWidgets, Qt, flag

FALLBACK_COLOR = "#3584e4"


def hex_rgb(color):
    c = (color or FALLBACK_COLOR).lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    try:
        return tuple(int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except ValueError:
        return hex_rgb(FALLBACK_COLOR)


def text_on(rgb):
    r, g, b = rgb
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return (0.1, 0.1, 0.1) if lum > 0.62 else (1, 1, 1)


def qcolor(rgb, alpha=1.0):
    c = QtGui.QColor()
    c.setRgbF(rgb[0], rgb[1], rgb[2], max(0.0, min(1.0, alpha)))
    return c


def _rgb(c):
    return (c.redF(), c.greenF(), c.blueF())


class Theme:
    """Colours taken from the widget's palette, so light and dark system themes both work."""

    def __init__(self, widget):
        pal = widget.palette()
        R = QtGui.QPalette.ColorRole
        self.fg = _rgb(pal.color(R.Text))
        self.bg = _rgb(pal.color(R.Base))
        self.accent = _rgb(pal.color(R.Highlight))
        lum = 0.2126 * self.bg[0] + 0.7152 * self.bg[1] + 0.0722 * self.bg[2]
        self.dark = lum < 0.5
        self.weekend = tuple(min(1, max(0, c + (0.04 if self.dark else -0.03))) for c in self.bg)
        self.now = (0.88, 0.2, 0.2)
        self.font = QtGui.QFont(widget.font())

    def line(self, p, alpha=0.12):
        p.setBrush(qcolor(self.fg, alpha))


def painter(widget):
    p = QtGui.QPainter(widget)
    p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QtGui.QPainter.RenderHint.TextAntialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    return p


def fill_rect(p, x, y, w, h, color):
    p.fillRect(QtCore.QRectF(x, y, w, h), color)


def rounded(p, x, y, w, h, r=4, color=None, outline=None, width=1.5):
    """Fill (color) and/or stroke (outline) a rounded rectangle."""
    r = max(0, min(r, w / 2, h / 2))
    p.save()
    p.setPen(QtGui.QPen(outline, width) if outline is not None else Qt.PenStyle.NoPen)
    p.setBrush(color if color is not None else Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QtCore.QRectF(x, y, w, h), r, r)
    p.restore()


def circle(p, cx, cy, r, color):
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    p.drawEllipse(QtCore.QPointF(cx, cy), r, r)
    p.restore()


def _font(theme, size=None, bold=False):
    f = QtGui.QFont(theme.font)
    if size:
        f.setPointSizeF(size)
    f.setBold(bold)
    return f


LEFT, CENTER, RIGHT = Qt.AlignmentFlag.AlignLeft, Qt.AlignmentFlag.AlignHCenter, Qt.AlignmentFlag.AlignRight


def wrap_lines(fm, text, w, max_lines):
    """Greedy word wrap of text into at most max_lines lines no wider than w; the last line is elided
    when the text does not fit. A word wider than w is elided on its own line."""
    elide = Qt.TextElideMode.ElideRight
    words = [wd for wd in text.replace("\n", " ").split(" ") if wd]  # not split(): keep no-break spaces
    lines, cur = [], ""
    for i, word in enumerate(words):
        cand = f"{cur} {word}" if cur else word
        if not cur or fm.horizontalAdvance(cand) <= w:
            cur = cand
            continue
        lines.append(cur)
        if len(lines) == max_lines:
            break
        cur = word
    else:
        if cur:
            lines.append(cur)
        return [fm.elidedText(ln, elide, w) for ln in lines]
    # ran out of lines: the last one carries the rest of the text, elided
    lines[-1] = fm.elidedText(" ".join([lines[-1]] + words[i:]), elide, w)
    return [fm.elidedText(ln, elide, w) for ln in lines]


def line_height(theme, size=None, bold=False):
    return QtGui.QFontMetricsF(_font(theme, size, bold)).height()


def draw_text(p, theme, text, x, y, w=None, h=None, size=None, bold=False, color=None,
              align=LEFT, wrap=False, alpha=1.0, max_lines=None):
    """Text with its top-left at (x, y). One line, elided to w, unless wrap: then it wraps inside w x h
    (clipped), or, with max_lines, into at most that many whole lines with the last one elided.
    Returns (width, height) of what was drawn."""
    f = _font(theme, size, bold)
    fm = QtGui.QFontMetricsF(f)
    p.save()
    p.setFont(f)
    p.setPen(qcolor(color or theme.fg, alpha))
    if max_lines is not None and w is not None:
        lines = wrap_lines(fm, text, max(1, w), max(1, max_lines))
        for n, ln in enumerate(lines):
            p.drawText(QtCore.QRectF(x, y + n * fm.height(), max(1, w), fm.height() + 2),
                       flag(align, Qt.AlignmentFlag.AlignTop), ln)
        p.restore()
        return max((fm.horizontalAdvance(ln) for ln in lines), default=0), len(lines) * fm.height()
    if w is None:
        p.drawText(QtCore.QPointF(x, y + fm.ascent()), text)
        p.restore()
        return fm.horizontalAdvance(text), fm.height()
    w = max(1, w)
    if wrap:
        h = h if h is not None else 10000
        box = QtCore.QRectF(x, y, w, max(1, h))
        p.setClipRect(box)
        r = p.drawText(box, flag(align, Qt.AlignmentFlag.AlignTop, Qt.TextFlag.TextWordWrap), text)
        p.restore()
        return r.width(), min(r.height(), h)
    line = text.replace("\n", " ")
    shown = fm.elidedText(line, Qt.TextElideMode.ElideRight, w)
    p.drawText(QtCore.QRectF(x, y, w, fm.height() + 2), flag(align, Qt.AlignmentFlag.AlignTop), shown)
    p.restore()
    return min(w, fm.horizontalAdvance(shown)), fm.height()


def text_width(theme, text, size=None, bold=False):
    return QtGui.QFontMetricsF(_font(theme, size, bold)).horizontalAdvance(text)


class ColorSwatch(QtWidgets.QWidget):
    def __init__(self, color=None, size=12, parent=None):
        super().__init__(parent)
        self._color, self._size = color, size
        self.setFixedSize(size, size)

    def set_color(self, color):
        self._color = color
        self.update()

    def paintEvent(self, ev):
        p = painter(self)
        rounded(p, 0, 0, self._size, self._size, 3, qcolor(hex_rgb(self._color)))
        p.end()


def fmt_time(dt):
    return dt.strftime("%H:%M")


def fmt_date(d, pattern):
    """strftime with %-d (day without leading zero), which Windows' strftime does not know."""
    return d.strftime(pattern.replace("%-d", str(d.day)))


def dim(widget, amount=0.7):
    """Draw a widget's text weaker, like GTK's opacity style: an opacity effect, so it follows palette
    (light/dark) changes instead of freezing the colour it had when it was created."""
    eff = QtWidgets.QGraphicsOpacityEffect(widget)
    eff.setOpacity(amount)
    widget.setGraphicsEffect(eff)
    return widget


def error_style(widget):
    widget.setStyleSheet("color: #c01c28;")
    return widget


def _read_theme(name, paths):
    """(Inherits, Directories) of an icon theme's index.theme, or None if it is not installed."""
    for base in paths:
        index = os.path.join(base, name, "index.theme")
        if os.path.isfile(index):
            cp = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                cp.read(index, encoding="utf-8")
                get = lambda key: [x.strip() for x in cp.get("Icon Theme", key, fallback="").split(",")
                                   if x.strip()]
                return get("Inherits"), get("Directories") + get("ScaledDirectories")
            except (configparser.Error, UnicodeDecodeError):
                return [], []
    return None


def _theme_chain(name, paths, seen):
    """[(theme, directories)] for the icon theme and everything it inherits, depth first (freedesktop)."""
    if name in seen:
        return []
    seen.add(name)
    info = _read_theme(name, paths)
    if info is None:
        return []
    parents, dirs = info
    out = [(name, dirs)]
    for parent in parents:
        out += _theme_chain(parent, paths, seen)
    return out


@functools.lru_cache(maxsize=4)
def _icon_themes(name, paths):
    seen = set()
    return _theme_chain(name, paths, seen) + _theme_chain("hicolor", paths, seen)


@functools.lru_cache(maxsize=None)
def _symbolic_svg(name):
    """SVG bytes of a GTK symbolic icon from the current icon theme or one it inherits. Qt 6.4 does not
    find most of these, so a lookup by name falls back to Mint-Y's legacy full-colour icons, which look
    washed out in a toolbar."""
    if not sys.platform.startswith("linux") or not name.endswith("-symbolic"):
        return None
    paths = tuple(p for p in QtGui.QIcon.themeSearchPaths() if not p.startswith(":"))
    for theme, dirs in _icon_themes(QtGui.QIcon.themeName() or "hicolor", paths):
        for d in dirs:
            for base in paths:
                path = os.path.join(base, theme, d, name + ".svg")
                if os.path.isfile(path):
                    try:
                        with open(path, "rb") as f:
                            return f.read()
                    except OSError:
                        pass
    return None


_HEX = re.compile(rb"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")


class SymbolicIconEngine(QtGui.QIconEngine):
    """A GTK symbolic SVG drawn in the palette's text colour at paint time, as GTK does, so it follows
    light and dark themes without being rebuilt."""

    def __init__(self, svg):
        super().__init__()
        self._svg = svg
        self._cache = {}

    def _colored(self, mode):
        group = (QtGui.QPalette.ColorGroup.Disabled if mode == QtGui.QIcon.Mode.Disabled
                 else QtGui.QPalette.ColorGroup.Active)
        col = QtWidgets.QApplication.palette().color(group, QtGui.QPalette.ColorRole.WindowText).name()
        data = _HEX.sub(col.encode(), self._svg)
        if data == self._svg:  # no colour given: the default fill is black
            data = data.replace(b"<svg", f'<svg fill="{col}"'.encode(), 1)
        return col, data

    def pixmap(self, size, mode, state):
        col, data = self._colored(mode)
        key = (size.width(), size.height(), col)
        if key not in self._cache:
            buf = QtCore.QBuffer()
            buf.setData(QtCore.QByteArray(data))
            buf.open(QtCore.QIODevice.OpenModeFlag.ReadOnly)
            reader = QtGui.QImageReader(buf, QtCore.QByteArray(b"svg"))
            reader.setScaledSize(size)
            img = reader.read()
            pm = QtGui.QPixmap.fromImage(img) if not img.isNull() else QtGui.QPixmap(size)
            if img.isNull():
                pm.fill(Qt.GlobalColor.transparent)
            self._cache[key] = pm
        return QtGui.QPixmap(self._cache[key])

    def paint(self, painter, rect, mode, state):
        dpr = painter.device().devicePixelRatioF() if painter.device() else 1.0
        pm = self.pixmap(QtCore.QSize(round(rect.width() * dpr), round(rect.height() * dpr)), mode, state)
        pm.setDevicePixelRatio(dpr)
        painter.drawPixmap(rect, pm)

    def clone(self):
        return SymbolicIconEngine(self._svg)


def themed_icon(names, fallback=None):
    """First icon theme name that exists (Linux), else a QStyle standard icon (Windows / macOS).
    GTK symbolic names are drawn in the palette's text colour."""
    for n in names:
        svg = _symbolic_svg(n)
        if svg:
            return QtGui.QIcon(SymbolicIconEngine(svg))
        if QtGui.QIcon.hasThemeIcon(n):
            return QtGui.QIcon.fromTheme(n)
    if fallback is not None:
        return QtWidgets.QApplication.style().standardIcon(fallback)
    return QtGui.QIcon()


def open_url(url):
    QtGui.QDesktopServices.openUrl(QtCore.QUrl(url))


def copy_text(text):
    QtWidgets.QApplication.clipboard().setText(text)
