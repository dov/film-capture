#!/usr/bin/env python3
'''ScrollableImage: a pure python GTK3 image viewer widget.

Replicates the basic giv interaction:
  * mouse wheel zooms in/out around the pointer
  * zooming in uses nearest neighbour interpolation (pixel peeking),
    zooming out uses smooth interpolation
  * left/middle button drag pans
  * right button drag zooms around the press position: dragging up
    (dy < 0) zooms in, dragging down zooms out
  * scrollbars appear only when the zoomed image is larger than the widget
  * 'f' fits the image to the window, '1' shows it at 100%,
    '+'/'-' zoom around the window center
'''
import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
gi.require_version('GdkPixbuf', '2.0')
from gi.repository import Gtk, Gdk, GdkPixbuf, GObject, GLib
import cairo

ZOOM_STEP = 1.25
MIN_ZOOM = 0.01
MAX_ZOOM = 200.0
ZOOM_DRAG_PIXELS = 100.0  # vertical drag (pixels) per doubling of the zoom


class ScrollableImage(Gtk.Overlay):
    __gsignals__ = {
        # (image x, image y) as floats under the pointer; -1,-1 if outside
        'pointer-moved': (GObject.SignalFlags.RUN_FIRST, None, (float, float)),
        'zoom-changed': (GObject.SignalFlags.RUN_FIRST, None, (float,)),
    }

    def __init__(self, pixbuf=None):
        super().__init__()
        self.area = Gtk.DrawingArea()
        self.add(self.area)
        # Scrollbars float over the drawing area so showing/hiding them never
        # changes the viewport size (no show/hide feedback loops).
        self.hadj = Gtk.Adjustment()
        self.vadj = Gtk.Adjustment()
        self.hbar = Gtk.Scrollbar(orientation=Gtk.Orientation.HORIZONTAL,
                                  adjustment=self.hadj)
        self.vbar = Gtk.Scrollbar(orientation=Gtk.Orientation.VERTICAL,
                                  adjustment=self.vadj)
        self.hbar.set_valign(Gtk.Align.END)
        self.hbar.set_halign(Gtk.Align.FILL)
        self.vbar.set_halign(Gtk.Align.END)
        self.vbar.set_valign(Gtk.Align.FILL)
        for bar in (self.hbar, self.vbar):
            bar.set_no_show_all(True)
            self.add_overlay(bar)
        self.hadj.connect('value-changed', self._on_hadj)
        self.vadj.connect('value-changed', self._on_vadj)
        self._updating_bars = False
        self._zdrag = None        # (x0, y0, zoom0, offset0) during right drag
        self.pixbuf = None
        self._surface = None
        self.zoom = 1.0       # screen pixels per image pixel
        self.offset = [0.0, 0.0]  # screen position of image origin
        self._fit_mode = True     # refit on resize until the user zooms
        self._drag = None
        self._live = False
        self.last_pos = (0, 0)
        self.area.set_can_focus(True)
        self.area.add_events(Gdk.EventMask.SCROLL_MASK
                        | Gdk.EventMask.SMOOTH_SCROLL_MASK
                        | Gdk.EventMask.BUTTON_PRESS_MASK
                        | Gdk.EventMask.BUTTON_RELEASE_MASK
                        | Gdk.EventMask.POINTER_MOTION_MASK
                        | Gdk.EventMask.KEY_PRESS_MASK)
        self.area.connect('draw', self._on_draw)
        self.area.connect('scroll-event', self._on_scroll)
        self.area.connect('button-press-event', self._on_button_press)
        self.area.connect('button-release-event', self._on_button_release)
        self.area.connect('motion-notify-event', self._on_motion)
        self.area.connect('key-press-event', self._on_key)
        self.area.connect('size-allocate', self._on_size_allocate)
        if pixbuf is not None:
            self.set_pixbuf(pixbuf)

    # ---- public API ----
    @classmethod
    def new_from_file(cls, filename):
        return cls(GdkPixbuf.Pixbuf.new_from_file(filename))

    def set_from_file(self, filename, keep_view=False):
        self.set_pixbuf(GdkPixbuf.Pixbuf.new_from_file(filename), keep_view)

    def set_pixbuf(self, pixbuf, keep_view=False):
        '''Show a new image. With keep_view the zoom/pan is preserved if the
        size is unchanged (useful for live updates).'''
        same = (keep_view and self.pixbuf is not None
                and pixbuf is not None
                and pixbuf.get_width() == self.pixbuf.get_width()
                and pixbuf.get_height() == self.pixbuf.get_height())
        self.pixbuf = pixbuf
        # Live updates (keep_view) use the cheap bilinear filter when scaling
        # down: FILTER_BEST costs ~70 ms per frame and pegs the GTK thread.
        self._live = keep_view
        self._surface = self._make_surface(pixbuf) if pixbuf else None
        if not same:
            self._fit_mode = True
            self.fit()
        self.area.queue_draw()

    def fit(self):
        '''Scale the image to fit the window and center it.'''
        self._fit_mode = True
        if self.pixbuf is None:
            return
        w, h = self._win_size()
        iw, ih = self.pixbuf.get_width(), self.pixbuf.get_height()
        self.zoom = min(w / iw, h / ih)
        self.offset = [(w - iw * self.zoom) / 2, (h - ih * self.zoom) / 2]
        self.emit('zoom-changed', self.zoom)
        self._apply_view()

    def set_zoom(self, zoom, cx=None, cy=None):
        '''Set the zoom keeping screen point (cx, cy) fixed; the window
        center by default.'''
        if self.pixbuf is None:
            return
        w, h = self._win_size()
        if cx is None:
            cx, cy = w / 2, h / 2
        zoom = max(MIN_ZOOM, min(MAX_ZOOM, zoom))
        ix = (cx - self.offset[0]) / self.zoom
        iy = (cy - self.offset[1]) / self.zoom
        self.zoom = zoom
        self.offset = [cx - ix * zoom, cy - iy * zoom]
        self._fit_mode = False
        self.emit('zoom-changed', self.zoom)
        self._apply_view()

    def screen_to_image(self, sx, sy):
        return ((sx - self.offset[0]) / self.zoom,
                (sy - self.offset[1]) / self.zoom)

    def pixel_at(self, sx, sy):
        '''Return (x, y, (r, g, b[, a])) for the pixel under a screen point
        or None when outside the image.'''
        if self.pixbuf is None:
            return None
        x, y = self.screen_to_image(sx, sy)
        x, y = int(x // 1), int(y // 1)
        if not (0 <= x < self.pixbuf.get_width()
                and 0 <= y < self.pixbuf.get_height()):
            return None
        n = self.pixbuf.get_n_channels()
        i = y * self.pixbuf.get_rowstride() + x * n
        return x, y, tuple(self.pixbuf.get_pixels()[i:i + n])

    # ---- internals ----
    def _win_size(self):
        return (max(1, self.area.get_allocated_width()),
                max(1, self.area.get_allocated_height()))

    def _content_size(self):
        return (self.pixbuf.get_width() * self.zoom,
                self.pixbuf.get_height() * self.zoom)

    def _apply_view(self, defer_bars=False):
        '''Clamp the pan offset, sync scrollbars and redraw.'''
        if self.pixbuf is not None:
            win = self._win_size()
            for a, c in enumerate(self._content_size()):
                if c <= win[a]:
                    self.offset[a] = (win[a] - c) / 2   # centered
                else:
                    self.offset[a] = min(0.0, max(win[a] - c, self.offset[a]))
        if defer_bars:
            GLib.idle_add(self._update_bars)
        else:
            self._update_bars()
        self.area.queue_draw()

    def _update_bars(self):
        self._updating_bars = True
        try:
            if self.pixbuf is None:
                self.hbar.hide()
                self.vbar.hide()
                return False
            w, h = self._win_size()
            cw, ch = self._content_size()
            need_h, need_v = cw > w + 0.5, ch > h + 0.5
            for bar, adj, need, page, content, off in (
                    (self.hbar, self.hadj, need_h, w, cw, self.offset[0]),
                    (self.vbar, self.vadj, need_v, h, ch, self.offset[1])):
                if need:
                    adj.configure(-off, 0, content, page * 0.1, page * 0.9, page)
                    bar.show()
                else:
                    bar.hide()
            # keep the horizontal bar clear of the vertical one
            self.hbar.set_margin_end(
                self.vbar.get_preferred_width()[1] if need_v else 0)
        finally:
            self._updating_bars = False
        return False

    def _on_hadj(self, adj):
        if not self._updating_bars:
            self.offset[0] = -adj.get_value()
            self._fit_mode = False
            self.area.queue_draw()

    def _on_vadj(self, adj):
        if not self._updating_bars:
            self.offset[1] = -adj.get_value()
            self._fit_mode = False
            self.area.queue_draw()

    @staticmethod
    def _make_surface(pixbuf):
        # Convert once to a cairo surface so drawing is cheap.
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32,
                                  pixbuf.get_width(), pixbuf.get_height())
        cr = cairo.Context(surf)
        Gdk.cairo_set_source_pixbuf(cr, pixbuf, 0, 0)
        cr.paint()
        return surf

    def _on_size_allocate(self, widget, alloc):
        if self._fit_mode:
            self.fit()
        else:
            self._apply_view(defer_bars=True)

    def _on_draw(self, widget, cr):
        w, h = self._win_size()
        cr.set_source_rgb(0.15, 0.15, 0.15)
        cr.paint()
        if self._surface is None:
            return False
        cr.translate(*self.offset)
        cr.scale(self.zoom, self.zoom)
        cr.set_source_surface(self._surface, 0, 0)
        pat = cr.get_source()
        pat.set_filter(cairo.FILTER_NEAREST if self.zoom >= 1.0
                       else cairo.FILTER_BILINEAR if self._live
                       else cairo.FILTER_BEST)
        # EXTEND_NONE avoids smeared edges when zoomed in.
        pat.set_extend(cairo.EXTEND_NONE)
        cr.rectangle(0, 0, self._surface.get_width(), self._surface.get_height())
        cr.fill()
        return False

    def _on_scroll(self, widget, ev):
        self.area.grab_focus()
        if ev.direction == Gdk.ScrollDirection.UP:
            f = ZOOM_STEP
        elif ev.direction == Gdk.ScrollDirection.DOWN:
            f = 1 / ZOOM_STEP
        elif ev.direction == Gdk.ScrollDirection.SMOOTH:
            if ev.delta_y == 0:
                return False
            f = ZOOM_STEP ** (-ev.delta_y)
        else:
            return False
        self.set_zoom(self.zoom * f, ev.x, ev.y)
        return True

    def _on_button_press(self, widget, ev):
        self.area.grab_focus()
        if ev.button in (1, 2):
            self._drag = (ev.x, ev.y, self.offset[0], self.offset[1])
            self.area.get_window().set_cursor(
                Gdk.Cursor.new_from_name(self.get_display(), 'grabbing'))
            return True
        if ev.button == 3:
            self._zdrag = (ev.x, ev.y, self.zoom, list(self.offset))
            self.area.get_window().set_cursor(
                Gdk.Cursor.new_from_name(self.get_display(), 'zoom-in'))
            return True
        return False

    def _on_button_release(self, widget, ev):
        if self._drag is not None:
            self._drag = None
            self.area.get_window().set_cursor(None)
            return True
        if ev.button == 3 and self._zdrag is not None:
            self._zdrag = None
            self.area.get_window().set_cursor(None)
            return True
        return False

    def _on_motion(self, widget, ev):
        if self._drag is not None:
            x0, y0, ox, oy = self._drag
            self.offset = [ox + ev.x - x0, oy + ev.y - y0]
            self._fit_mode = False
            self._apply_view()
        if self._zdrag is not None:
            x0, y0, zoom0, off0 = self._zdrag
            # Always compute from the state at button press so clamping
            # can't make the anchor point drift.
            self.zoom = zoom0
            self.offset = list(off0)
            self.set_zoom(zoom0 * 2 ** ((y0 - ev.y) / ZOOM_DRAG_PIXELS), x0, y0)
        self.last_pos = (ev.x, ev.y)
        if self.pixbuf is not None:
            x, y = self.screen_to_image(ev.x, ev.y)
            if not (0 <= x < self.pixbuf.get_width()
                    and 0 <= y < self.pixbuf.get_height()):
                x = y = -1.0
            self.emit('pointer-moved', x, y)
        return False

    def _on_key(self, widget, ev):
        k = Gdk.keyval_name(ev.keyval)
        if k == 'f':
            self.fit()
        elif k == '1':
            self.set_zoom(1.0)
        elif k in ('plus', 'equal', 'KP_Add'):
            self.set_zoom(self.zoom * ZOOM_STEP)
        elif k in ('minus', 'KP_Subtract'):
            self.set_zoom(self.zoom / ZOOM_STEP)
        else:
            return False
        return True


if __name__ == '__main__':
    import sys
    import glob
    fname = sys.argv[1] if len(sys.argv) > 1 else (
        sorted(glob.glob('preview_*.jpg')) + glob.glob('frame*.png')
        + glob.glob('*.jpg'))[0]

    win = Gtk.Window(title='ScrollableImage: ' + fname)
    win.set_default_size(900, 700)
    win.connect('destroy', Gtk.main_quit)
    box = Gtk.VBox()
    win.add(box)
    img = ScrollableImage.new_from_file(fname)
    box.pack_start(img, True, True, 0)
    status = Gtk.Label(label='wheel: zoom, drag: pan, f: fit, 1: 100%',
                       xalign=0)
    box.pack_start(status, False, False, 2)
    state = {'zoom': img.zoom, 'pos': ''}

    def update():
        status.set_text('zoom %.0f%%  %s' % (state['zoom'] * 100, state['pos']))

    def on_move(w, x, y):
        if x < 0:
            state['pos'] = ''
        else:
            p = img.pixel_at(*img.last_pos)
            state['pos'] = '(%d, %d) %s' % (x, y, p[2] if p else '')
        update()

    def on_zoom(w, z):
        state['zoom'] = z
        update()

    img.connect('pointer-moved', on_move)
    img.connect('zoom-changed', on_zoom)
    win.show_all()
    Gtk.main()
