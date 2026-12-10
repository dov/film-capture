# Intro

A project for capturing film and slides.

# Goal

- Written in python
- Image display by `ScrollableImage` (scrollable_image.py), a pure python GTK widget with wheel zoom and pixel peeking
- Preview through hdmi captured by an HDMI to USB dongle, and by gstreamer.
- capture RAW through gphoto
- develop by darktable

# Requirements and install

- Python 3.11 or newer, on Linux
- GTK 3 and GStreamer with their python bindings (PyGObject; on Fedora
  `python3-gobject gtk3 gstreamer1-plugins-base gstreamer1-plugins-good`)
- numpy and Pillow
- [python-gphoto2](https://pypi.org/project/gphoto2/) and a libgphoto2 that
  supports your camera. For a new camera that may need a newer libgphoto2 than
  your distribution's. python-gphoto2 from pip uses the system library unless
  it is built against another one
- pyserial, only for `slide_controller.py` (the slide changer)
- Optional: [darktable](https://www.darktable.org/) (`darktable-cli`) for
  developing, `exiftool`, and GIMP or Krita for the tools menu

```
git clone https://github.com/dov/film-capture
cd film-capture
pip install --user numpy pillow gphoto2   # PyGObject from your distribution
python3 film-capture.py
```

# Configuration

What depends on the camera is set by feature in
`~/.config/film-capture/config.toml` (or the file named by `FILM_CAPTURE_CONFIG`),
so that nothing is tied to a camera model. Copy `config.example.toml` and adjust
it. Without a file the features are off:

- `[camera]` `magnify`, `sensor_width`, `sensor_height`, `zoom_factor`: live view
  magnification (a crop of the sensor that the camera can move).
- `[darktable.rawprepare]` `black_level`, `white_level`, `active_left`,
  `active_top`: for raw files that darktable does not know yet.

# License

GPL-3.0-or-later, see `LICENSE`.

# Running

```
python film-capture.py [options]
```

See Requirements and install, and Configuration, below.

# Preview and capture

By default the preview is the camera's own live view over USB, and the program
holds one python-gphoto2 session to the camera for the whole run, which is also
used for capture, autofocus and exposure compensation. At startup the camera is
asked to shoot RAW (`--image-format` changes that). Live view magnification
(`m`: x1 / x5) is a real crop of the sensor: at x5 it is 1:1 with the sensor
pixels. It is a camera feature that is switched on in `config.toml` (see
Configuration); the camera may accept other zoom levels, but show the same view.
While magnified, a small map in the status bar shows the whole picture (as it was
at x1) with a yellow square for the current view. Drag the square, or click
elsewhere on the map, to move the view; the arrow keys and Home do the same.

A histogram of the live view (red, green, blue) is in the status bar, next to the
map. It shows the frame as the camera sends it (so not inverted in negative mode),
which is what the exposure depends on. Click it to switch between log and linear
scale; a red mark in its top right corner means that over 1 % of the pixels are
clipped at the bright end, a blue one at the dark end. `h`, Edit > Histogram or the
toolbar button hide and show it.

A roll of thumbnails of the captured images (taken from the RAW file's embedded
preview) is shown to the right of the picture. At startup it is filled with the
`capture_*` files that are already in the current folder (the newest 200), with
their negative state from the sidecar.
Double click an image in the roll to open it in a window, where tags and a
comment can be edited (Ctrl+Enter saves). They are stored in the image's .xmp
sidecar file (`dc:subject` and `dc:description`, which darktable reads as tags
and description); the image file itself is never written to. The tag `negative`
marks a negative, and is added automatically when you capture with `n` on. Likewise
`rot90`, `rot180` or `rot270` records that the picture was rotated (counter clockwise)
with `r` at capture; the roll shows it rotated again at startup.
Editing these tags in the dialog changes the roll thumbnail.
The rotation is also written into the sidecar as darktable's own `flip` edit, so
darktable shows the image turned the same way (a rotation tag edited in the dialog
updates it too). darktable reads the sidecar when the image is imported; for an
image that is already in its library use "history stack > load sidecar file" in the
lighttable. A rotation that you did in darktable yourself is never reset by this
program unless the image had a rotation tag.
Pressing `D` first writes the rotation tags of all the sidecars in the directory into
darktable's edit history (for captures made before, or sidecars that darktable
rewrote), and then opens darktable. darktable only reads a sidecar when it imports
the image, and writes its own state back to it; so for an image that is already in
its library, close darktable, press `D` here, and use "load sidecar file" on the
image in the lighttable (or remove it from the library and import it again).
Some cameras are not known to darktable, which develops their raw files white (it has the
wrong black level; see Configuration), so a sidecar that has no edits of the user's gets basic edits too (black level, as-shot
white balance, automatic exposure), written when the image is captured and by `D`
(which does it for the raw files of the whole directory). They are the same edits that
the developed view and the exports use. A sidecar that already has other edits is not
touched. Without this, the image is white when opened in darktable's darkroom.
The sidecar also gets history hashes that mark it as edited: otherwise darktable
treats the rotation as an automatic default, and the lighttable thumbnail (the camera's
embedded JPEG) stays unrotated, though the image is turned when opened. No other program (including
the `gphoto2` command line) can use the camera while the program runs.

# Menus and toolbar

The window has a File / Edit / Help menu bar and a toolbar with the common
actions (capture, autofocus, negative, rotate, magnify, exposure, film
directories and info). Everything is also on the keyboard (F1 lists the keys), and
the menu items show their key. Toggles in the menus and toolbar follow the state
whichever way it is changed. The toolbar does not take the keyboard focus.

# darktable, GIMP, Krita and delete

`D` (shift+d, also Tools > Open directory in darktable and a toolbar button) opens
the current directory in darktable. Right click an image in the roll for a menu:
open (tags and comment), "Open with" a tool, and delete. Delete moves the capture,
its sidecar, its `preview_NNN.jpg` and anything exported from it to the trash
(if the disk has no trash it asks before deleting for good). Tools > Open last
capture with does the same for the newest image in the roll.

"Redevelop" in the same right click menu starts the darktable edits of a raw file again
from the standard development and its rotation (the sidecar is kept as `.xmp.bak`, and
you are asked first if it holds edits of your own), and removes the developed pictures so
that they are made again. Use it when an image is still white in darktable (darktable
puts its own white default history in a sidecar when it opens an image), or after the
way of developing changed. Afterwards load the sidecar again in darktable (history
stack > load sidecar file), since darktable only reads it on import.

The tools are in `~/.config/film-capture/tools.json` (darktable, GIMP and Krita if
installed, without a file). Each has a `source`: `raw` (the captured file),
`preview` (the camera's full size JPEG embedded in the raw file) or
`export` (a 16 bit TIFF developed by `darktable-cli` with the sidecar's edits including the rotation,
kept in `exports/` of the film directory, made again when the edits change).

If darktable does not know the black level and white balance of a camera, it develops
the raw files white. So when `[darktable.rawprepare]` is set in `config.toml`, an image is
developed from a temporary copy of its sidecar to which the missing basics are added (the black level, the
as-shot white balance, automatic exposure) unless the sidecar has its own edit of
those modules; the real sidecar is not changed. The black level was found by
comparing with the camera's JPEG, so colors can be slightly off.

In the image window (double click in the roll) the radio buttons Embedded JPEG /
Developed choose which picture is shown. Developing takes a couple of seconds, and
the embedded JPEG is shown meanwhile. The developed picture is made without the
rotation, which the window applies itself, and a negative is inverted by the program
unless the sidecar has a negadoctor edit. GIMP and Krita use `export` by default. Example:

```
[{"name": "GIMP", "command": "gimp {file}", "source": "preview"},
 {"name": "darktable", "command": "darktable {file}", "directory": "darktable {dir}", "source": "raw"}]
```

# Film directories

Captures, previews and the capture log go to the program's current directory, so
use one directory per set of negative strips (or slides). `d` opens a tree of the
directories (from `/`, opened at the current one) to pick one, or to create a new one
inside the selected directory ("Create and use"); the
roll then shows that directory's captures, and the next capture number continues
after the highest one in it. `i` edits the film info of the current directory
(title, film stock, format, date, owner/source, notes), which is stored as
`film.json` in it. A newly created directory opens the info window right away.
Switching is refused while the camera is busy.
The program starts in the directory that was in use last time (kept in
`~/.config/film-capture/state.json`). `-C DIR` starts in another directory, and
`--cwd` in the current one.

`--hdmi` uses the HDMI capture dongle for the preview instead (1920x1080, but no
magnification). The camera session is the same, but live view is never started.

Unzoomed USB live view frames are small (960x640 on the camera this was
developed with); the camera does that for every program, including its own
software.

# Subgoals

- "Remotely" run darktable


# Remote control (for testing)

The program starts a JSON-RPC 2.0 server on a Unix socket by default
(`$XDG_RUNTIME_DIR/film-capture.sock`, mode 0600; `--remote-socket PATH` changes
it, `--no-remote` turns it off). Requests
and replies are one JSON object per line. All methods run in the GTK thread.

Methods: `ping`, `methods`, `get_state`, `key` (`key` = a GDK key name such as
`c`, `m`, `Left`; optional `shift`), `capture`, `autofocus_frame`,
`toggle_autofocus`, `toggle_negative`, `toggle_histogram`, `step_magnification`,
`change_exposure` (`delta`), `change_aperture` (`delta`: +1 stops down), `change_iso` (`delta`), `set_iso`
(`value`: `Auto` or e.g. `100`; the choices are in `get_state`), `pan` (`sdx`, `sdy`, `big`), `move_view_to`
(`x`, `y`), `rotate`, `reset_index`, `save_frame`, `change_directory` (`path`),
`open_image` (`path`), `screenshot` (`path`, saves the window as a PNG),
`wait_idle` (`timeout`; returns when no camera command is running), `quit`.
Most return the state, as `get_state` does.

Camera commands are asynchronous: call `wait_idle` after `capture`, `m`, etc.

```
./remote-client.py get_state
./remote-client.py capture && ./remote-client.py wait_idle timeout=60
./remote-client.py screenshot path=/tmp/shot.png
```

`remote-client.py` takes `name=value` parameters (JSON values) and uses the
socket in `$FILM_CAPTURE_SOCK`, or the default one.

At startup the aperture is set to f/5.6 (`--aperture F` to change it, `--aperture keep`
to leave the camera as it is). `p` / `P` step it; ISO is `o` / `O`. The status line shows the shutter speed of the
last capture (read from its EXIF): the camera does not report the metered speed
during live view, so the speed of the next capture cannot be known in advance.

# Log file

Everything shown in the status bar, every camera command with its result or error
(with traceback), and libgphoto2's errors are written to
`~/.local/state/film-capture/film-capture.log` (rotating, 5 MB x 4). Status messages
are also printed on stdout. `--debug-gphoto` adds libgphoto2's full debug output.
Over the remote control: `get_log` (`lines`).
