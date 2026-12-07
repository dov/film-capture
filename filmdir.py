#!/usr/bin/env python3
######################################################################
#  Film directories: one directory per set of negative strips (or
#  slides), with a few facts about the film in a film.json file in it.
#
#  FilmInfoDialog edits those facts. DirectoryDialog browses and creates
#  directories, and picks the one that captures go to.
######################################################################

import json
import os

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gtk, Gdk, GLib

FILM_FILE = 'film.json'
CAPTURE_EXTENSIONS = ('.cr3', '.cr2', '.jpg', '.jpeg')

# (key, label, hint)
FIELDS = [
    ('title', 'Title', 'e.g. Greece summer 1985'),
    ('film', 'Film stock', 'e.g. Kodak Gold 200'),
    ('format', 'Format', None),
    ('date', 'Date shot', 'e.g. 1985-07, or "summer 1985"'),
    ('source', 'Owner / source', 'who it belongs to, which box or album'),
]
FORMATS = ['35 mm negative strips', '35 mm slides', '120', '110', '126',
           '4x5', 'Other']


STATE_FILE = os.path.join(os.path.expanduser('~'), '.config', 'film-capture', 'state.json')


def load_last_directory():
    '''The directory that was in use when the program was last used, if it
    still exists.'''
    try:
        with open(STATE_FILE, encoding='utf-8') as f:
            path = json.load(f).get('last_directory')
    except (OSError, ValueError, AttributeError):
        return None
    return path if isinstance(path, str) and os.path.isdir(path) else None


def save_last_directory(path):
    try:
        try:
            with open(STATE_FILE, encoding='utf-8') as f:
                state = json.load(f)
            if not isinstance(state, dict):
                state = {}
        except (OSError, ValueError):
            state = {}
        state['last_directory'] = os.path.abspath(path)
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        with open(STATE_FILE + '.tmp', 'w', encoding='utf-8') as f:
            json.dump(state, f, indent=2)
        os.replace(STATE_FILE + '.tmp', STATE_FILE)
    except OSError:
        pass                    # not important enough to complain about


def read_info(directory):
    '''The film.json of a directory as a dict ({} if there is none).'''
    try:
        with open(os.path.join(directory, FILM_FILE), encoding='utf-8') as f:
            info = json.load(f)
        return info if isinstance(info, dict) else {}
    except (OSError, ValueError):
        return {}


def write_info(directory, info):
    '''Write film.json, keeping keys that this program does not know.'''
    old = read_info(directory)
    old.update({k: v for k, v in info.items()})
    path = os.path.join(directory, FILM_FILE)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(old, f, indent=2, ensure_ascii=False)
        f.write('\n')
    os.replace(tmp, path)


def count_images(directory):
    try:
        return sum(1 for n in os.listdir(directory)
                   if n.startswith('capture_') and
                   os.path.splitext(n)[1].lower() in CAPTURE_EXTENSIONS)
    except OSError:
        return 0


def subdirectories(directory):
    '''Names of the visible subdirectories, sorted.'''
    try:
        names = [n for n in os.listdir(directory)
                 if not n.startswith('.') and n != '__pycache__'
                 and os.path.isdir(os.path.join(directory, n))]
    except OSError:
        return []
    return sorted(names, key=str.lower)


def valid_name(name):
    '''A message about what is wrong with a new directory name, or None.'''
    if not name.strip():
        return 'Give the directory a name'
    if '/' in name or name in ('.', '..') or name.startswith('.'):
        return 'The name cannot contain "/" or start with "."'
    return None


class FilmInfoDialog(Gtk.Window):
    def __init__(self, parent, directory, on_save, on_close):
        '''Edit the film.json of directory. on_save(info) stores it (it may
        raise, and the text is shown); on_close() when the window is gone.'''
        super().__init__(title='Film info')
        self.on_save = on_save
        self.set_transient_for(parent)
        self.set_destroy_with_parent(True)
        self.set_border_width(12)
        self.set_default_size(520, -1)
        info = read_info(directory)

        grid = Gtk.Grid(column_spacing=10, row_spacing=8)
        head = Gtk.Label(xalign=0)
        head.set_markup('<b>' + GLib.markup_escape_text(os.path.abspath(directory)) + '</b>')
        head.set_ellipsize(3)
        grid.attach(head, 0, 0, 2, 1)
        self.widgets = {}
        for i, (key, label, hint) in enumerate(FIELDS, start=1):
            lab = Gtk.Label(label=label, xalign=1)
            grid.attach(lab, 0, i, 1, 1)
            if key == 'format':
                w = Gtk.ComboBoxText.new_with_entry()
                for f in FORMATS:
                    w.append_text(f)
                entry = w.get_child()
                entry.set_text(info.get(key, ''))
                self.widgets[key] = entry
            else:
                w = Gtk.Entry()
                w.set_text(str(info.get(key, '')))
                if hint:
                    w.set_placeholder_text(hint)
                w.connect('activate', lambda e: self.notes.grab_focus())
                self.widgets[key] = w
            w.set_hexpand(True)
            grid.attach(w, 1, i, 1, 1)
        n = len(FIELDS) + 1
        grid.attach(Gtk.Label(label='Notes', xalign=1, yalign=0), 0, n, 1, 1)
        self.notes = Gtk.TextView()
        self.notes.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.notes.get_buffer().set_text(str(info.get('notes', '')))
        scroller = Gtk.ScrolledWindow()
        scroller.set_shadow_type(Gtk.ShadowType.IN)
        scroller.set_min_content_height(140)
        scroller.set_vexpand(True)
        scroller.add(self.notes)
        grid.attach(scroller, 1, n, 1, 1)
        self.error = Gtk.Label(xalign=0)
        self.error.set_line_wrap(True)
        grid.attach(self.error, 0, n + 1, 2, 1)
        buttons = Gtk.Box(spacing=6)
        buttons.set_halign(Gtk.Align.END)
        cancel = Gtk.Button.new_with_label('Cancel')
        cancel.connect('clicked', lambda b: self.destroy())
        save = Gtk.Button.new_with_label('Save')
        save.get_style_context().add_class('suggested-action')
        save.connect('clicked', self.save)
        buttons.pack_start(cancel, False, False, 0)
        buttons.pack_start(save, False, False, 0)
        grid.attach(buttons, 0, n + 2, 2, 1)
        hint = Gtk.Label(xalign=0)
        hint.set_markup(f'<small>Saved as {FILM_FILE} in the directory. Ctrl+Enter saves.</small>')
        grid.attach(hint, 0, n + 3, 2, 1)
        self.add(grid)
        self.connect('key-press-event', self.on_key)
        self.connect('destroy', lambda w: on_close())
        self.show_all()
        self.widgets['title'].grab_focus()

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
        buf = self.notes.get_buffer()
        info = {k: w.get_text().strip() for k, w in self.widgets.items()}
        info['notes'] = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True).strip()
        try:
            self.on_save(info)
        except Exception as e:
            self.error.set_markup('<span foreground="#c00000">Could not save: '
                                  + GLib.markup_escape_text(str(e)) + '</span>')
            return
        self.destroy()


class DirectoryDialog(Gtk.Window):
    COL_NAME, COL_IMAGES, COL_TITLE, COL_PATH = range(4)

    def __init__(self, parent, start, on_choose, on_close):
        '''A tree of the directories, from "/", opened at directory start.
        on_choose(path, new) is called when a directory is picked ("Use this
        directory"), or created inside the selected one ("Create and use");
        it returns an error text if the directory cannot be used now (the
        dialog then stays). on_close() when the window is gone.'''
        super().__init__(title='Film directories')
        self.on_choose = on_choose
        self.set_transient_for(parent)
        self.set_destroy_with_parent(True)
        self.set_border_width(10)
        self.set_default_size(780, 520)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.path_label = Gtk.Label(xalign=0)
        self.path_label.set_ellipsize(1)          # start
        box.pack_start(self.path_label, False, False, 0)

        self.store = Gtk.TreeStore(str, str, str, str)
        self.view = Gtk.TreeView(model=self.store)
        # The folder icon and the name in one column
        col = Gtk.TreeViewColumn('Directory')
        icon = Gtk.CellRendererPixbuf()
        icon.set_property('icon-name', 'folder')
        col.pack_start(icon, False)
        text = Gtk.CellRendererText()
        col.pack_start(text, True)
        col.add_attribute(text, 'text', self.COL_NAME)
        col.set_resizable(True)
        col.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        col.set_fixed_width(380)
        self.view.append_column(col)
        for title, i in (('Images', self.COL_IMAGES), ('Film', self.COL_TITLE)):
            c = Gtk.TreeViewColumn(title, Gtk.CellRendererText(), text=i)
            c.set_resizable(True)
            self.view.append_column(c)
        self.view.set_expander_column(col)
        self.view.set_enable_search(True)
        self.view.set_search_column(self.COL_NAME)
        self.view.connect('test-expand-row', self.on_test_expand)
        self.view.connect('row-activated', self.on_row_activated)
        self.view.get_selection().connect('changed', self.on_selection)
        scroller = Gtk.ScrolledWindow()
        scroller.set_shadow_type(Gtk.ShadowType.IN)
        scroller.add(self.view)
        box.pack_start(scroller, True, True, 0)

        hint = Gtk.Label(xalign=0)
        hint.set_markup('<small>Select a directory, or create a new one inside it. '
                        'Enter or double click opens and closes a branch.</small>')
        box.pack_start(hint, False, False, 0)

        new_box = Gtk.Box(spacing=6)
        self.name_entry = Gtk.Entry()
        self.name_entry.set_placeholder_text('Name of a new film directory inside the selected one')
        self.name_entry.set_hexpand(True)
        self.name_entry.connect('activate', self.on_new)
        new_button = Gtk.Button.new_with_label('Create and use')
        new_button.connect('clicked', self.on_new)
        new_box.pack_start(self.name_entry, True, True, 0)
        new_box.pack_start(new_button, False, False, 0)
        box.pack_start(new_box, False, False, 0)

        self.error = Gtk.Label(xalign=0)
        self.error.set_line_wrap(True)
        box.pack_start(self.error, False, False, 0)

        buttons = Gtk.Box(spacing=6)
        buttons.set_halign(Gtk.Align.END)
        cancel = Gtk.Button.new_with_label('Cancel')
        cancel.connect('clicked', lambda b: self.destroy())
        use = Gtk.Button.new_with_label('Use this directory')
        use.get_style_context().add_class('suggested-action')
        use.connect('clicked', lambda b: self.choose(self.selected(), False))
        buttons.pack_start(cancel, False, False, 0)
        buttons.pack_start(use, False, False, 0)
        box.pack_start(buttons, False, False, 0)

        self.add(box)
        self.connect('key-press-event', self.on_key)
        self.connect('destroy', lambda w: on_close())
        root = self.add_directory(None, '/')
        self.show_all()
        self.open_path(os.path.abspath(start))
        self.view.grab_focus()

    # -- the tree -------------------------------------------------------
    def add_directory(self, parent, path):
        '''A row for path. Its children are read when it is opened; until
        then it has an empty placeholder child, which makes it expandable.'''
        n = count_images(path)
        name = os.path.basename(path) or '/'
        title = str(read_info(path).get('title', ''))
        it = self.store.append(parent, [name, str(n) if n else '', title, path])
        self.store.append(it, ['', '', '', ''])
        return it

    def on_test_expand(self, view, it, tree_path):
        first = self.store.iter_children(it)
        if first is not None and self.store[first][self.COL_PATH] == '':
            path = self.store[it][self.COL_PATH]
            for name in subdirectories(path):
                self.add_directory(it, os.path.join(path, name))
            self.store.remove(first)
        return False

    def open_path(self, path):
        '''Expand the tree down to path and select it.'''
        it = self.store.get_iter_first()
        parts = [p for p in path.split(os.sep) if p]
        for part in parts:
            self.view.expand_row(self.store.get_path(it), False)
            child = self.store.iter_children(it)
            while child is not None and self.store[child][self.COL_NAME] != part:
                child = self.store.iter_next(child)
            if child is None:
                break
            it = child
        tp = self.store.get_path(it)
        self.view.expand_to_path(tp)
        self.view.get_selection().select_path(tp)
        self.view.scroll_to_cell(tp, None, True, 0.4, 0)

    def selected(self):
        model, it = self.view.get_selection().get_selected()
        return model[it][self.COL_PATH] if it else None

    def on_selection(self, selection):
        path = self.selected()
        self.path_label.set_markup('<b>' + GLib.markup_escape_text(path or '') + '</b>')
        self.error.set_text('')

    def on_row_activated(self, view, path, column):
        if view.row_expanded(path):
            view.collapse_row(path)
        else:
            view.expand_row(path, False)

    # -- actions --------------------------------------------------------
    def on_key(self, widget, event):
        if event.keyval == Gdk.KEY_Escape:
            self.destroy()
            return True
        return False

    def on_new(self, widget):
        parent = self.selected()
        name = self.name_entry.get_text().strip()
        if parent is None:
            self.show_error('Select the directory to create it in')
            return
        problem = valid_name(name)
        path = os.path.join(parent, name)
        if problem is None and os.path.exists(path):
            problem = f'"{name}" already exists'
        if problem is None:
            try:
                os.mkdir(path)
            except OSError as e:
                problem = f'Could not create it: {e}'
        if problem:
            self.show_error(problem)
            return
        self.choose(path, True)

    def show_error(self, text):
        self.error.set_markup('<span foreground="#c00000">' + GLib.markup_escape_text(text)
                              + '</span>')

    def choose(self, path, new):
        if path is None:
            self.show_error('Select a directory')
            return
        problem = self.on_choose(path, new)
        if problem:
            self.show_error(problem)
        else:
            self.destroy()
