"""Shared drawing helpers: theme colours, text, rounded boxes, date formats."""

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


def draw_text(p, theme, text, x, y, w=None, h=None, size=None, bold=False, color=None,
              align=LEFT, wrap=False, alpha=1.0):
    """Text with its top-left at (x, y). One line, elided to w, unless wrap: then it wraps inside w x h
    (clipped). Returns (width, height) of what was drawn."""
    f = _font(theme, size, bold)
    fm = QtGui.QFontMetricsF(f)
    p.save()
    p.setFont(f)
    p.setPen(qcolor(color or theme.fg, alpha))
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


def themed_icon(names, fallback=None):
    """First icon theme name that exists (Linux), else a QStyle standard icon (Windows / macOS)."""
    for n in names:
        if QtGui.QIcon.hasThemeIcon(n):
            return QtGui.QIcon.fromTheme(n)
    if fallback is not None:
        return QtWidgets.QApplication.style().standardIcon(fallback)
    return QtGui.QIcon()


def open_url(url):
    QtGui.QDesktopServices.openUrl(QtCore.QUrl(url))


def copy_text(text):
    QtWidgets.QApplication.clipboard().setText(text)
