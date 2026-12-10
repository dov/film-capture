#!/usr/bin/env python3
######################################################################
#  The menu bar (File, Edit, Help) and the toolbar of the main window.
#
#  They only call the same methods of the application as the keyboard
#  does. The check items and toggle buttons follow the application's
#  state (see Controls.sync), whichever way it was changed.
#
#  Keyboard focus stays in the main window: the toolbar buttons cannot
#  take it, so that Space, the arrows etc. keep working after a click.
######################################################################

import gi
gi.require_version('Gtk', '3.0')
from gi.repository import Gtk


def _item(cls, label, hint, callback):
    '''A menu item with the mnemonic label on the left and the keyboard
    shortcut, dimmed, on the right.'''
    item = cls()
    box = Gtk.Box(spacing=24)
    lab = Gtk.Label(label=label, use_underline=True, xalign=0)
    box.pack_start(lab, True, True, 0)
    if hint:
        h = Gtk.Label(label=hint, xalign=1)
        h.get_style_context().add_class('dim-label')
        box.pack_end(h, False, False, 0)
    item.add(box)
    if callback:
        item.connect('activate', lambda i: callback())
    return item


class Controls:
    def __init__(self, app):
        self.app = app
        self.checks = {}        # state name -> [widgets showing it]
        self.needs_camera = []  # widgets that make no sense with --hdmi
        self.menubar = self.build_menubar()
        self.toolbar = self.build_toolbar()

    # -- menu bar -------------------------------------------------------
    def menu(self, title, entries):
        header = Gtk.MenuItem.new_with_mnemonic(title)
        menu = Gtk.Menu()
        for e in entries:
            if e is None:
                menu.append(Gtk.SeparatorMenuItem())
                continue
            label, hint, callback, *rest = e
            state = rest[0] if rest else None
            if state:
                item = _item(Gtk.CheckMenuItem, label, hint, None)
                item.connect('toggled', lambda i, s=state: self.toggled(s, i))
                self.checks.setdefault(state, []).append(item)
            else:
                item = _item(Gtk.MenuItem, label, hint, callback)
            if label.startswith(self.CAMERA_ONLY):
                self.needs_camera.append(item)
            menu.append(item)
        header.set_submenu(menu)
        return header

    CAMERA_ONLY = ('_Magnif', 'Exposure', 'Aperture', 'ISO')

    def build_menubar(self):
        a = self.app
        bar = Gtk.MenuBar()
        bar.append(self.menu('_File', [
            ('Film _directories (open, new)...', 'd', a.show_directories),
            ('Film _info...', 'i', a.show_film_info),
            None,
            ('_Save frame as PNG', 'Space', a.save_frame_to_disk),
            None,
            ('_Quit', 'Esc', a.quit),
        ]))
        bar.append(self.menu('_Edit', [
            ('_Capture', 'c', a.capture_frame),
            ('_Focus', 'F', a.autofocus_frame),
            ('Autofocus _before every capture', 'a', None, 'autofocus'),
            None,
            ('_Negative', 'n', None, 'negative'),
            ('_Rotate', 'r', a.rotate),
            ('_Histogram', 'h', None, 'histogram'),
            ('_Magnified live view (x5)', 'm', None, 'magnified'),
            ('Exposure compensation _up', '+', lambda: a.change_exposure(+1)),
            ('Exposure compensation _down', '-', lambda: a.change_exposure(-1)),
            ('Aperture: stop do_wn (higher f-number)', 'p', lambda: a.change_aperture(+1)),
            ('Aperture: open _up', 'P', lambda: a.change_aperture(-1)),
            ('ISO: next _higher (Auto, 100, 125, ...)', 'o', lambda: a.change_iso(+1)),
            ('ISO: next _lower', 'O', lambda: a.change_iso(-1)),
            None,
            ('Reset capture _index to 1', '1', a.reset_index),
        ]))
        tools_menu = self.menu('_Tools', [
            ('Open directory in _darktable', 'D', a.open_directory_in_darktable),
        ])
        if a.tools:
            sub = Gtk.Menu()
            for tool in a.tools:
                it = Gtk.MenuItem.new_with_label(tool['name'])
                it.connect('activate', lambda i, t=tool: a.open_with(t))
                sub.append(it)
            head = Gtk.MenuItem.new_with_mnemonic('Open _last capture with')
            head.set_submenu(sub)
            tools_menu.get_submenu().append(head)
        bar.append(tools_menu)
        bar.append(self.menu('_Help', [
            ('_Keyboard shortcuts', 'F1', a.show_help),
            ('_Documentation', '', a.show_docs),
        ]))
        return bar

    # -- toolbar --------------------------------------------------------
    def icon(self, *names):
        theme = Gtk.IconTheme.get_default()
        for n in names:
            if theme.has_icon(n):
                return Gtk.Image.new_from_icon_name(n, Gtk.IconSize.SMALL_TOOLBAR)
        return None

    def build_toolbar(self):
        a = self.app
        bar = Gtk.Toolbar()
        bar.set_style(Gtk.ToolbarStyle.BOTH_HORIZ)
        bar.set_icon_size(Gtk.IconSize.SMALL_TOOLBAR)

        def add(button, tip, camera_only=False):
            button.set_tooltip_text(tip)
            button.set_is_important(True)       # keep the label in BOTH_HORIZ
            button.get_child().set_can_focus(False)
            bar.insert(button, -1)
            if camera_only:
                self.needs_camera.append(button)
            return button

        def push(label, tip, callback, icons=(), camera_only=False):
            b = Gtk.ToolButton.new(self.icon(*icons), label)
            b.connect('clicked', lambda x: callback())
            return add(b, tip, camera_only)

        def toggle(label, tip, state, icons=(), camera_only=False):
            b = Gtk.ToggleToolButton()
            b.set_label(label)
            img = self.icon(*icons)
            if img:
                b.set_icon_widget(img)
            b.connect('toggled', lambda x, s=state: self.toggled(s, x))
            self.checks.setdefault(state, []).append(b)
            return add(b, tip, camera_only)

        def sep():
            bar.insert(Gtk.SeparatorToolItem(), -1)

        push('Capture', 'Capture a photo (c)', a.capture_frame,
             ('camera-photo', 'camera-photo-symbolic'))
        push('Focus', 'Focus once (F)', a.autofocus_frame,
             ('view-fullscreen', 'zoom-fit-best'))
        toggle('Autofocus', 'Focus automatically before every capture (a)', 'autofocus')
        sep()
        toggle('Negative', 'Toggle negative / positive (n)', 'negative',
               ('edit-invert', 'image-x-generic'))
        push('Rotate', 'Rotate the image (r)', a.rotate,
             ('object-rotate-left', 'object-rotate-left-symbolic', 'view-refresh'))
        toggle('Magnify', 'Live view magnification x1 / x5 (m)', 'magnified',
               ('zoom-in', 'zoom-in-symbolic'), camera_only=True)
        toggle('Histogram', 'Show / hide the histogram (h)', 'histogram')
        push('EV -', 'Exposure compensation down (-)', lambda: a.change_exposure(-1),
             camera_only=True)
        push('EV +', 'Exposure compensation up (+)', lambda: a.change_exposure(+1),
             camera_only=True)
        push('f -', 'Open up the aperture (P)', lambda: a.change_aperture(-1),
             camera_only=True)
        push('f +', 'Stop down the aperture, higher f-number (p)',
             lambda: a.change_aperture(+1), camera_only=True)
        push('ISO -', 'Lower ISO (O)', lambda: a.change_iso(-1), camera_only=True)
        push('ISO +', 'Higher ISO (o); the list starts with Auto', lambda: a.change_iso(+1),
             camera_only=True)
        sep()
        push('darktable', 'Open the current directory in darktable (D)',
             a.open_directory_in_darktable, ('darktable',))
        push('Directories', 'Browse, create and pick the film directory (d)',
             a.show_directories, ('folder-open', 'folder', 'folder-symbolic'))
        push('Film info', 'Edit the info of this film directory (i)',
             a.show_film_info, ('document-properties', 'document-edit'))
        return bar

    # -- state ----------------------------------------------------------
    def state(self, name):
        a = self.app
        return {'autofocus': a.autofocus, 'negative': a.negative,
                'magnified': a.magnification > 1 and not a.hdmi,
                'histogram': a.histogram_on}[name]

    def toggled(self, name, widget):
        '''A check item or toggle button was clicked (or set by sync(), which
        then finds nothing to do).'''
        if widget.get_active() == self.state(name):
            return
        a = self.app
        {'autofocus': a.toggle_autofocus, 'negative': a.toggle_negative,
         'magnified': a.step_magnification, 'histogram': a.toggle_histogram}[name]()
        a.update_state()

    def sync(self):
        for name, widgets in self.checks.items():
            value = self.state(name)
            for w in widgets:
                if w.get_active() != value:
                    w.set_active(value)
        for w in self.needs_camera:
            w.set_sensitive(not self.app.hdmi)
