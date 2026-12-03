"""Shared drawing helpers: theme colours, text, rounded boxes."""

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gtk, Gdk, Pango, PangoCairo  # noqa: E402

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


class Theme:
    """Colours taken from the current GTK theme, so light and dark Mint themes both work."""

    def __init__(self, widget):
        ctx = widget.get_style_context()
        fg = ctx.get_color(Gtk.StateFlags.NORMAL)
        self.fg = (fg.red, fg.green, fg.blue)
        self.bg = self._lookup(ctx, ("theme_base_color", "base_color"), (1, 1, 1))
        self.accent = self._lookup(ctx, ("theme_selected_bg_color", "selected_bg_color"), (0.21, 0.52, 0.89))
        lum = 0.2126 * self.bg[0] + 0.7152 * self.bg[1] + 0.0722 * self.bg[2]
        self.dark = lum < 0.5
        self.weekend = tuple(min(1, max(0, c + (0.04 if self.dark else -0.03))) for c in self.bg)
        self.now = (0.88, 0.2, 0.2)
        self.font = ctx.get_font(Gtk.StateFlags.NORMAL)

    @staticmethod
    def _lookup(ctx, names, default):
        for n in names:
            ok, c = ctx.lookup_color(n)
            if ok:
                return (c.red, c.green, c.blue)
        return default

    def line(self, cr, alpha=0.12):
        cr.set_source_rgba(*self.fg, alpha)


def rounded(cr, x, y, w, h, r=4):
    r = max(0, min(r, w / 2, h / 2))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -1.5708, 0)
    cr.arc(x + w - r, y + h - r, r, 0, 1.5708)
    cr.arc(x + r, y + h - r, r, 1.5708, 3.1416)
    cr.arc(x + r, y + r, r, 3.1416, 4.7124)
    cr.close_path()


def draw_text(cr, theme, text, x, y, w=None, h=None, size=None, bold=False, color=None,
              align=Pango.Alignment.LEFT, wrap=False, alpha=1.0, markup=False):
    layout = PangoCairo.create_layout(cr)
    fd = theme.font.copy()
    if size:
        fd.set_size(int(size * Pango.SCALE))
    if bold:
        fd.set_weight(Pango.Weight.BOLD)
    layout.set_font_description(fd)
    if markup:
        layout.set_markup(text, -1)
    else:
        layout.set_text(text, -1)
    if w is not None:
        layout.set_width(int(max(1, w) * Pango.SCALE))
        layout.set_alignment(align)
        if wrap:
            layout.set_wrap(Pango.WrapMode.WORD_CHAR)
            if h is not None:
                layout.set_height(int(max(1, h) * Pango.SCALE))
        layout.set_ellipsize(Pango.EllipsizeMode.END)
    col = color or theme.fg
    cr.set_source_rgba(col[0], col[1], col[2], alpha)
    cr.move_to(x, y)
    PangoCairo.show_layout(cr, layout)
    return layout.get_pixel_size()


def rect(x, y, w, h):
    r = Gdk.Rectangle()
    r.x, r.y, r.width, r.height = int(x), int(y), max(1, int(w)), max(1, int(h))
    return r


def color_swatch(color, size=12):
    da = Gtk.DrawingArea()
    da.set_size_request(size, size)
    da.set_valign(Gtk.Align.CENTER)

    def draw(w, cr):
        cr.set_source_rgb(*hex_rgb(color))
        rounded(cr, 0, 0, size, size, 3)
        cr.fill()
    da.connect("draw", draw)
    return da


def fmt_time(dt):
    return dt.strftime("%H:%M")


CSS = b"""
.cal-sidebar { padding: 6px; }
.cal-heading { font-weight: bold; opacity: 0.75; margin-top: 8px; }
.cal-status { padding: 2px 8px; opacity: 0.8; }
.cal-pop-title { font-size: 1.25em; font-weight: bold; }
.cal-dim { opacity: 0.7; }
.cal-error { color: #c01c28; }
"""


def install_css():
    prov = Gtk.CssProvider()
    prov.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), prov,
                                             Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
