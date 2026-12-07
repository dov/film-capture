#!/usr/bin/env python3
######################################################################
#  A window with a captured image, where tags and a comment can be
#  edited. Tags are written comma separated.
######################################################################

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
gi.require_version('GdkPixbuf', '2.0')
gi.require_version('Giv', '1.0')    # GI_TYPELIB_PATH is set by film-capture.py
from gi.repository import Gtk, Gdk, GdkPixbuf, GLib, Giv

import xmpmeta

WINDOW_W, WINDOW_H = 1200, 720   # first size of the window
PANEL_W = 340                    # width of the info panel


def parse_tags(text):
    '''"a, b,,a" -> ["a", "b"]. (A tag cannot contain a comma.)'''
    tags = []
    for t in text.split(','):
        t = t.strip()
        if t and t not in tags:
            tags.append(t)
    return tags


class ImageDialog(Gtk.Window):
    def __init__(self, parent, title, render, orientation, tags, comment, on_save, on_close):
        '''render(k) gives the pixbuf of the image rotated k quarter turns
        counter clockwise; orientation is the start value. on_save(tags, comment) stores them; it may raise an exception, whose
        text is shown. on_close() is called when the window is gone.'''
        super().__init__(title=title)
        self.on_save = on_save
        self.set_transient_for(parent)
        self.set_destroy_with_parent(True)
        self.set_border_width(10)

        # A giv viewer, so that the image can be zoomed and panned
        self.viewer = Giv.ImageViewer()
        self.render = render
        self.orientation = orientation % 4
        self.viewer.set_image(render(self.orientation))
        self.viewer.set_size_request(300, 200)
        self.set_default_size(WINDOW_W, WINDOW_H)

        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        side.set_size_request(PANEL_W, -1)
        side.set_margin_start(6)
        side.pack_start(self.heading('Tags (separated by commas)'), False, False, 0)
        self.tags_entry = Gtk.Entry()
        self.tags_entry.set_text(', '.join(tags))
        self.tags_entry.connect('activate', lambda e: self.comment_view.grab_focus())
        side.pack_start(self.tags_entry, False, False, 0)
        hint = Gtk.Label(xalign=0)
        hint.set_markup('<small>The tag <b>negative</b> marks a negative. Press <b>r</b> in the image\n(or edit the <b>rot90</b>/<b>rot180</b>/<b>rot270</b> tag) to rotate it.</small>')
        side.pack_start(hint, False, False, 0)
        side.pack_start(self.heading('Comment'), False, False, 6)
        self.comment_view = Gtk.TextView()
        self.comment_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.comment_view.get_buffer().set_text(comment)
        scroller = Gtk.ScrolledWindow()
        scroller.set_shadow_type(Gtk.ShadowType.IN)
        scroller.set_min_content_height(160)
        scroller.add(self.comment_view)
        side.pack_start(scroller, True, True, 0)
        self.error = Gtk.Label(xalign=0)
        self.error.set_line_wrap(True)
        side.pack_start(self.error, False, False, 0)
        buttons = Gtk.Box(spacing=6)
        buttons.set_halign(Gtk.Align.END)
        cancel = Gtk.Button.new_with_label('Cancel')
        cancel.connect('clicked', lambda b: self.destroy())
        save = Gtk.Button.new_with_label('Save')
        save.get_style_context().add_class('suggested-action')
        save.connect('clicked', self.save)
        buttons.pack_start(cancel, False, False, 0)
        buttons.pack_start(save, False, False, 0)
        side.pack_end(buttons, False, False, 0)
        hint2 = Gtk.Label(xalign=0)
        hint2.set_markup('<small>Saved in the .xmp sidecar file next to the image.</small>')
        side.pack_end(hint2, False, False, 4)

        # The divider can be dragged. The panel keeps its size when the
        # window is resized; only the image gets the difference.
        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        paned.pack1(self.viewer, True, False)
        paned.pack2(side, False, False)
        self.add(paned)
        self.connect('map-event', lambda w, e: paned.set_position(
            max(300, self.get_allocated_width() - PANEL_W - 30)) or False)
        self.connect('key-press-event', self.on_key)
        self.connect('destroy', lambda w: on_close())
        self.show_all()
        self.tags_entry.grab_focus()

    @staticmethod
    def heading(text):
        label = Gtk.Label(xalign=0)
        label.set_markup(f'<b>{text}</b>')
        return label

    def on_key(self, widget, event):
        ctrl = event.state & Gdk.ModifierType.CONTROL_MASK
        if event.keyval == Gdk.KEY_r and not ctrl and not isinstance(
                self.get_focus(), (Gtk.Entry, Gtk.TextView)):
            self.rotate()
            return True
        if event.keyval == Gdk.KEY_Escape:
            self.destroy()
            return True
        if ctrl and event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_s):
            self.save(None)
            return True
        return False

    def rotate(self):
        '''One more quarter turn counter clockwise, also in the tags (which
        are only stored when saved).'''
        self.orientation = (self.orientation + 1) % 4
        self.viewer.set_image(self.render(self.orientation))
        tags = xmpmeta.with_rotation(parse_tags(self.tags_entry.get_text()),
                                     self.orientation)
        self.tags_entry.set_text(', '.join(tags))

    def save(self, button):
        buf = self.comment_view.get_buffer()
        comment = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
        try:
            self.on_save(parse_tags(self.tags_entry.get_text()), comment)
        except Exception as e:
            self.error.set_markup('<span foreground="#c00000">Could not save: '
                                  + GLib.markup_escape_text(str(e)) + '</span>')
            return
        self.destroy()
