#!/usr/bin/env python3
######################################################################
#  A window with a captured image, where tags and a comment can be
#  edited. Tags are written comma separated. Previous / Next go to the
#  neighbours in the roll, in the same window.
######################################################################

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
gi.require_version('GdkPixbuf', '2.0')
from gi.repository import Gtk, Gdk, GdkPixbuf, GLib
from .scrollable_image import ScrollableImage

from . import xmpmeta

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
    def __init__(self, parent, key, provider, neighbor, on_save, on_close, on_switch):
        '''A window for the image `key` (its file name).
        provider(key) -> dict(title, render, orientation, tags, comment, size,
          position, render_developed, develop) for an image: render(k) gives the
          pixbuf of the embedded JPEG turned k quarter turns counter clockwise;
          size is (width, height) or None; position is (number, count) in the
          roll. develop(done) starts developing the image in the background
          and calls done(array, error_text) in the main loop;
          render_developed(array, k) gives its pixbuf. The provider may raise
          an exception, whose text is shown.
        neighbor(key, delta) -> the key of the previous (-1) or next (+1) image, or None.
        on_save(key, tags, comment) stores them; it may raise.
        on_switch(dialog, new_key) -> False if the window must stay where it is.
        on_close(key) is called when the window is gone.'''
        super().__init__()
        self.key = key
        self.provider = provider
        self.neighbor = neighbor
        self.on_save = on_save
        self.on_switch = on_switch
        self.loaded = ([], '')
        self.mode = 'embedded'       # or 'developed'
        self.developed = {}          # key -> array of the developed picture
        self.developing = None       # key that is being developed
        self.data = {}
        self.set_transient_for(parent)
        self.set_destroy_with_parent(True)
        self.set_border_width(10)

        # A ScrollableImage, so that the image can be zoomed and panned
        self.viewer = ScrollableImage()
        self.render = None
        self.size = None             # (width, height) of the image file, or None
        self.orientation = 0
        self.viewer.set_size_request(300, 200)
        self.set_default_size(WINDOW_W, WINDOW_H)

        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        side.set_size_request(PANEL_W, -1)
        side.set_margin_start(6)
        nav = Gtk.Box(spacing=6)
        self.prev_button = Gtk.Button.new_with_label('\u25c0 Previous')
        self.prev_button.set_tooltip_text('Previous image (Alt+Left, Page Up)')
        self.prev_button.connect('clicked', lambda b: self.go(-1))
        self.next_button = Gtk.Button.new_with_label('Next \u25b6')
        self.next_button.set_tooltip_text('Next image (Alt+Right, Page Down)')
        self.next_button.connect('clicked', lambda b: self.go(+1))
        self.position_label = Gtk.Label()
        self.position_label.get_style_context().add_class('dim-label')
        nav.pack_start(self.prev_button, False, False, 0)
        nav.pack_start(self.position_label, True, True, 0)
        nav.pack_start(self.next_button, False, False, 0)
        for b_ in (self.prev_button, self.next_button):
            b_.set_can_focus(False)       # keep the focus in the text fields
        side.pack_start(nav, False, False, 0)
        # Which picture to look at: the JPEG that the camera embeds in the
        # raw file, or the raw developed by darktable
        view_box = Gtk.Box(spacing=10)
        view_box.pack_start(Gtk.Label(label='Show'), False, False, 0)
        self.embedded_button = Gtk.RadioButton.new_with_label(None, 'Embedded JPEG')
        self.developed_button = Gtk.RadioButton.new_with_label_from_widget(
            self.embedded_button, 'Developed')
        self.developed_button.set_tooltip_text(
            'The raw file developed by darktable with its sidecar edits (takes a few seconds)')
        for b_ in (self.embedded_button, self.developed_button):
            b_.set_can_focus(False)
            view_box.pack_start(b_, False, False, 0)
            b_.connect('toggled', self.on_mode)
        side.pack_start(view_box, False, False, 0)
        self.view_label = Gtk.Label(xalign=0)
        self.view_label.get_style_context().add_class('dim-label')
        self.view_label.set_line_wrap(True)
        side.pack_start(self.view_label, False, False, 0)
        self.size_label = Gtk.Label(xalign=0)
        side.pack_start(self.size_label, False, False, 0)
        side.pack_start(self.heading('Tags (separated by commas)'), False, False, 6)
        self.tags_entry = Gtk.Entry()
        self.tags_entry.connect('activate', lambda e: self.comment_view.grab_focus())
        side.pack_start(self.tags_entry, False, False, 0)
        hint = Gtk.Label(xalign=0)
        hint.set_markup('<small>The tag <b>negative</b> marks a negative. Press <b>r</b> in the image\n(or edit the <b>rot90</b>/<b>rot180</b>/<b>rot270</b> tag) to rotate it.</small>')
        side.pack_start(hint, False, False, 0)
        side.pack_start(self.heading('Comment'), False, False, 6)
        self.comment_view = Gtk.TextView()
        self.comment_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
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
        self.connect('destroy', lambda w: on_close(self.key))
        self.show_all()
        if not self.show_image(key):
            GLib.idle_add(self.destroy)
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
        alt = event.state & Gdk.ModifierType.MOD1_MASK
        in_text = isinstance(self.get_focus(), (Gtk.Entry, Gtk.TextView))
        if (alt and event.keyval == Gdk.KEY_Left) or (
                not in_text and event.keyval == Gdk.KEY_Page_Up):
            self.go(-1)
            return True
        if (alt and event.keyval == Gdk.KEY_Right) or (
                not in_text and event.keyval == Gdk.KEY_Page_Down):
            self.go(+1)
            return True
        if event.keyval == Gdk.KEY_Escape:
            self.destroy()
            return True
        if ctrl and event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_s):
            self.save(None)
            return True
        return False

    def show_picture(self):
        '''Show the image in the selected way (the embedded JPEG while the
        developed one is not ready).'''
        arr = self.developed.get(self.key) if self.mode == 'developed' else None
        embedded = self.dims(self.data.get('embedded_size'))
        if arr is not None:
            self.viewer.set_pixbuf(self.data['render_developed'](arr, self.orientation),
                                  keep_view=True)
            h, w = arr.shape[:2]
            self.view_label.set_text(f'Developed by darktable: {self.dims((w, h))} '
                                     '(reduced for viewing)')
            return
        self.viewer.set_pixbuf(self.render(self.orientation), keep_view=True)
        if self.mode == 'developed':
            self.view_label.set_text('Developing... Meanwhile the embedded JPEG is shown'
                                     + (f': {embedded}' if embedded else ''))
            self.start_developing()
        else:
            self.view_label.set_text(f'Embedded JPEG: {embedded}' if embedded else '')

    def forget_developed(self, key):
        '''The developed picture of an image is out of date: make it again if it
        is the one that is shown.'''
        self.developed.pop(key, None)
        if self.key == key and self.mode == 'developed' and self.data:
            self.show_picture()

    def dims(self, size):
        '''"6000 \u00d7 4000 px" for a (width, height), as it is shown (swapped if
        the picture is turned a quarter); '' for None.'''
        if not size:
            return ''
        w, h = size if self.orientation % 2 == 0 else size[::-1]
        return f'{w} \u00d7 {h} px'

    def on_mode(self, button):
        if not button.get_active():
            return
        self.mode = 'developed' if button is self.developed_button else 'embedded'
        if self.data:
            self.show_picture()

    def start_developing(self):
        key = self.key
        if self.developing == key or key in self.developed:
            return
        self.developing = key

        def done(arr, error):
            if self.developing == key:
                self.developing = None
            if error:
                if self.key == key:
                    self.error.set_markup('<span foreground="#c00000">Could not develop: '
                                          + GLib.markup_escape_text(error) + '</span>')
                    self.view_label.set_text('')
                    self.embedded_button.set_active(True)
                return False
            self.developed[key] = arr
            if self.key == key and self.mode == 'developed':
                self.show_picture()
            elif self.mode == 'developed' and self.key not in self.developed:
                self.show_picture()      # the one that is shown now is next
            return False
        self.data['develop'](done)

    def show_size(self):
        if self.size:
            w, h = self.size if self.orientation % 2 == 0 else self.size[::-1]
            self.size_label.set_markup(f'<b>Size</b>  {w} \u00d7 {h} px')

    def rotate(self):
        '''One more quarter turn counter clockwise, also in the tags (which
        are only stored when saved).'''
        self.orientation = (self.orientation + 1) % 4
        self.show_picture()
        self.show_size()
        tags = xmpmeta.with_rotation(parse_tags(self.tags_entry.get_text()),
                                     self.orientation)
        self.tags_entry.set_text(', '.join(tags))

    def show_image(self, key):
        '''Show another image in this window. False (and a message) if it
        cannot be read.'''
        try:
            data = self.provider(key)
        except Exception as e:
            self.error.set_markup('<span foreground="#c00000">Could not open '
                                  + GLib.markup_escape_text(f"{key}: {e}") + '</span>')
            return False
        self.key = key
        self.data = data
        self.render = data['render']
        self.size = data.get('size')
        self.orientation = data['orientation'] % 4
        self.set_title(data['title'])
        self.show_picture()
        self.tags_entry.set_text(', '.join(data['tags']))
        self.comment_view.get_buffer().set_text(data['comment'])
        self.loaded = (parse_tags(', '.join(data['tags'])), data['comment'])
        self.error.set_text('')
        self.show_size()
        number, count = data.get('position', (0, 0))
        self.position_label.set_text(f'{number} of {count}' if count else '')
        self.prev_button.set_sensitive(self.neighbor(key, -1) is not None)
        self.next_button.set_sensitive(self.neighbor(key, +1) is not None)
        return True

    def current(self):
        buf = self.comment_view.get_buffer()
        return (parse_tags(self.tags_entry.get_text()),
                buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True))

    def go(self, delta):
        '''Previous (-1) or next (+1) image. Edits that are not saved are
        asked about first.'''
        new = self.neighbor(self.key, delta)
        if new is None:
            return
        if self.current() != self.loaded:
            ask = Gtk.MessageDialog(transient_for=self, modal=True,
                                    message_type=Gtk.MessageType.QUESTION,
                                    text='Save the changes to the tags and comment?')
            ask.add_button('Cancel', Gtk.ResponseType.CANCEL)
            ask.add_button('Discard', Gtk.ResponseType.REJECT)
            ask.add_button('Save', Gtk.ResponseType.OK).get_style_context().add_class('suggested-action')
            answer = ask.run()
            ask.destroy()
            if answer == Gtk.ResponseType.OK:
                if not self.store():
                    return
            elif answer != Gtk.ResponseType.REJECT:
                return
        if self.on_switch(self, new):
            self.show_image(new)

    def store(self):
        '''Save the tags and the comment. False if that failed.'''
        tags, comment = self.current()
        try:
            self.on_save(self.key, tags, comment)
        except Exception as e:
            self.error.set_markup('<span foreground="#c00000">Could not save: '
                                  + GLib.markup_escape_text(str(e)) + '</span>')
            return False
        self.loaded = (tags, comment)
        return True

    def save(self, button):
        if self.store():
            self.destroy()
