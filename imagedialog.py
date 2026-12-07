#!/usr/bin/env python3
######################################################################
#  A window with a captured image, where tags and a comment can be
#  edited. Tags are written comma separated.
######################################################################

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
gi.require_version('GdkPixbuf', '2.0')
from gi.repository import Gtk, Gdk, GdkPixbuf, GLib

MAX_W, MAX_H = 820, 560     # largest size of the image in the window


def parse_tags(text):
    '''"a, b,,a" -> ["a", "b"]. (A tag cannot contain a comma.)'''
    tags = []
    for t in text.split(','):
        t = t.strip()
        if t and t not in tags:
            tags.append(t)
    return tags


class ImageDialog(Gtk.Window):
    def __init__(self, parent, title, pixbuf, tags, comment, on_save, on_close):
        '''on_save(tags, comment) stores them; it may raise an exception, whose
        text is shown. on_close() is called when the window is gone.'''
        super().__init__(title=title)
        self.on_save = on_save
        self.set_transient_for(parent)
        self.set_destroy_with_parent(True)
        self.set_border_width(10)

        w, h = pixbuf.get_width(), pixbuf.get_height()
        scale = min(MAX_W / w, MAX_H / h, 1.0)
        shown = pixbuf.scale_simple(max(1, round(w * scale)), max(1, round(h * scale)),
                                    GdkPixbuf.InterpType.BILINEAR)
        image = Gtk.Image.new_from_pixbuf(shown)
        image.set_valign(Gtk.Align.START)

        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        side.set_size_request(320, -1)
        side.pack_start(self.heading('Tags (separated by commas)'), False, False, 0)
        self.tags_entry = Gtk.Entry()
        self.tags_entry.set_text(', '.join(tags))
        self.tags_entry.connect('activate', lambda e: self.comment_view.grab_focus())
        side.pack_start(self.tags_entry, False, False, 0)
        hint = Gtk.Label(xalign=0)
        hint.set_markup('<small>The tag <b>negative</b> marks a negative.</small>')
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

        box = Gtk.Box(spacing=12)
        box.pack_start(image, False, False, 0)
        box.pack_start(side, True, True, 0)
        self.add(box)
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
        if event.keyval == Gdk.KEY_Escape:
            self.destroy()
            return True
        if ctrl and event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_s):
            self.save(None)
            return True
        return False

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
