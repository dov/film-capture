#!/usr/bin/env python3
######################################################################
#  A window that shows the documentation (README.md and docs/*.md).
#
#  Only the small part of markdown that these files use is rendered:
#  headings, paragraphs, bullet lists, code blocks, tables (as text),
#  `code`, **bold** and links. A link to another .md file opens it in
#  the same window. The window takes no keyboard focus, like the shortcut
#  help, so that the main window keeps working.
######################################################################

import os
import re

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gtk, Gdk, Pango

# The documentation is in the source tree (README.md and docs/), two levels
# above the package: src/film_capture/ -> the repository.
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PAGES = [('Overview', 'README.md'),
         ('Getting started', 'docs/getting-started.md'),
         ('Using film-capture', 'docs/usage.md'),
         ('darktable and tools', 'docs/darktable.md'),
         ('Remote control', 'docs/remote-control.md')]

INLINE = re.compile(r'`([^`]+)`|\*\*([^*]+)\*\*|\[([^\]]+)\]\(([^)]+)\)')


class DocViewer(Gtk.Window):
    def __init__(self, parent=None):
        super().__init__(title='film-capture documentation')
        self.set_default_size(900, 700)
        if parent:
            self.set_transient_for(parent)
        self.set_accept_focus(False)
        self.set_focus_on_map(False)
        self.links = {}                  # tag -> target
        paned = Gtk.Paned()
        self.add(paned)
        self.list = Gtk.ListBox()
        self.list.connect('row-selected', self.on_row)
        for title, path in PAGES:
            row = Gtk.ListBoxRow()
            row.path = path
            row.add(Gtk.Label(label=title, xalign=0, margin=8))
            self.list.add(row)
        paned.pack1(self.list, False, False)
        self.view = Gtk.TextView(editable=False, cursor_visible=False,
                                 wrap_mode=Gtk.WrapMode.WORD,
                                 left_margin=16, right_margin=16,
                                 pixels_above_lines=2, pixels_below_lines=2)
        self.view.connect('button-release-event', self.on_click)
        scroll = Gtk.ScrolledWindow()
        scroll.add(self.view)
        paned.pack2(scroll, True, False)
        buf = self.view.get_buffer()
        mk = buf.create_tag
        mk('h1', scale=1.6, weight=Pango.Weight.BOLD, pixels_above_lines=12)
        mk('h2', scale=1.3, weight=Pango.Weight.BOLD, pixels_above_lines=10)
        mk('h3', scale=1.1, weight=Pango.Weight.BOLD, pixels_above_lines=8)
        mk('code', family='monospace', background='#e8e8e8')
        mk('block', family='monospace', background='#eeeeee',
           left_margin=28, wrap_mode=Gtk.WrapMode.NONE)
        mk('bold', weight=Pango.Weight.BOLD)
        mk('bullet', left_margin=28, indent=-14)
        self.connect('destroy', lambda w: self.on_destroy())
        self.on_close = None
        self.list.select_row(self.list.get_row_at_index(0))

    def on_destroy(self):
        if self.on_close:
            self.on_close()

    def on_row(self, box, row):
        if row:
            self.show_page(row.path)

    def show_page(self, path):
        try:
            with open(os.path.join(ROOT, path), encoding='utf-8') as f:
                text = f.read()
        except OSError as e:
            text = (f'The documentation is not installed ({path}: {e.strerror}).\n\n'
                    'Read it at https://github.com/dov/film-capture/tree/main/docs')
        self.current = path
        buf = self.view.get_buffer()
        buf.set_text('')
        self.links.clear()
        in_code = False
        for line in text.split('\n'):
            if line.startswith('```'):
                in_code = not in_code
                continue
            if in_code:
                self.put(buf, line + '\n', 'block')
            elif line.startswith('!['):
                continue                      # screenshots are for the web page
            elif m := re.match(r'(#{1,3}) (.*)', line):
                self.inline(buf, m.group(2), f'h{len(m.group(1))}')
                self.put(buf, '\n')
            elif m := re.match(r'\s*[-*] (.*)', line):
                self.inline(buf, '• ' + m.group(1), 'bullet')
                self.put(buf, '\n')
            elif line.startswith('|'):
                if re.match(r'\|[-| ]+\|$', line):
                    continue
                self.put(buf, '  '.join(c.strip() for c in line.strip('|').split('|'))
                         + '\n', 'block')
            elif not line.strip():
                self.put(buf, '\n')
            else:
                self.inline(buf, line + ' ')
        self.view.scroll_to_iter(buf.get_start_iter(), 0, False, 0, 0)

    def put(self, buf, text, *tags):
        buf.insert_with_tags_by_name(buf.get_end_iter(), text, *tags)

    def inline(self, buf, text, *tags):
        pos = 0
        for m in INLINE.finditer(text):
            self.put(buf, text[pos:m.start()], *tags)
            if m.group(1):
                self.put(buf, m.group(1), 'code', *tags)
            elif m.group(2):
                self.put(buf, m.group(2), 'bold', *tags)
            else:
                tag = buf.create_tag(None, underline=Pango.Underline.SINGLE,
                                     foreground='#1a5fb4')
                self.links[tag] = m.group(4)
                buf.insert_with_tags(buf.get_end_iter(), m.group(3), tag,
                                     *[buf.get_tag_table().lookup(t) for t in tags])
            pos = m.end()
        self.put(buf, text[pos:], *tags)

    def on_click(self, view, event):
        x, y = view.window_to_buffer_coords(Gtk.TextWindowType.TEXT,
                                            int(event.x), int(event.y))
        ok, it = view.get_iter_at_location(x, y)
        if not ok:
            return False
        for tag in it.get_tags():
            target = self.links.get(tag)
            if target and target.split('#')[0].endswith('.md'):
                path = os.path.normpath(os.path.join(
                    os.path.dirname(self.current), target.split('#')[0]))
                for i, (_t, p) in enumerate(PAGES):
                    if p == path:
                        self.list.select_row(self.list.get_row_at_index(i))
                        return True
                self.show_page(path)
                return True
        return False
