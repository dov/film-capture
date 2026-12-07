#!/usr/bin/python

######################################################################
#  A program for capturing film and slides.
#
#  The preview is the camera's live view over USB (default), through a
#  session to the camera that is held open for the whole run, which is
#  also used to capture RAW images. With --hdmi the preview instead
#  comes from an HDMI capture dongle, through gstreamer.
#
#  2024-11-28 Thu
#  Dov Grobgeld <dov.grobgeld@gmail.com>
######################################################################

import gi
import os
import io
import time
from PIL import Image
import numpy as np
import argparse
import threading
import json
import signal
import datetime
import subprocess
import re
from camera import CameraSession, ZOOM_CENTER, ZOOM_MAX_X, ZOOM_MAX_Y
from navmap import NavMap
from filmroll import FilmRoll
from imagedialog import ImageDialog
import xmpmeta
import filmdir
from menus import Controls

CAPTURE_LOG = 'capture_log.jsonl'

os.environ['GI_TYPELIB_PATH'] = '/home/dov/github/giv-widgets/'

gi.require_version('Giv', '1.0')
gi.require_version('Gst', '1.0')
gi.require_version('GdkPixbuf', '2.0')
gi.require_version('Gtk', '3.0')
from gi.repository import Gst, GdkPixbuf, GLib, Giv, Gtk, Gdk, Pango

def find_video_device(name='USB Video'):
    """Find the /dev/videoN capture node of the camera called `name`."""
    import glob
    for d in sorted(glob.glob('/sys/class/video4linux/video*'),
                    key=lambda p: int(p.rsplit('video',1)[1])):
        try:
            dev_name = open(os.path.join(d, 'name')).read().strip()
            idx = int(open(os.path.join(d, 'index')).read().strip())
        except (OSError, ValueError):
            continue
        # index 0 is the capture node; higher ones are metadata nodes
        if idx == 0 and dev_name.startswith(name):
            return '/dev/' + os.path.basename(d)
    raise RuntimeError(f"Video device '{name}' not found")

CAPTURE_EXTENSIONS = ('.cr3', '.cr2', '.jpg', '.jpeg')
ROLL_HISTORY_MAX = 200       # at most this many earlier captures in the roll

def find_captures(directory='.'):
    '''The capture_* image files of a folder, in number order
    (capture_2 before capture_10).'''
    def natural(name):
        return [int(t) if t.isdigit() else t.lower() for t in re.split(r'(\d+)', name)]
    names = [n for n in os.listdir(directory)
             if n.startswith('capture_') and
             os.path.splitext(n)[1].lower() in CAPTURE_EXTENSIONS]
    return sorted(names, key=natural)

def load_thumbnail(path, size=320):
    '''A small RGB array of an image file: a JPEG directly, or the preview
    that a RAW file (CR3...) contains. None if that fails.'''
    try:
        if os.path.splitext(path)[1].lower() in ('.jpg', '.jpeg'):
            img = Image.open(path)
        else:
            data = subprocess.run(['exiftool', '-b', '-PreviewImage', path],
                                  capture_output=True, timeout=30).stdout
            img = Image.open(io.BytesIO(data))
        img.draft('RGB', (size, size))
        img = img.convert('RGB')
        img.thumbnail((size, size))
        return np.asarray(img)
    except Exception:
        return None

class GTKApp:
    # The camera's zoom command accepts 5 and 10, but ON THIS CAMERA BOTH GIVE
    # THE SAME VIEW: a 1392x928 crop, which is 1:1 with the 6960x4640 sensor
    # (6960 / 1392 = 5). So x10 is left out.
    MAGNIFICATIONS = [1, 5]

    def __init__(self,
                 first_idx = 0,
                 hdmi=False,
                 device=None,
                 do_nv2=False,
                 autofocus=False,
                 image_format='RAW'):
        self.hdmi = hdmi
        self.autofocus = autofocus
        self.magnification = 1
        self.zoom_pos = ZOOM_CENTER   # top-left of the magnified view, sensor pixels
        self.exposure_comp = None   # known when the camera is open
        self.camera_busy = False    # a command is running in the camera thread
        self.frame_lock = threading.Lock()
        self.pending_pixbuf = None
        self.thumb_raw = None       # small unmagnified frame, for the navigation map
        self.thumb_cache = (None, None)
        self.last_pixbuf = None     # the image that is shown
        self.pipeline = None
        self.help_window = None

        # Initialize GTK
        self.window = Gtk.Window()
        self.window.connect("destroy", Gtk.main_quit)
        self.window.set_default_size(1500, 1000)
        self.frame_id = 0
        self.first_idx = first_idx
        self.capture_id = first_idx
        self.directory_dialog = None
        self.info_dialog = None
        self.orientation = 0
        self.negative = False

        # Create a GTK DrawingArea widget
        self.giv = Giv.ImageViewer.new_from_file('frame_0000.png')

        # Layout: image viewer above a status bar
        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.window.add(vbox)
        self.controls = Controls(self)
        vbox.pack_start(self.controls.menubar, False, False, 0)
        vbox.pack_start(self.controls.toolbar, False, False, 0)
        # The viewer, with the roll of captured images to its right
        self.roll = FilmRoll(on_open=self.open_image)
        self.roll_data = {}         # path -> what the roll needs to redraw an image
        self.dialogs = {}           # path -> open ImageDialog
        self.roll_history = 0       # earlier captures put in the roll so far
        hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        hbox.pack_start(self.giv, True, True, 0)
        hbox.pack_start(self.roll, False, False, 0)
        vbox.pack_start(hbox, True, True, 0)
        sbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.statusbar = Gtk.Statusbar()
        self.status_ctx = self.statusbar.get_context_id("film-capture")
        self.state_label = Gtk.Label(xalign=0)
        self.state_label.set_margin_start(12)
        # Don't let a long state line make the window wider
        self.state_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.state_label.set_margin_bottom(4)
        # The navigation map is only shown while magnified. It makes the
        # status bar twice as high.
        self.navmap = NavMap(on_move=self.on_navmap_move)
        self.navmap.set_no_show_all(True)
        self.navmap.set_margin_start(6)
        self.navmap.set_margin_top(3)
        self.navmap.set_margin_bottom(3)
        sbox.pack_start(self.navmap, False, False, 0)
        # Two lines next to the map: the latest message, and the state
        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        text_box.set_valign(Gtk.Align.CENTER)
        text_box.pack_start(self.statusbar, False, False, 0)
        text_box.pack_start(self.state_label, False, False, 0)
        sbox.pack_start(text_box, True, True, 0)
        vbox.pack_end(sbox, False, False, 0)
        self.update_state()

        # Add a global keyboard handler on keypress event for the window
        self.window.add_events(Gdk.EventMask.KEY_PRESS_MASK)
        self.window.connect("key-press-event", self.on_key_press_event)

        # Focus the window to receive keypress events
        self.window.set_focus()

        # Show the GTK window
        self.window.show_all()

        if self.hdmi:
            self.start_hdmi(device or find_video_device('USB Video'), do_nv2)

        # Open the camera in its own thread, which keeps the session
        self.status("Opening the camera...")
        self.session = CameraSession(live_view=not self.hdmi,
                                     image_format=image_format,
                                     on_frame=self.on_live_frame,
                                     on_ready=self.on_camera_ready)
        self.session.start()
        self.enter_directory()

    def start_hdmi(self, device, do_nv2):
        print(f"Using video device {device}")
        Gst.init(None)

        # Create GStreamer pipeline
        if do_nv2:
          gst_cmd = f'v4l2src device={device} ! video/x-raw,format=NV12 ! videoconvert ! video/x-raw,format=RGB ! appsink name=sink'
        else:
          gst_cmd = f"v4l2src device={device} ! jpegdec ! videoconvert ! video/x-raw,format=RGB ! appsink name=sink"
        print(gst_cmd)
        self.pipeline = Gst.parse_launch(gst_cmd)

        # Get the appsink element
        sink = self.pipeline.get_by_name("sink")
        sink.set_property("emit-signals", True)
        sink.set_property("sync", False)
        sink.connect("new-sample", self.on_new_sample, None)

        # Get the bus and set up message handling
        bus = self.pipeline.get_bus()
        bus.add_signal_watch()
        bus.connect("message", self.on_message)

        # Start playing the pipeline
        self.pipeline.set_state(Gst.State.PLAYING)

    def quit(self):
        if self.pipeline:
            self.pipeline.set_state(Gst.State.NULL)
        Gtk.main_quit()

    # ------------------------------------------------------------------
    #  Camera
    # ------------------------------------------------------------------
    def on_camera_ready(self, error):
        # Called from the camera thread
        def ready():
            if error:
                self.status(f"Camera error: {error}")
            else:
                self.exposure_comp = self.session.ev
                self.update_state()
                self.status(f"Camera ready, image format {self.session.format}")
            return False
        GLib.idle_add(ready)

    def run_camera(self, name, *args, ok=None, fail=None):
        '''Run a command in the camera thread. One at a time. ok(result) is
        called in the GTK thread when it succeeded. Errors go to the status bar,
        and to fail(error) if given.'''
        if self.camera_busy:
            self.status("Camera is busy, ignoring")
            return False
        if not self.session.is_alive():
            self.status("The camera is not available")
            return False
        self.camera_busy = True

        def finished(result, error):
            def in_gtk():
                self.camera_busy = False
                if error:
                    self.status(f"Camera error: {error}")
                    if fail:
                        fail(error)
                elif ok:
                    ok(result)
                return False
            GLib.idle_add(in_gtk)
        self.session.submit(name, *args, done=finished)
        return True

    def on_live_frame(self, jpeg):
        # Called from the camera thread with a live view frame
        img = Image.open(io.BytesIO(jpeg)).convert('RGB')
        if self.session.zoom == 1:
            # The map shows the latest unmagnified picture
            self.thumb_raw = np.asarray(img.resize((240, 160), Image.BILINEAR))
        frame = np.asarray(img)
        pixbuf = self.make_pixbuf(frame)
        with self.frame_lock:
            scheduled = self.pending_pixbuf is not None
            self.pending_pixbuf = pixbuf      # only the newest frame is shown
        if not scheduled:
            GLib.idle_add(self.show_pending)

    def show_pending(self):
        with self.frame_lock:
            pixbuf, self.pending_pixbuf = self.pending_pixbuf, None
        if pixbuf:
            self.show_pixbuf(pixbuf)
        return False

    def step_magnification(self):
        if self.hdmi:
            self.status("Magnification needs the USB live view (not with --hdmi)")
            return
        i = self.MAGNIFICATIONS.index(self.magnification)
        new = self.MAGNIFICATIONS[(i + 1) % len(self.MAGNIFICATIONS)]
        self.status(f"Setting magnification x{new}...")
        self.session.move_zoom(*self.zoom_pos)

        def done(_):
            self.magnification = new
            self.update_state()
            self.status(f"Magnification: x{new}")
        self.run_camera('set_zoom', new, ok=done)

    # Screen directions of the arrow keys
    ARROWS = {Gdk.KEY_Left: (-1, 0), Gdk.KEY_Right: (1, 0),
              Gdk.KEY_Up: (0, -1), Gdk.KEY_Down: (0, 1),
              Gdk.KEY_KP_Left: (-1, 0), Gdk.KEY_KP_Right: (1, 0),
              Gdk.KEY_KP_Up: (0, -1), Gdk.KEY_KP_Down: (0, 1)}

    def pan(self, sdx, sdy, big=False):
        '''Move the magnified view one step in the given SCREEN direction.
        A step is 1/4 of the view (a whole view with Shift).'''
        # The image on the screen may be rotated; convert to camera directions
        dx, dy = [(sdx, sdy), (-sdy, sdx), (-sdx, -sdy), (sdy, -sdx)][self.orientation]
        frac = 1 if big else 0.25
        self.move_view_to(self.zoom_pos[0] + int(dx * frac * (ZOOM_MAX_X + 1) / 4),
                          self.zoom_pos[1] + int(dy * frac * (ZOOM_MAX_Y + 1) / 4))

    def move_view_to(self, x, y):
        self.zoom_pos = self.session.move_zoom(x, y)
        self.status(f"Magnified view position: {self.zoom_pos[0]}, {self.zoom_pos[1]} "
                    f"(of {ZOOM_MAX_X}, {ZOOM_MAX_Y})")

    def change_exposure(self, delta):
        self.status(f"Exposure compensation {'+' if delta > 0 else '-'}...")

        def done(value):
            self.exposure_comp = value
            self.update_state()
            self.status(f"Exposure compensation: {value} EV")
        self.run_camera('step_ev', delta, ok=done)

    def autofocus_frame(self):
        self.status("Autofocusing...")
        self.run_camera('autofocus',
                        ok=lambda secs: self.status(f"Autofocus done ({secs:.1f} s)"))

    def capture_frame(self):
        if self.camera_busy:
            self.status("Camera is busy, ignoring")
            return
        if self.last_pixbuf is None:
            self.status("No image yet")
            return
        # The roll remembers how the image looked when it was captured, whatever
        # is toggled later
        negative, orientation = self.negative, self.orientation
        stem = f"capture_{self.capture_id:03d}"
        preview_filename = f"preview_{self.capture_id:03d}.jpg"
        self.capture_id += 1
        self.last_pixbuf.savev(preview_filename, "jpeg", [], [])
        self.update_state()
        self.status(f"Capturing {stem}...")
        # A "start" line is written first. If the camera takes the picture but
        # something fails afterwards, the start line without a matching "done"
        # line shows that.
        self.log_event(event='start', preview=preview_filename, target_stem=stem)
        t0 = time.time()

        def done(result):
            local, camera_path = result
            self.log_event(event='done', preview=preview_filename,
                           target=str(local), camera_path=camera_path,
                           downloaded=True)
            self.status(f"Captured {camera_path} -> {local} "
                        f"({time.time() - t0:.1f} s)")
            self.add_to_roll(os.path.abspath(local), os.path.abspath(preview_filename),
                             negative, orientation)
        def fail(error):
            self.log_event(event='error', preview=preview_filename,
                           error=str(error))
        self.run_camera('capture', stem, self.autofocus, ok=done, fail=fail)

    def add_to_roll(self, path, fallback, negative, orientation):
        '''Record the negative state of the captured file, and put a thumbnail
        of it in the roll. The file may be a RAW, so this is done in a thread.'''
        def work():
            try:
                xmpmeta.record_capture(path, negative, orientation)
            except (OSError, xmpmeta.MetaError, subprocess.SubprocessError) as e:
                self.status(f"Could not write the metadata of {path}: {e}")
            arr = load_thumbnail(path) if os.path.exists(path) else None
            if arr is None:
                arr = load_thumbnail(fallback)       # the preview we saved
            if arr is not None:
                GLib.idle_add(self.roll_add, arr, path, negative, orientation)
        threading.Thread(target=work, daemon=True).start()

    def next_capture_index(self):
        '''One more than the highest capture number in this directory, so
        that nothing is overwritten (first_idx in an empty one).'''
        nums = [int(m.group(1)) for m in
                (re.match(r'capture_(\d+)', n) for n in find_captures()) if m]
        return max(max(nums) + 1, self.first_idx) if nums else self.first_idx

    def enter_directory(self):
        '''Set up for the current directory: window title, the roll, and the
        number of the next capture.'''
        cwd = os.getcwd()
        self.window.set_title(f"Film capture - {cwd}")
        self.roll.clear()
        self.roll_data = {}
        self.roll_history = 0
        self.capture_id = max(self.next_capture_index(), self.capture_id
                              if cwd == getattr(self, 'entered', None) else 0)
        self.entered = cwd
        self.load_roll_history()
        self.update_state()

    def change_directory(self, path, new=False):
        '''Make path the directory that captures go to. Returns an error text
        if that is not possible now.'''
        if self.camera_busy:
            return "The camera is busy; try again when the capture is done"
        try:
            os.chdir(path)
        except OSError as e:
            return str(e)
        for d in list(self.dialogs.values()) + [self.info_dialog]:
            if d:
                d.destroy()
        self.dialogs.clear()
        self.enter_directory()
        info = filmdir.read_info('.')
        self.status(f"{'Created' if new else 'Directory:'} {os.getcwd()}"
                    + (f" ({info['title']})" if info.get('title') else ""))
        if new:
            GLib.idle_add(self.show_film_info)
        return None

    def show_directories(self):
        if self.directory_dialog:
            self.directory_dialog.present()
            return
        self.directory_dialog = filmdir.DirectoryDialog(
            self.window, os.getcwd(), self.change_directory,
            lambda: setattr(self, 'directory_dialog', None))

    def show_film_info(self):
        if self.info_dialog:
            self.info_dialog.present()
            return False
        directory = os.getcwd()

        def save(info):
            filmdir.write_info(directory, info)
            self.status(f"Saved the film info of {directory}")
        self.info_dialog = filmdir.FilmInfoDialog(
            self.window, directory, save,
            lambda: setattr(self, 'info_dialog', None))
        return False

    def load_roll_history(self):
        '''Put the captures of earlier runs (the capture_* files in this
        folder) in the roll. Reading the thumbnails takes a moment, so it is
        done in a thread, and the roll fills up while the program is in use.
        The negative state and rotation come from the sidecar tags.'''
        files = [os.path.abspath(n) for n in find_captures()[-ROLL_HISTORY_MAX:]]
        if not files:
            return
        self.status(f"Loading {len(files)} earlier captures into the roll...")

        def work():
            n = 0
            for path in files:
                arr = load_thumbnail(path)
                if arr is None:
                    continue
                try:
                    tags = xmpmeta.read(path)[0]
                    negative, orientation = xmpmeta.is_negative(tags), xmpmeta.rotation(tags)
                except (OSError, xmpmeta.MetaError, subprocess.SubprocessError, ValueError):
                    negative, orientation = False, 0
                GLib.idle_add(self.roll_add, arr, path, negative, orientation, True)
                n += 1
            self.status(f"Loaded {n} earlier captures into the roll")
        threading.Thread(target=work, daemon=True).start()

    def roll_add(self, arr, path, negative, orientation, history=False):
        # Shown the way the image looked in the viewer when it was captured
        if os.path.dirname(path) != os.getcwd():
            return False                 # from a directory that was left
        self.roll_data[path] = dict(arr=arr, negative=negative,
                                    orientation=orientation)
        if path in self.roll.items:
            # The same file name captured again: replace the old entry
            self.roll.update_image(path, *self.roll_item(path))
        elif history:
            # Earlier captures go above the ones of this run
            self.roll.add_image(path, *self.roll_item(path), position=self.roll_history)
            self.roll_history += 1
        else:
            self.roll.add_image(path, *self.roll_item(path))
        return False

    def roll_item(self, path):
        '''What the roll shows for an image: (pixbuf, caption, tooltip, badge).'''
        d = self.roll_data[path]
        tooltip = (os.path.abspath(path) + ("\nNegative" if d['negative'] else "")
                   + (f"\nRotated {d['orientation'] * 90}\u00b0" if d['orientation'] else ""))
        return (self.make_pixbuf(d['arr'], d['negative'], d['orientation']),
                os.path.basename(path), tooltip,
                "NEGATIVE" if d['negative'] else None)

    def open_image(self, path):
        '''Double click in the roll: a window with the image, for editing
        its tags and comment.'''
        if path in self.dialogs:
            self.dialogs[path].present()
            return
        d = self.roll_data[path]
        try:
            tags, comment = xmpmeta.read(path)
        except (OSError, xmpmeta.MetaError, subprocess.SubprocessError) as e:
            self.status(f"Could not read the tags of {path}: {e}")
            return
        # A bigger picture than the thumbnail, shown like the viewer showed it
        big = load_thumbnail(path, 1400) if os.path.exists(path) else None
        arr = d['arr'] if big is None else big
        negative = d['negative']

        def render(k):
            return self.make_pixbuf(arr, negative, k)

        def save(new_tags, new_comment):
            xmpmeta.write(path, new_tags, new_comment)
            d['negative'] = xmpmeta.is_negative(new_tags)
            d['orientation'] = xmpmeta.rotation(new_tags)
            self.roll.update_image(path, *self.roll_item(path))
            self.status(f"Saved tags and comment of {os.path.basename(path)}")

        self.dialogs[path] = ImageDialog(
            self.window, os.path.basename(path), render, d['orientation'], tags, comment,
            on_save=save, on_close=lambda: self.dialogs.pop(path, None))

    def log_event(self, **fields):
        '''Append one json line to the capture log, flushed right away so that
        a crash during a scan does not lose earlier entries.'''
        fields = {'time': datetime.datetime.now().isoformat(timespec='seconds'),
                  **fields}
        with open(CAPTURE_LOG, 'a') as f:
            f.write(json.dumps(fields) + '\n')

    # ------------------------------------------------------------------
    #  Help and key handling
    # ------------------------------------------------------------------
    SHORTCUTS = [
        ("F1", "Show this help"),
        ("Space", "Save the current frame as PNG (frame_NNN.png)"),
        ("a", "Toggle autofocus before every capture"),
        ("F (shift+f)", "Autofocus once"),
        ("+ / -", "Exposure compensation up / down (also on the numeric keypad)"),
        ("m", "Toggle live view magnification x1 / x5 (x5 = 1:1 sensor pixels)"),
        ("Arrow keys", "Move the magnified view (with Shift: bigger steps)"),
        ("Home", "Center the magnified view"),
        ("Mouse", "Drag the yellow square in the status bar to move the magnified view"),
        ("c", "Capture a photo (capture_NNN.<camera extension> + preview)"),
        ("r", "Rotate the image"),
        ("n", "Toggle negative / positive"),
        ("d", "Browse, create and pick the film directory that captures go to"),
        ("i", "Edit the info (title, film stock, notes) of the current directory"),
        ("1", "Reset the frame and capture index to 1"),
        ("Esc", "Quit"),
    ]

    def show_help(self):
        # Non-modal: toggle a small window that doesn't take the keyboard.
        if getattr(self, 'help_window', None):
            self.help_window.destroy()
            return
        win = Gtk.Window(title="Keyboard shortcuts")
        win.set_transient_for(self.window)
        win.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        win.set_accept_focus(False)   # keep keyboard focus in the main window
        win.set_focus_on_map(False)
        win.set_border_width(12)
        grid = Gtk.Grid(column_spacing=20, row_spacing=6)
        for i, (k, desc) in enumerate(self.SHORTCUTS):
            kl = Gtk.Label(xalign=0)
            kl.set_markup(f"<b>{GLib.markup_escape_text(k)}</b>")
            dl = Gtk.Label(label=desc, xalign=0)
            grid.attach(kl, 0, i, 1, 1)
            grid.attach(dl, 1, i, 1, 1)
        win.add(grid)
        # If the window manager gives it focus anyway, pass keys on.
        win.connect("key-press-event", self.on_key_press_event)
        win.connect("destroy", lambda w: setattr(self, 'help_window', None))
        self.help_window = win
        win.show_all()

    def status(self, msg):
        '''Show msg in the status bar (and on stdout). Safe from any thread.'''
        print(msg)
        def show():
            self.statusbar.pop(self.status_ctx)
            self.statusbar.push(self.status_ctx, msg)
            return False
        GLib.idle_add(show)

    def update_state(self):
        '''Show the toggles and counters in the right part of the status bar.'''
        text = (f"Dir: {os.path.basename(os.getcwd())}  |  "
                f"{'HDMI' if self.hdmi else 'Live view'}  |  "
                f"AF: {'on' if self.autofocus else 'off'}  |  "
                f"Negative: {'on' if self.negative else 'off'}  |  "
                f"EV: {'?' if self.exposure_comp is None else self.exposure_comp}  |  "
                + ("" if self.hdmi else f"Mag: x{self.magnification}  |  ") +
                (f"Pos: {self.zoom_pos[0]},{self.zoom_pos[1]}  |  "
                 if self.magnification > 1 else "") +
                f"Rotation: {self.orientation * 90}\u00b0  |  "
                f"Next: capture {self.capture_id:03d}, frame {self.frame_id:03d}")
        GLib.idle_add(lambda: self.state_label.set_text(text) or False)
        GLib.idle_add(self.controls.sync)
        GLib.idle_add(self.refresh_navmap)

    def refresh_navmap(self):
        show = not self.hdmi and self.magnification > 1
        if not show:
            self.navmap.hide()
            return False
        self.navmap.show()
        thumb = None
        if self.thumb_raw is not None:
            key = (id(self.thumb_raw), self.negative, self.orientation)
            if self.thumb_cache[0] != key:
                self.thumb_cache = (key, self.make_pixbuf(self.thumb_raw))
            thumb = self.thumb_cache[1]
        self.navmap.set_state(self.zoom_pos, self.orientation, thumb)
        return False

    def on_navmap_move(self, x, y):
        self.move_view_to(x, y)
        self.update_state()

    def on_key_press_event(self, widget, event):
        key = event.keyval
        handled = True
        if key == Gdk.KEY_F1:
            self.show_help()
            self.status("Help shown (F1 to hide)" if self.help_window
                        else "Help hidden")
        elif key == Gdk.KEY_Escape:
            self.quit()
        elif key == Gdk.KEY_space:
            self.save_frame_to_disk()
        elif key == Gdk.KEY_c:
            self.capture_frame()
        elif key == Gdk.KEY_a:
            self.toggle_autofocus()
        elif key == Gdk.KEY_F:
            self.autofocus_frame()
        elif key in (Gdk.KEY_plus, Gdk.KEY_equal, Gdk.KEY_KP_Add):
            self.change_exposure(+1)
        elif key in (Gdk.KEY_minus, Gdk.KEY_KP_Subtract):
            self.change_exposure(-1)
        elif key == Gdk.KEY_m:
            self.step_magnification()
        elif key in self.ARROWS or key == Gdk.KEY_Home:
            # Only when magnified; otherwise the arrows go to the viewer
            handled = self.magnification > 1 and not self.hdmi
            if handled:
                if key == Gdk.KEY_Home:
                    self.move_view_to(*ZOOM_CENTER)
                else:
                    self.pan(*self.ARROWS[key],
                             big=bool(event.state & Gdk.ModifierType.SHIFT_MASK))
        elif key == Gdk.KEY_r:
            self.rotate()
        elif key == Gdk.KEY_n:
            self.toggle_negative()
        elif key == Gdk.KEY_d:
            self.show_directories()
        elif key == Gdk.KEY_i:
            self.show_film_info()
        elif key == Gdk.KEY_1:
            self.reset_index()
        else:
            handled = False
        self.update_state()
        # Returning True stops the event here, so the focused giv widget
        # never sees keys that the application has handled.
        return handled

    def toggle_autofocus(self):
        self.autofocus = not self.autofocus
        self.status(f"Autofocus before capture: {'on' if self.autofocus else 'off'}")

    def toggle_negative(self):
        self.negative = not self.negative
        self.status(f"Negative: {'on' if self.negative else 'off'}")

    def rotate(self):
        self.orientation = (self.orientation + 1) % 4
        self.status(f"Rotation: {self.orientation * 90} degrees")
        self.update_state()

    def reset_index(self):
        self.frame_id = self.capture_id = 1
        self.status("Index reset to 1")
        self.update_state()

    def save_frame_to_disk(self):
        if self.last_pixbuf is None:
            self.status("No image yet")
            return
        filename = f"frame_{self.frame_id:03d}.png"
        self.frame_id += 1
        self.last_pixbuf.savev(filename, "png", [], [])
        self.status(f"Saved frame to {filename}")

    # ------------------------------------------------------------------
    #  HDMI preview (gstreamer)
    # ------------------------------------------------------------------
    def on_message(self, bus, message):
        t = message.type
        if t == Gst.MessageType.EOS:
            print("End-of-stream")
            self.quit()
        elif t == Gst.MessageType.ERROR:
            err, debug = message.parse_error()
            print(f"Error: {err}, {debug}")
            self.quit()

    def convert_negative_to_positive(self, image):
        """
        Convert a 24-bit RGB numpy array from a photo negative to a balanced RGB image.
    
        Parameters:
        image (numpy.ndarray): Input image as a 24-bit RGB numpy array.
    
        Returns:
        numpy.ndarray: Balanced RGB image.
        """
        # Step 1: Invert the colors
        image = (255 - image).astype(float)
    
        # Try to adjust colors
        image[:, :, 0] /= 0.6
        image[:, :, 1] /= 0.8
        image[:, :, 2] /= 0.9

        # Step 2: Adjust brightness and contrast
        # Here we use a simple linear transformation for demonstration purposes.
        # You can fine-tune the alpha (contrast) and beta (brightness) values as needed.
        alpha = 1.2  # Contrast control (1.0-3.0)
        beta = -80   # Brightness control (-100 to 100)
    
        return np.clip(alpha * image + beta, 0, 255).astype(np.uint8)
    

    def convert_negative_to_positive1(self, image):
        '''Version from github/rbnvrw/pyneg'''
        edge_color = np.mean(np.percentile(image, 99.5, axis=0), axis=0)
    
        # divide entire image by edge color
        image = np.divide(image, edge_color)
    
        min_px = np.percentile(image, 0.7)
        image = image - min_px
        image[image<0] = 0
        max_px = np.percentile(image, 99.7)
        image /= max_px
        image[image>1] = 1
        image = 1 - image
    
        # image corrections
        image[:, :, 0] /= 0.6
        image[:, :, 1] /= 0.8
        image[:, :, 2] /= 0.9
    
        # auto gamma correction
        x = np.mean(image)
        gamma = np.log(1/2)/np.log(x)
        image = image**gamma
    
        min_px = np.percentile(image, 0.7)
        image = image - min_px
        image[image<0] = 0
        max_px = np.percentile(image, 99.7)
        image /= max_px
        image[image>1] = 1

        return (image*255).astype(np.uint8)
      

    def show_pixbuf(self, pixbuf):
        self.last_pixbuf = pixbuf
        self.giv.set_image(pixbuf)
        return False

    def make_pixbuf(self, frame_data, negative=None, orientation=None):
        '''Apply negative and rotation to an RGB uint8 array, and make a pixbuf.
        They default to the current settings.'''
        negative = self.negative if negative is None else negative
        orientation = self.orientation if orientation is None else orientation
        if negative:
            frame_data = self.convert_negative_to_positive(frame_data)
        if orientation:
            frame_data = np.rot90(frame_data, k=orientation)
        height, width, _ = frame_data.shape
        # Copy the pixels into a GLib.Bytes owned by the pixbuf. (new_from_data
        # does not copy, and the temporary buffer would be freed -> segfault.)
        data = GLib.Bytes.new(np.ascontiguousarray(frame_data).tobytes())
        return GdkPixbuf.Pixbuf.new_from_bytes(
            data, GdkPixbuf.Colorspace.RGB, False, 8, width, height, width * 3)

    def on_new_sample(self, sink, data):
        sample = sink.emit("pull-sample")
        buf = sample.get_buffer()
        caps = sample.get_caps()
        structure = caps.get_structure(0)
        width = structure.get_value("width")
        height = structure.get_value("height")

        # Extract the frame data
        success, map_info = buf.map(Gst.MapFlags.READ)
        if not success:
            return Gst.FlowReturn.ERROR

        frame_data = np.frombuffer(map_info.data, np.uint8).reshape((height, width, 3))
        # Skip bad frames, which have (7,7,7) pixels at the start of the first
        # column (checked on the raw frame, before negative and rotation).
        if all(tuple(frame_data[i,0])!=(7,7,7) for i in range(10)):
            # GTK must only be touched from the main thread.
            GLib.idle_add(self.show_pixbuf, self.make_pixbuf(frame_data))
            time.sleep(1.0/15)

        buf.unmap(map_info)

        return Gst.FlowReturn.OK

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description='capture film')
    parser.add_argument('--idx',
                        dest='first_idx',
                        action='store',
                        type=int,
                        default=1)
    parser.add_argument('--hdmi',
                        dest='hdmi',
                        action='store_true',
                        help="use the HDMI capture dongle for the preview instead of "
                             "the camera's USB live view (no live view magnification)")
    parser.add_argument('-d','--device',
                        dest='device',
                        action='store',
                        type=str,
                        default=None,
                        help="video device for --hdmi (default: auto-detect 'USB Video')")
    parser.add_argument('--autofocus',
                        dest='autofocus',
                        action='store_true',
                        help='autofocus before every capture (a toggles it, F focuses once)')
    parser.add_argument('--image-format',
                        dest='image_format',
                        default='RAW',
                        help="image format requested from the camera at startup "
                             "(default: RAW; e.g. cRAW, 'RAW + L', L)")
    parser.add_argument('--nv2',
                        dest='do_nv2',
                        action='store_true',
                        help='with --hdmi: the dongle delivers NV12 instead of MJPEG')
    args = parser.parse_args()

    # Create the GTK application
    app = GTKApp(
      first_idx = args.first_idx,
      hdmi = args.hdmi,
      device = args.device,
      do_nv2 = args.do_nv2,
      autofocus = args.autofocus,
      image_format = args.image_format
    )

    # Ctrl-C quits cleanly, so that the camera session gets closed
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, app.quit)

    # Run the GTK main loop
    try:
        Gtk.main()
    finally:
        # Close the camera session, which also ends the camera's live view
        app.session.stop()
