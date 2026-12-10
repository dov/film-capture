#!/usr/bin/env python3
######################################################################
#  A vertical roll of thumbnails of the images captured so far, with the
#  newest at the bottom. It scrolls to the newest image when one is added.
######################################################################

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('GdkPixbuf', '2.0')
from gi.repository import Gtk, Gdk, GdkPixbuf, GLib, Pango


class FilmRoll(Gtk.ScrolledWindow):
    THUMB = 150          # the larger side of a thumbnail, in pixels

    def __init__(self, on_open=None, on_menu=None):
        '''on_open(key) is called when an image is double clicked, and
        on_menu(key, event) when it is right clicked.'''
        super().__init__()
        self.on_open = on_open
        self.on_menu = on_menu
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.set_size_request(self.THUMB + 34, -1)
        self.set_can_focus(False)          # keys belong to the main window
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.box.set_border_width(8)
        self.box.set_valign(Gtk.Align.START)
        self.add(self.box)
        self.items = {}                    # key -> its Gtk.EventBox
        self.count = 0

    def fill_item(self, item, pixbuf, caption, tooltip, badge):
        '''(Re)build the contents of an item.'''
        for child in item.get_children():
            item.remove(child)
        w, h = pixbuf.get_width(), pixbuf.get_height()
        scale = self.THUMB / max(w, h)
        thumb = pixbuf.scale_simple(max(1, round(w * scale)), max(1, round(h * scale)),
                                    GdkPixbuf.InterpType.BILINEAR)
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        frame = Gtk.Frame()
        frame.set_shadow_type(Gtk.ShadowType.IN)
        frame.set_halign(Gtk.Align.CENTER)
        frame.add(Gtk.Image.new_from_pixbuf(thumb))
        label = Gtk.Label()
        label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        label.set_markup(f"<small>{GLib.markup_escape_text(caption)}</small>")
        col.pack_start(frame, False, False, 0)
        col.pack_start(label, False, False, 0)
        if badge:
            tag = Gtk.Label()
            tag.set_markup(f'<small><b><span foreground="#c85a00">'
                           f'{GLib.markup_escape_text(badge)}</span></b></small>')
            col.pack_start(tag, False, False, 0)
        item.add(col)
        item.set_tooltip_text(tooltip or None)
        item.show_all()

    def add_image(self, key, pixbuf, caption, tooltip=None, badge=None, position=None):
        '''Append a thumbnail of pixbuf, with a caption below it, and an
        optional badge (e.g. "NEGATIVE") in a color below that. key
        identifies the image in update_image() and on_open(). With position
        the image is inserted there instead of at the end.'''
        item = Gtk.EventBox()
        item.connect('button-press-event', self.on_press, key)
        self.fill_item(item, pixbuf, caption, tooltip, badge)
        self.items[key] = item
        self.box.pack_start(item, False, False, 0)
        if position is not None:
            self.box.reorder_child(item, position)
        item.show()
        self.count += 1
        # Scroll to the new image, once the box has its new size
        GLib.timeout_add(60, self.scroll_to_end)

    def clear(self):
        '''Remove all images.'''
        for item in self.box.get_children():
            self.box.remove(item)
        self.items = {}
        self.count = 0

    def update_image(self, key, pixbuf, caption, tooltip=None, badge=None):
        item = self.items.get(key)
        if item is not None:
            self.fill_item(item, pixbuf, caption, tooltip, badge)

    def on_press(self, item, event, key):
        if event.type == Gdk.EventType._2BUTTON_PRESS and self.on_open:
            self.on_open(key)
            return True
        if event.type == Gdk.EventType.BUTTON_PRESS and event.button == 3 and self.on_menu:
            self.on_menu(key, event)
            return True
        return False

    def remove_image(self, key):
        item = self.items.pop(key, None)
        if item is not None:
            self.box.remove(item)
            self.count -= 1

    def keys(self):
        '''The keys of all images, from the top.'''
        names = {id(v): k for k, v in self.items.items()}
        return [names[id(c)] for c in self.box.get_children() if id(c) in names]

    def last_key(self):
        '''The key of the newest (bottom) image, or None.'''
        names = {id(v): k for k, v in self.items.items()}
        children = self.box.get_children()
        return names.get(id(children[-1])) if children else None

    def scroll_to_end(self):
        adj = self.get_vadjustment()
        adj.set_value(adj.get_upper() - adj.get_page_size())
        return False
