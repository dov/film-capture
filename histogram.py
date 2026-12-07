#!/usr/bin/env python3
######################################################################
#  A small histogram of the live view, for judging the exposure: red,
#  green and blue curves over the 256 levels (where they overlap the
#  color adds up to gray/white), a log or linear scale (click it to
#  change), and marks at the ends when many pixels are clipped.
#
#  It shows the frame as the camera sends it, not as it is displayed
#  (so not inverted, when negative mode is on): that is what the
#  exposure of the capture depends on.
######################################################################

import time

import numpy as np

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gtk, Gdk
import cairo

CLIP_LEVEL = 3          # levels at the ends that count as clipped (0..2, 253..255)
CLIP_WARN = 0.01        # fraction of the pixels that makes the end mark


def compute(frame):
    '''Histogram counts of an RGB uint8 array: (counts (3, 256), low, high),
    where low and high are the fractions of pixels with a channel clipped
    at the dark / bright end. Works on a subsample, which is plenty.'''
    h, w = frame.shape[:2]
    step = max(1, int(round((h * w / 40000) ** 0.5)))
    sub = frame[::step, ::step].reshape(-1, 3)
    counts = np.stack([np.bincount(sub[:, c], minlength=256) for c in range(3)])
    n = len(sub)
    low = float(np.mean((sub < CLIP_LEVEL).any(axis=1))) if n else 0.0
    high = float(np.mean((sub >= 256 - CLIP_LEVEL).any(axis=1))) if n else 0.0
    return counts, low, high


class Histogram(Gtk.DrawingArea):
    HEIGHT = 64
    WIDTH = 170
    MIN_INTERVAL = 0.12      # seconds between two histograms

    def __init__(self):
        super().__init__()
        self.counts = None
        self.low = self.high = 0.0
        self.log = True
        self.last = 0.0
        self.set_size_request(self.WIDTH, self.HEIGHT)
        self.set_valign(Gtk.Align.CENTER)
        self.set_tooltip_text('Histogram of the live view (red, green, blue).\n'
                              'Click to switch between log and linear scale.\n'
                              'A mark at an end means that pixels are clipped there.')
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.connect('draw', self.on_draw)
        self.connect('button-press-event', self.on_press)

    def due(self):
        '''True if it is time for another histogram (call before compute()).'''
        now = time.monotonic()
        if now - self.last < self.MIN_INTERVAL:
            return False
        self.last = now
        return True

    def set_counts(self, counts, low, high):
        self.counts, self.low, self.high = counts, low, high
        self.queue_draw()
        return False

    def on_press(self, widget, event):
        if event.button == 1:
            self.log = not self.log
            self.queue_draw()
        return True

    def on_draw(self, widget, cr):
        w, h = self.get_allocated_width(), self.get_allocated_height()
        cr.set_source_rgb(0.12, 0.12, 0.12)
        cr.rectangle(0, 0, w, h)
        cr.fill()
        if self.counts is not None:
            data = self.counts.astype(float)
            data = np.log1p(data) if self.log else data
            # Scale to the biggest value except the two end bins, which are
            # often huge (a black frame, a blown out light): they are clipped
            inner = data[:, 2:-2].max() if data[:, 2:-2].size else data.max()
            top = max(inner, 1e-9) if not self.log else max(data.max(), 1e-9)
            cr.set_operator(cairo.OPERATOR_ADD)
            for c, color in enumerate(((0.9, 0.15, 0.15), (0.15, 0.8, 0.15), (0.2, 0.3, 1.0))):
                cr.set_source_rgba(*color, 0.85)
                cr.move_to(0, h)
                for x in range(w):
                    lo = int(x * 256 / w)
                    hi = max(lo + 1, int((x + 1) * 256 / w))
                    v = data[c, lo:hi].max() / top
                    cr.line_to(x, h - min(v, 1.0) * (h - 4) - 1)
                cr.line_to(w, h)
                cr.close_path()
                cr.fill()
            cr.set_operator(cairo.OPERATOR_OVER)
            # Marks for clipping at either end
            if self.low > CLIP_WARN:
                cr.set_source_rgb(0.3, 0.5, 1.0)
                cr.move_to(1, 1)
                cr.line_to(10, 1)
                cr.line_to(1, 10)
                cr.fill()
            if self.high > CLIP_WARN:
                cr.set_source_rgb(1.0, 0.25, 0.2)
                cr.move_to(w - 1, 1)
                cr.line_to(w - 10, 1)
                cr.line_to(w - 1, 10)
                cr.fill()
        cr.set_source_rgb(0.5, 0.5, 0.5)
        cr.set_line_width(1)
        cr.rectangle(0.5, 0.5, w - 1, h - 1)
        cr.stroke()
        # Quarter lines
        cr.set_source_rgba(1, 1, 1, 0.12)
        for i in (1, 2, 3):
            cr.move_to(round(w * i / 4) + 0.5, 0)
            cr.line_to(round(w * i / 4) + 0.5, h)
        cr.stroke()
        return False
