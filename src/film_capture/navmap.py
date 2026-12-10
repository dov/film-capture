#!/usr/bin/env python3
######################################################################
#  A small navigation map for the magnified live view.
#
#  It shows a thumbnail of the whole picture (taken while the live view
#  was not magnified), and a rectangle for the part that the camera is
#  showing now. The rectangle can be dragged to move the magnified view.
#
#  Positions are the camera's: the top-left corner of the magnified
#  crop, in sensor pixels. The map is drawn the way the picture is
#  displayed, so it follows the rotation of the image (orientation k =
#  number of 90 degree counter clockwise turns, as in np.rot90).
######################################################################

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gtk, Gdk

from .camera import SENSOR_W, SENSOR_H, ZOOM_FACTOR, ZOOM_MAX_X, ZOOM_MAX_Y

CROP_W = SENSOR_W // ZOOM_FACTOR
CROP_H = SENSOR_H // ZOOM_FACTOR


def to_display(u, v, k):
    '''Camera normalized coordinates -> displayed picture, rotated by k.'''
    return [(u, v), (v, 1 - u), (1 - u, 1 - v), (1 - v, u)][k % 4]


def from_display(ud, vd, k):
    '''The inverse of to_display().'''
    return [(ud, vd), (1 - vd, ud), (1 - ud, 1 - vd), (vd, 1 - ud)][k % 4]


class NavMap(Gtk.DrawingArea):
    HEIGHT = 64          # pixels; the status bar is about half of that

    def __init__(self, on_move):
        '''on_move(x, y) is called while dragging, with the wanted top-left
        corner of the magnified view in sensor pixels (not clamped).'''
        super().__init__()
        self.on_move = on_move
        self.pos = (0, 0)
        self.orientation = 0
        self.thumb = None            # GdkPixbuf, already rotated for display
        self.grab = None             # offset of the pointer in the rectangle
        self.set_valign(Gtk.Align.CENTER)
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK |
                        Gdk.EventMask.BUTTON_RELEASE_MASK |
                        Gdk.EventMask.POINTER_MOTION_MASK |
                        Gdk.EventMask.BUTTON_MOTION_MASK)
        self.connect('draw', self.on_draw)
        self.connect('button-press-event', self.on_press)
        self.connect('motion-notify-event', self.on_motion)
        self.connect('button-release-event', self.on_release)
        self.resize()

    def resize(self):
        landscape = self.orientation % 2 == 0
        h = self.HEIGHT
        w = round(h * SENSOR_W / SENSOR_H) if landscape else round(h * SENSOR_H / SENSOR_W)
        self.set_size_request(w, h)

    def set_state(self, pos, orientation, thumb):
        '''pos: top-left of the view in sensor pixels. thumb: a pixbuf of the
        whole picture, rotated like the displayed image, or None.'''
        if orientation != self.orientation:
            self.orientation = orientation
            self.resize()
        self.pos = pos
        self.thumb = thumb
        self.queue_draw()

    # -- geometry -----------------------------------------------------
    def view_rect(self):
        '''The view rectangle in displayed normalized coordinates:
        (left, top, right, bottom).'''
        k = self.orientation
        u0, v0 = self.pos[0] / SENSOR_W, self.pos[1] / SENSOR_H
        u1, v1 = u0 + CROP_W / SENSOR_W, v0 + CROP_H / SENSOR_H
        a = to_display(u0, v0, k)
        b = to_display(u1, v1, k)
        return (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))

    def pointer_to_camera(self, x, y):
        '''Widget pixels -> camera normalized coordinates (clamped).'''
        w, h = self.get_allocated_width(), self.get_allocated_height()
        ud = min(1.0, max(0.0, x / max(w, 1)))
        vd = min(1.0, max(0.0, y / max(h, 1)))
        return from_display(ud, vd, self.orientation)

    def view_center_camera(self):
        return ((self.pos[0] + CROP_W / 2) / SENSOR_W,
                (self.pos[1] + CROP_H / 2) / SENSOR_H)

    # -- drawing ------------------------------------------------------
    def on_draw(self, widget, cr):
        w, h = self.get_allocated_width(), self.get_allocated_height()
        cr.set_source_rgb(0.12, 0.12, 0.12)
        cr.rectangle(0, 0, w, h)
        cr.fill()
        if self.thumb is not None:
            cr.save()
            cr.scale(w / self.thumb.get_width(), h / self.thumb.get_height())
            Gdk.cairo_set_source_pixbuf(cr, self.thumb, 0, 0)
            cr.paint()
            cr.restore()
        l, t, r, b = self.view_rect()
        l, t, r, b = l * w, t * h, r * w, b * h
        # Dim everything outside the view
        cr.set_source_rgba(0, 0, 0, 0.45)
        cr.set_fill_rule(1)              # even-odd
        cr.rectangle(0, 0, w, h)
        cr.rectangle(l, t, r - l, b - t)
        cr.fill()
        cr.set_source_rgb(1.0, 0.85, 0.1)
        cr.set_line_width(2)
        cr.rectangle(l + 1, t + 1, max(r - l - 2, 1), max(b - t - 2, 1))
        cr.stroke()
        cr.set_source_rgb(0.5, 0.5, 0.5)
        cr.set_line_width(1)
        cr.rectangle(0.5, 0.5, w - 1, h - 1)
        cr.stroke()
        return False

    # -- mouse --------------------------------------------------------
    def on_press(self, widget, event):
        if event.button != 1:
            return False
        w, h = self.get_allocated_width(), self.get_allocated_height()
        l, t, r, b = self.view_rect()
        inside = l * w <= event.x <= r * w and t * h <= event.y <= b * h
        u, v = self.pointer_to_camera(event.x, event.y)
        cu, cv = self.view_center_camera()
        # Inside the rectangle it is carried along; outside it jumps to
        # the pointer.
        self.grab = (u - cu, v - cv) if inside else (0.0, 0.0)
        self.move_to_pointer(event.x, event.y)
        return True

    def on_motion(self, widget, event):
        if self.grab is None:
            return False
        self.move_to_pointer(event.x, event.y)
        return True

    def on_release(self, widget, event):
        self.grab = None
        return True

    def move_to_pointer(self, x, y):
        u, v = self.pointer_to_camera(x, y)
        cu, cv = u - self.grab[0], v - self.grab[1]
        px = cu * SENSOR_W - CROP_W / 2
        py = cv * SENSOR_H - CROP_H / 2
        self.on_move(max(0, min(ZOOM_MAX_X, round(px))),
                     max(0, min(ZOOM_MAX_Y, round(py))))
