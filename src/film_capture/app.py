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
from .camera import CameraSession, ZOOM_CENTER, ZOOM_MAX_X, ZOOM_MAX_Y
from .config import ZOOM_FACTOR, MAGNIFY
from .navmap import NavMap
from . import histogram
from .filmroll import FilmRoll
from .imagedialog import ImageDialog
from . import xmpmeta
from . import filmdir
from . import tools
from . import remote
from . import applog
import logging
from .menus import Controls
from .scrollable_image import ScrollableImage

CAPTURE_LOG = 'capture_log.jsonl'


gi.require_version('Gst', '1.0')
gi.require_version('GdkPixbuf', '2.0')
gi.require_version('Gtk', '3.0')
from gi.repository import Gst, GdkPixbuf, GLib, Gtk, Gdk, Pango, Gio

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

def load_embedded(path, size=2400):
    '''An RGB array of the biggest JPEG of a raw file (the camera's own full
    size one), reduced to at most size pixels. A JPEG file is read as it is.
    Returns (array, (width, height) of the JPEG before the reduction), or None
    if that fails.'''
    try:
        if os.path.splitext(path)[1].lower() in ('.jpg', '.jpeg'):
            img = Image.open(path)
        else:
            data = tools.embedded_jpeg(path)
            if not data:
                return None
            img = Image.open(io.BytesIO(data))
        full = img.size
        img.draft('RGB', (size, size))
        img = img.convert('RGB')
        img.thumbnail((size, size))
        return np.asarray(img), full
    except Exception:
        return None


def image_size(path):
    '''(width, height) in pixels of an image file as stored (a RAW's full
    size, not its preview), or None.'''
    try:
        if os.path.splitext(path)[1].lower() in ('.jpg', '.jpeg'):
            return Image.open(path).size
        out = subprocess.run(['exiftool', '-s3', '-ImageWidth', '-ImageHeight', path],
                             capture_output=True, timeout=30).stdout.split()
        return (int(out[0]), int(out[1]))
    except Exception:
        return None


def size_text(size, orientation=0):
    '''"6000 x 4000 px", as the image is shown (swapped if turned a quarter).'''
    if not size:
        return ''
    w, h = size if orientation % 2 == 0 else size[::-1]
    return f"{w} \u00d7 {h} px"


class GTKApp:
    # x1 and the configured zoom factor (config.toml). The camera's zoom
    # command may accept more, but they can show the same view.
    MAGNIFICATIONS = [1, ZOOM_FACTOR]

    def __init__(self,
                 first_idx = 0,
                 hdmi=False,
                 device=None,
                 do_nv2=False,
                 autofocus=False,
                 image_format='RAW',
                 aperture=None,
                 remote_path=None):
        self.hdmi = hdmi
        self.last_status = ''
        self.remote = None
        self.autofocus = autofocus
        self.magnification = 1
        self.zoom_pos = ZOOM_CENTER   # top-left of the magnified view, sensor pixels
        self.exposure_comp = None   # known when the camera is open
        self.aperture = None        # f-number, known when the camera is open
        self.iso = None             # 'Auto', '100', ...
        self.camera_busy = False    # a command is running in the camera thread
        self.frame_lock = threading.Lock()
        self.pending_pixbuf = None
        self.thumb_raw = None       # small unmagnified frame, for the navigation map
        self.thumb_cache = (None, None)
        self.last_pixbuf = None     # the image that is shown
        self.view_size = None       # its size in pixels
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

        # The image viewer (wheel zoom, drag pan, pixel peeking)
        self.giv = ScrollableImage()

        # Layout: image viewer above a status bar
        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.window.add(vbox)
        self.tools = tools.load_tools()     # programs to open images with
        self.controls = Controls(self)
        vbox.pack_start(self.controls.menubar, False, False, 0)
        vbox.pack_start(self.controls.toolbar, False, False, 0)
        # A red banner that stays up while there is no camera
        self.camera_bar = Gtk.InfoBar()
        self.camera_bar.set_message_type(Gtk.MessageType.ERROR)
        self.camera_bar_label = Gtk.Label(xalign=0)
        self.camera_bar.get_content_area().add(self.camera_bar_label)
        self.camera_bar_label.show()
        self.camera_bar.set_no_show_all(True)
        vbox.pack_start(self.camera_bar, False, False, 0)
        # The viewer, with the roll of captured images to its right
        self.roll = FilmRoll(on_open=self.open_image, on_menu=self.show_roll_menu)
        self.roll_data = {}         # path -> what the roll needs to redraw an image
        self.dialogs = {}           # path -> open ImageDialog
        self.roll_history = 0       # earlier captures put in the roll so far
        hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        hbox.pack_start(self.giv, True, True, 0)
        roll_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.dir_label = Gtk.Label()
        self.dir_label.set_ellipsize(Pango.EllipsizeMode.START)
        self.dir_label.set_margin_top(6)
        self.dir_label.set_margin_bottom(4)
        roll_box.pack_start(self.dir_label, False, False, 0)
        roll_box.pack_start(self.roll, True, True, 0)
        hbox.pack_start(roll_box, False, False, 0)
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
        # The histogram of the live view, next to the map
        self.histogram = histogram.Histogram()
        self.histogram.set_no_show_all(True)
        self.histogram.set_margin_start(6)
        self.histogram.set_margin_top(3)
        self.histogram.set_margin_bottom(3)
        self.histogram_on = True
        sbox.pack_start(self.histogram, False, False, 0)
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
        self.histogram.show()

        if self.hdmi:
            self.start_hdmi(device or find_video_device('USB Video'), do_nv2)

        # Open the camera in its own thread, which keeps the session
        self.status("Opening the camera...")
        self.session = CameraSession(live_view=not self.hdmi,
                                     image_format=image_format,
                                     aperture=aperture,
                                     on_frame=self.on_live_frame,
                                     on_ready=self.on_camera_ready)
        self.session.start()
        self.enter_directory()
        if remote_path:
            self.start_remote(remote_path)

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
        if self.remote:
            self.remote.stop()
        if self.pipeline:
            self.pipeline.set_state(Gst.State.NULL)
        Gtk.main_quit()

    # ------------------------------------------------------------------
    #  Remote control (JSON-RPC, see remote.py)
    # ------------------------------------------------------------------
    def start_remote(self, path):
        self.remote = remote.RemoteServer(path, self.rpc_methods())
        self.remote.add_threaded('wait_idle', self.rpc_wait_idle)
        self.remote.start()
        print(f"Remote control (JSON-RPC) listening on {path}")

    def rpc_methods(self):
        '''name -> callable, all called in the GTK thread.'''
        def call(fn):
            def wrapper(*a, **k):
                fn(*a, **k)
                self.update_state()
                return self.rpc_state()
            wrapper.__doc__ = fn.__doc__
            return wrapper
        return {
            'ping': lambda: 'pong',
            'get_log': lambda lines=50: applog.tail(int(lines)),
            'methods': lambda: sorted(list(self.rpc_methods()) + ['wait_idle']),
            'get_state': self.rpc_state,
            'key': self.rpc_key,
            'screenshot': self.rpc_screenshot,
            'save_frame': call(self.save_frame_to_disk),
            'capture': call(self.capture_frame),
            'autofocus_frame': call(self.autofocus_frame),
            'toggle_autofocus': call(self.toggle_autofocus),
            'toggle_negative': call(self.toggle_negative),
            'toggle_histogram': call(self.toggle_histogram),
            'step_magnification': call(self.step_magnification),
            'change_exposure': call(self.change_exposure),    # delta=+1/-1
            'change_aperture': call(self.change_aperture),    # delta=+1 (stop down) / -1
            'change_iso': call(self.change_iso),              # delta=+1 / -1
            'set_iso': call(self.set_iso),                    # value="Auto" or 100
            'pan': call(self.pan),                            # sdx, sdy, big
            'move_view_to': call(self.move_view_to),          # x, y
            'rotate': call(self.rotate),
            'reset_index': call(self.reset_index),
            'change_directory': call(self.change_directory),  # path, new
            'open_image': call(self.open_image),              # path
            'quit': lambda: GLib.idle_add(self.quit) and None,
        }

    def rpc_state(self):
        return {
            'directory': os.getcwd(),
            'hdmi': self.hdmi,
            'camera_alive': self.session.is_alive(),
            'camera_busy': self.camera_busy,
            'autofocus': self.autofocus,
            'negative': self.negative,
            'histogram': self.histogram_on,
            'magnification': self.magnification,
            'zoom_pos': list(self.zoom_pos),
            'exposure_comp': self.exposure_comp,
            'aperture': self.aperture,
            'iso': self.iso,
            'shutter': self.session.shutter,
            'iso_choices': self.session.iso_choices,
            'orientation': self.orientation,
            'view_size': list(self.view_size) if self.view_size else None,
            'capture_id': self.capture_id,
            'frame_id': self.frame_id,
            'status': self.last_status,
            'roll': self.roll.keys(),
        }

    def rpc_key(self, key, shift=False):
        '''Press a key as if typed in the main window, e.g. key="c", "F1",
        "Escape", "Left" (key is a GDK key name).'''
        keyval = Gdk.keyval_from_name(key)
        if keyval == Gdk.KEY_VoidSymbol or keyval == 0:
            raise remote.RpcError(f"Unknown key name: {key}", -32602)
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.keyval = keyval
        event.state = Gdk.ModifierType.SHIFT_MASK if shift else 0
        handled = self.on_key_press_event(self.window, event)
        return {'handled': bool(handled), 'state': self.rpc_state()}

    def rpc_screenshot(self, path):
        '''Save the main window to a PNG file.'''
        gdkwin = self.window.get_window()
        pixbuf = Gdk.pixbuf_get_from_window(gdkwin, 0, 0, gdkwin.get_width(),
                                            gdkwin.get_height())
        if pixbuf is None:
            raise remote.RpcError("Could not grab the window")
        path = os.path.abspath(path)
        pixbuf.savev(path, 'png', [], [])
        return {'path': path, 'width': pixbuf.get_width(), 'height': pixbuf.get_height()}

    def rpc_wait_idle(self, timeout=60, settle=0.3):
        '''Wait (in the connection thread) until no camera command is running.'''
        end = time.time() + timeout
        quiet_since = None
        while time.time() < end:
            busy = remote.RemoteServer.call_in_gtk(lambda: self.camera_busy, [], {})
            if busy:
                quiet_since = None
            elif quiet_since is None:
                quiet_since = time.time()
            elif time.time() - quiet_since >= settle:
                return remote.RemoteServer.call_in_gtk(self.rpc_state, [], {})
            time.sleep(0.05)
        raise remote.RpcError(f"Still busy after {timeout} s")

    # ------------------------------------------------------------------
    #  Camera
    # ------------------------------------------------------------------
    def on_camera_ready(self, error):
        # Called from the camera thread
        def ready():
            if error:
                self.status(f"Camera error: {error}")
                self.camera_bar_label.set_text(
                    f"No camera: {error}. Connect and switch on the camera, "
                    "then restart.")
                self.camera_bar.show()
                self.ping()
            else:
                self.exposure_comp = self.session.ev
                self.aperture = self.session.aperture
                self.iso = self.session.iso
                self.update_state()
                self.status(f"Camera ready, image format {self.session.format}, "
                            f"f/{self.aperture}")
                if self.session.aperture_error:
                    self.status(f"Could not set f/{self.session.wanted_aperture}: "
                                f"{self.session.aperture_error}")
            return False
        GLib.idle_add(ready)

    def ping(self):
        '''Make a warning sound.'''
        try:
            subprocess.Popen(['canberra-gtk-play', '-i', 'dialog-warning'],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            Gdk.beep()

    def run_camera(self, name, *args, ok=None, fail=None):
        '''Run a command in the camera thread. One at a time. ok(result) is
        called in the GTK thread when it succeeded. Errors go to the status bar,
        and to fail(error) if given.'''
        if self.camera_busy:
            self.status("Camera is busy, ignoring")
            return False
        if not self.session.is_alive():
            self.status("The camera is not available")
            self.ping()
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

    def feed_histogram(self, frame):
        '''Update the histogram from a frame as the camera sent it. Called from
        the thread that gets the frames; it takes about a millisecond.'''
        if self.histogram_on and self.histogram.due():
            counts, low, high = histogram.compute(frame)
            GLib.idle_add(self.histogram.set_counts, counts, low, high)

    def toggle_histogram(self):
        self.histogram_on = not self.histogram_on
        self.histogram.set_visible(self.histogram_on)
        self.status(f"Histogram: {'on' if self.histogram_on else 'off'}")

    def on_live_frame(self, jpeg):
        # Called from the camera thread with a live view frame
        img = Image.open(io.BytesIO(jpeg)).convert('RGB')
        if self.session.zoom == 1:
            # The map shows the latest unmagnified picture
            self.thumb_raw = np.asarray(img.resize((240, 160), Image.BILINEAR))
        frame = np.asarray(img)
        self.feed_histogram(frame)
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
        if not MAGNIFY:
            self.status("Magnification is off: set magnify = true in config.toml")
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

    def change_aperture(self, delta):
        '''delta > 0: stop down (higher f-number), delta < 0: open up.'''
        self.status(f"Aperture {'stopping down' if delta > 0 else 'opening up'}...")

        def done(value):
            self.aperture = value
            self.update_state()
            self.status(f"Aperture: f/{value}")
        self.run_camera('step_aperture', delta, ok=done)

    def change_iso(self, delta):
        '''delta > 0: the next higher ISO in the camera's list (Auto, 100, 125, ...).'''
        self.status("Changing the ISO...")

        def done(value):
            self.iso = value
            self.update_state()
            self.status(f"ISO: {value}")
        self.run_camera('step_iso', delta, ok=done)

    def set_iso(self, value):
        '''Set the ISO to "Auto" or a number, e.g. 100.'''
        def done(v):
            self.iso = v
            self.update_state()
            self.status(f"ISO: {v}")
        self.run_camera('set_iso', str(value), ok=done)

    def autofocus_frame(self):
        self.status("Focusing...")
        self.run_camera('autofocus',
                        ok=lambda secs: self.status(f"Focus done ({secs:.1f} s)"))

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
            local, camera_path, shutter = result
            self.update_state()
            self.log_event(event='done', preview=preview_filename,
                           target=str(local), camera_path=camera_path,
                           downloaded=True, shutter=shutter,
                           aperture=self.aperture, iso=self.iso)
            self.status(f"Captured {camera_path} -> {local} at {shutter} s, "
                        f"f/{self.aperture}, ISO {self.iso} ({time.time() - t0:.1f} s)")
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
                GLib.idle_add(self.roll_add, arr, path, negative, orientation, False,
                              image_size(path))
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
        self.dir_label.set_markup(
            f"<b>{GLib.markup_escape_text(os.path.basename(cwd))}</b>")
        self.dir_label.set_tooltip_text(cwd)
        filmdir.save_last_directory(cwd)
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
                GLib.idle_add(self.roll_add, arr, path, negative, orientation, True,
                              image_size(path))
                n += 1
            self.status(f"Loaded {n} earlier captures into the roll")
        threading.Thread(target=work, daemon=True).start()

    def roll_add(self, arr, path, negative, orientation, history=False, size=None):
        # Shown the way the image looked in the viewer when it was captured
        if os.path.dirname(path) != os.getcwd():
            return False                 # from a directory that was left
        self.roll_data[path] = dict(arr=arr, negative=negative,
                                    orientation=orientation, size=size)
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
        tooltip = (os.path.abspath(path)
                   + (f"\n{size_text(d['size'], d['orientation'])}" if d.get('size') else "")
                   + ("\nNegative" if d['negative'] else "")
                   + (f"\nRotated {d['orientation'] * 90}\u00b0" if d['orientation'] else ""))
        return (self.make_pixbuf(d['arr'], d['negative'], d['orientation']),
                os.path.basename(path), tooltip,
                "NEGATIVE" if d['negative'] else None)

    # -- right click menu of the roll, and external tools ----------------
    def show_roll_menu(self, path, event):
        menu = Gtk.Menu()
        open_item = Gtk.MenuItem.new_with_label('Open (tags and comment)...')
        open_item.connect('activate', lambda i: self.open_image(path))
        menu.append(open_item)
        if self.tools:
            with_item = Gtk.MenuItem.new_with_label('Open with')
            sub = Gtk.Menu()
            for tool in self.tools:
                it = Gtk.MenuItem.new_with_label(tool['name'])
                it.connect('activate', lambda i, t=tool: self.open_with(t, path))
                sub.append(it)
            with_item.set_submenu(sub)
            menu.append(with_item)
        if path.lower().endswith(xmpmeta.RAW_EXTENSIONS):
            redo = Gtk.MenuItem.new_with_label('Redevelop')
            redo.set_tooltip_text('Start the darktable edits again from the standard '
                                  'development, and make the developed pictures again')
            redo.connect('activate', lambda i: self.redevelop_image(path))
            menu.append(redo)
        menu.append(Gtk.SeparatorMenuItem())
        delete_item = Gtk.MenuItem.new_with_label('Delete...')
        delete_item.connect('activate', lambda i: self.delete_image(path))
        menu.append(delete_item)
        menu.show_all()
        menu.popup_at_pointer(event)

    def last_capture(self):
        return self.roll.last_key()

    def open_with(self, tool, path=None):
        '''Open an image (default: the newest in the roll) with a tool. Making
        the file the tool needs (an export) may take a while: thread.'''
        path = path or self.last_capture()
        if path is None:
            self.status("No image in the roll")
            return

        def work():
            try:
                try:
                    k = xmpmeta.rotation(xmpmeta.read(path)[0])
                except (OSError, xmpmeta.MetaError, subprocess.SubprocessError, ValueError):
                    k = 0
                target = tools.prepare(tool, path, k, self.status)
                argv = tools._argv(tool['command'], file=target, dir=os.path.dirname(path))
                tools.launch(argv)
                self.status(f"Opened {os.path.basename(target)} with {tool['name']}")
            except (tools.ToolError, OSError, subprocess.SubprocessError) as e:
                self.status(f"{tool['name']}: {e}")
        self.status(f"Opening {os.path.basename(path)} with {tool['name']}...")
        threading.Thread(target=work, daemon=True).start()

    def open_directory_in_darktable(self):
        tool = next((t for t in self.tools if t.get('directory')), None)
        if tool is None:
            self.status("darktable was not found")
            return
        try:
            # Make sure that the sidecars carry the rotation tags as darktable edits
            try:
                n = xmpmeta.sync_directory(os.getcwd())
            except OSError:
                n = 0
            tools.open_directory(tool, os.getcwd())
            self.status(f"Opening {os.getcwd()} in {tool['name']}..."
                        + (f" (rotation written to {n} sidecars)" if n else ""))
        except tools.ToolError as e:
            self.status(str(e))

    def redevelop_image(self, path):
        '''Right click > Redevelop: the darktable edits in the sidecar are
        replaced by the standard development and the rotation, and the
        developed pictures are made again. (Needed when darktable has put its
        own, white, default history in the sidecar, or the way of developing
        has changed.)'''
        if xmpmeta.has_own_edits(path):
            ask = Gtk.MessageDialog(
                transient_for=self.window, modal=True,
                message_type=Gtk.MessageType.WARNING,
                text=f"Redevelop {os.path.basename(path)}?")
            ask.format_secondary_text(
                "Its darktable edits will be replaced by the standard development "
                "(black level, white balance, automatic exposure) and the rotation. "
                "The old sidecar is kept as " + os.path.basename(path) + ".xmp.bak.")
            ask.add_button("Cancel", Gtk.ResponseType.CANCEL)
            ask.add_button("Redevelop", Gtk.ResponseType.OK).get_style_context().add_class('destructive-action')
            answer = ask.run()
            ask.destroy()
            if answer != Gtk.ResponseType.OK:
                return

        def work():
            try:
                k = xmpmeta.rotation(xmpmeta.read(path)[0])
                xmpmeta.redevelop_sidecar(path, k)
                tools.clear_developed(path)
            except (OSError, xmpmeta.MetaError, subprocess.SubprocessError, ValueError) as e:
                self.status(f"Could not redevelop {os.path.basename(path)}: {e}")
                return
            self.status(f"Redeveloped {os.path.basename(path)}; in darktable load its "
                        f"sidecar again (history stack > load sidecar file)")
            dialog = self.dialogs.get(path)
            if dialog:
                GLib.idle_add(lambda: dialog.forget_developed(path) or False)
        self.status(f"Redeveloping {os.path.basename(path)}...")
        threading.Thread(target=work, daemon=True).start()

    def delete_image(self, path):
        '''Ask, then move a capture, its sidecar and the files made from it
        to the trash.'''
        files = tools.related_files(path)
        name = os.path.basename(path)
        dialog = Gtk.MessageDialog(
            transient_for=self.window, modal=True,
            message_type=Gtk.MessageType.QUESTION,
            text=f"Delete {name}?")
        dialog.format_secondary_text(
            "These files are moved to the trash:\n" +
            "\n".join(os.path.relpath(f) for f in files))
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        yes = dialog.add_button("Move to trash", Gtk.ResponseType.OK)
        yes.get_style_context().add_class('destructive-action')
        answer = dialog.run()
        dialog.destroy()
        if answer != Gtk.ResponseType.OK:
            return
        failed = []
        for f in files:
            try:
                Gio.File.new_for_path(f).trash(None)
            except GLib.Error as e:
                failed.append((f, e.message))
        if failed:
            # No trash here (e.g. another disk): offer to delete for good
            ask = Gtk.MessageDialog(
                transient_for=self.window, modal=True,
                message_type=Gtk.MessageType.WARNING,
                text="The trash cannot be used here")
            ask.format_secondary_text(
                f"{failed[0][1]}\n\nDelete these files permanently?\n" +
                "\n".join(os.path.relpath(f) for f, _ in failed))
            ask.add_button("Keep them", Gtk.ResponseType.CANCEL)
            ask.add_button("Delete permanently", Gtk.ResponseType.OK).get_style_context().add_class('destructive-action')
            answer = ask.run()
            ask.destroy()
            left = []
            for f, _ in failed:
                try:
                    if answer == Gtk.ResponseType.OK:
                        os.remove(f)
                    else:
                        left.append(f)
                except OSError:
                    left.append(f)
            if left:
                self.status(f"Not deleted: {', '.join(os.path.basename(f) for f in left)}")
                if path in left:
                    return           # the capture itself is still there
        self.log_event(event='delete', target=path, files=files)
        if path in self.dialogs:
            self.dialogs[path].destroy()
        self.roll.remove_image(path)
        self.roll_data.pop(path, None)
        self.status(f"Deleted {name}")

    def open_image(self, path):
        '''Double click in the roll: a window with the image, for editing
        its tags and comment. Previous / Next in it move through the roll.'''
        if path in self.dialogs:
            self.dialogs[path].present()
            return
        self.dialogs[path] = ImageDialog(
            self.window, path, self.dialog_data, self.roll_neighbor,
            on_save=self.save_image_meta,
            on_close=lambda key: self.dialogs.pop(key, None),
            on_switch=self.dialog_switch)

    def roll_neighbor(self, path, delta):
        keys = self.roll.keys()
        try:
            i = keys.index(path) + delta
        except ValueError:
            return None
        return keys[i] if 0 <= i < len(keys) else None

    def dialog_data(self, path):
        '''What the image window needs to show an image of the roll.'''
        d = self.roll_data[path]
        tags, comment = xmpmeta.read(path)
        # A bigger picture than the thumbnail, shown like the viewer showed it
        big = load_embedded(path) if os.path.exists(path) else None
        arr, embedded_size = (d['arr'], None) if big is None else big
        negative = d['negative']
        keys = self.roll.keys()
        # darktable does the negative itself if its history has negadoctor
        try:
            with open(path + '.xmp', encoding='utf-8') as f:
                own_negative = 'negadoctor' in xmpmeta.history_modules(f.read())
        except OSError:
            own_negative = False

        def develop(done):
            def work():
                try:
                    out = tools.develop(path, 'view', self.status)
                    pic = np.asarray(Image.open(out).convert('RGB'))
                    result = (pic, None)
                except Exception as e:          # ToolError, OSError, PIL...
                    result = (None, str(e))
                GLib.idle_add(lambda: done(*result))
            threading.Thread(target=work, daemon=True).start()
        return dict(title=os.path.basename(path),
                    render=lambda k: self.make_pixbuf(arr, negative, k),
                    render_developed=lambda pic, k: self.make_pixbuf(
                        pic, negative and not own_negative, k),
                    develop=develop,
                    orientation=d['orientation'], tags=tags, comment=comment,
                    size=d.get('size'), embedded_size=embedded_size,
                    position=(keys.index(path) + 1, len(keys)))

    def dialog_switch(self, dialog, new):
        '''The image window wants to show another image. Not if that one is
        open in a window of its own.'''
        if new in self.dialogs:
            self.dialogs[new].present()
            return False
        self.dialogs.pop(dialog.key, None)
        self.dialogs[new] = dialog
        return True

    def save_image_meta(self, path, tags, comment):
        xmpmeta.write(path, tags, comment)
        d = self.roll_data[path]
        d['negative'] = xmpmeta.is_negative(tags)
        d['orientation'] = xmpmeta.rotation(tags)
        self.roll.update_image(path, *self.roll_item(path))
        self.status(f"Saved tags and comment of {os.path.basename(path)}")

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
        ("F (shift+f)", "Focus once"),
        ("+ / -", "Exposure compensation up / down (also on the numeric keypad)"),
        ("p / P (shift+p)", "Aperture: stop down (higher f-number) / open up"),
        ("o / O (shift+o)", "ISO up / down (Auto, 100, 125, ...)"),
        ("m", "Toggle live view magnification x1 / x5 (x5 = 1:1 sensor pixels)"),
        ("Arrow keys", "Move the magnified view (with Shift: bigger steps)"),
        ("Home", "Center the magnified view"),
        ("Mouse", "Drag the yellow square in the status bar to move the magnified view"),
        ("c", "Capture a photo (capture_NNN.<camera extension> + preview)"),
        ("r", "Rotate the image"),
        ("n", "Toggle negative / positive"),
        ("h", "Show / hide the histogram (click it: log / linear)"),
        ("d", "Browse, create and pick the film directory that captures go to"),
        ("D (shift+d)", "Open the current directory in darktable"),
        ("i", "Edit the info (title, film stock, notes) of the current directory"),
        ("1", "Reset the frame and capture index to 1"),
        ("Esc", "Quit"),
    ]

    def show_docs(self):
        '''The documentation (README and docs/) in a window; toggles.'''
        if getattr(self, 'docs_window', None):
            self.docs_window.destroy()
            return
        from . import docviewer
        win = docviewer.DocViewer(self.window)
        win.on_close = lambda: setattr(self, 'docs_window', None)
        self.docs_window = win
        win.show_all()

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
        print(msg, flush=True)
        logging.getLogger('film-capture.status').log(
            logging.WARNING if 'error' in msg.lower() or 'fail' in msg.lower()
            else logging.INFO, msg)
        self.last_status = msg
        def show():
            self.statusbar.pop(self.status_ctx)
            self.statusbar.push(self.status_ctx, msg)
            return False
        GLib.idle_add(show)

    def update_state(self):
        '''Show the toggles and counters in the right part of the status bar.'''
        text = (("HDMI  |  " if self.hdmi else "") +
                f"Autofocus: {'on' if self.autofocus else 'off'}  |  "
                f"Negative: {'on' if self.negative else 'off'}  |  "
                f"EV: {'?' if self.exposure_comp is None else self.exposure_comp}  |  "
                f"Last shutter: {self.shutter_text()}  |  "
                f"f/{'?' if self.aperture is None else self.aperture}  |  "
                f"ISO: {'?' if self.iso is None else self.iso}  |  "
                + ("" if self.hdmi else f"Mag: x{self.magnification}  |  ") +
                (f"Pos: {self.zoom_pos[0]},{self.zoom_pos[1]}  |  "
                 if self.magnification > 1 else "") +
                f"Rotation: {self.orientation * 90}\u00b0  |  "
                +
                f"Next: capture {self.capture_id:03d}, frame {self.frame_id:03d}")
        GLib.idle_add(lambda: self.state_label.set_text(text) or False)
        GLib.idle_add(self.controls.sync)
        GLib.idle_add(self.refresh_navmap)

    def shutter_text(self):
        '''The shutter speed of the last capture (from its EXIF).'''
        s = self.session.shutter if hasattr(self, 'session') else None
        return '?' if s is None else (s if '/' in s or s.endswith('"') else f"{s} s")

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
        elif key == Gdk.KEY_p:
            self.change_aperture(+1)
        elif key == Gdk.KEY_P:
            self.change_aperture(-1)
        elif key == Gdk.KEY_o:
            self.change_iso(+1)
        elif key == Gdk.KEY_O:
            self.change_iso(-1)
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
        elif key == Gdk.KEY_h:
            self.toggle_histogram()
        elif key == Gdk.KEY_D:
            self.open_directory_in_darktable()
        elif key == Gdk.KEY_d:
            self.show_directories()
        elif key == Gdk.KEY_i:
            self.show_film_info()
        elif key == Gdk.KEY_1:
            self.reset_index()
        else:
            handled = False
        self.update_state()
        # Returning True stops the event here, so the focused image widget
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
        size = (pixbuf.get_width(), pixbuf.get_height())
        if size != self.view_size:
            self.view_size = size
            self.update_state()
        self.giv.set_pixbuf(pixbuf, keep_view=True)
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
            self.feed_histogram(frame_data)
            # GTK must only be touched from the main thread.
            GLib.idle_add(self.show_pixbuf, self.make_pixbuf(frame_data))
            time.sleep(1.0/15)

        buf.unmap(map_info)

        return Gst.FlowReturn.OK

def main(argv=None):
    '''The film-capture command.'''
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
    parser.add_argument('--aperture', default='5.6', metavar='F',
                        help="f-number set when the camera is opened (default: 5.6, "
                             "the sharpest for a macro lens at 1:1; 'keep' "
                             "leaves the camera as it is)")
    parser.add_argument('--nv2',
                        dest='do_nv2',
                        action='store_true',
                        help='with --hdmi: the dongle delivers NV12 instead of MJPEG')
    parser.add_argument('-C', '--directory',
                        help='the film directory to work in (default: the one used last time)')
    parser.add_argument('--cwd', action='store_true',
                        help='work in the current directory, not the one used last time')
    parser.add_argument('--debug-gphoto', action='store_true',
                        help='write libgphoto2\'s debug output to the log file too '
                             '(large)')
    parser.add_argument('--no-remote', dest='remote', action='store_false',
                        help='do not listen for JSON-RPC 2.0 requests. By default the '
                             'program can be remote controlled (for testing) through a '
                             'Unix socket, $XDG_RUNTIME_DIR/film-capture.sock, or '
                             '--remote-socket. See film-capture-remote')
    parser.add_argument('--remote-socket', metavar='SOCKET',
                        help='path of the remote control socket')
    args = parser.parse_args(argv)

    # Captures go to the current directory. Start in the one of last time.
    if args.directory:
        os.chdir(args.directory)
    elif not args.cwd:
        last = filmdir.load_last_directory()
        if last and os.path.abspath(last) != os.getcwd():
            os.chdir(last)
            print(f"Working in {last} (the directory of last time; --cwd to use "
                  f"the current one)")

    logfile = applog.setup(debug_gphoto=args.debug_gphoto)
    print(f"Log file: {logfile}")

    # Create the GTK application
    app = GTKApp(
      first_idx = args.first_idx,
      hdmi = args.hdmi,
      device = args.device,
      do_nv2 = args.do_nv2,
      autofocus = args.autofocus,
      image_format = args.image_format,
      aperture = None if args.aperture == 'keep' else args.aperture,
      remote_path = (args.remote_socket or remote.default_socket_path()) if args.remote else None
    )

    # Ctrl-C quits cleanly, so that the camera session gets closed
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, app.quit)

    # Run the GTK main loop
    try:
        Gtk.main()
    finally:
        # Close the camera session, which also ends the camera's live view
        app.session.stop()


if __name__ == "__main__":
    main()
