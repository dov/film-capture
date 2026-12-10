# film-capture

**Digitize slides and negatives with a gphoto2-supported camera.**

A keyboard-driven capture station for a camera on a copy stand or light table.
Focus on the grain with a 1:1 live view, expose by the histogram, press `c`, and get
a RAW file with a darktable sidecar, ready to develop.

![film-capture showing a roll of captured slides](docs/screenshot.png)

## Features

- **Live view over USB**, driven by python-gphoto2 in one session held open for
  the whole run, also used for capture, autofocus and exposure.
- **Magnify to focus**: a real 1:1 crop of the sensor, with a map and a yellow
  square to move around the frame. Drag it, or use the arrow keys.
- **Histogram in the live view** with clipping marks, so exposure is decided before
  the shutter, not after.
- **Negatives**: the live view and the roll show the picture as a positive; the
  RAW stays untouched.
- **Straight into darktable**: every capture gets an `.xmp` sidecar with tags,
  comment and rotation (plus basic edits for cameras darktable does not know yet), and darktable, GIMP or Krita open
  on the right file with one key.
- **One directory per film**, with title, stock, format and notes in `film.json`,
  and a roll of thumbnails to review what you shot.
- **Scriptable**: a JSON-RPC server on a Unix socket drives everything the UI does.
  That is how the program is tested; scripts can capture, focus and move the
  magnified view. There is also an interface to a home-built slide changer
  (`film_capture/slide_controller.py`).
- **No camera model hard-coded**: what the camera can do is set by feature in a
  small TOML file.

## Quick start

```
git clone https://github.com/dov/film-capture
cd film-capture
python3 -m venv --system-site-packages .venv   # PyGObject (GTK 3) comes from your distribution
.venv/bin/pip install -e .
.venv/bin/film-capture
```

Connect a camera supported by libgphoto2 (some new cameras need a newer libgphoto2
than your distribution's), put a slide on the light table, press `m` to magnify,
focus, and press `c`. `F1` lists the keys.

## Documentation

- [Getting started](docs/getting-started.md): requirements, install, options, configuration
- [Using film-capture](docs/usage.md): capture, focus, histogram, the roll, film directories
- [darktable, GIMP, Krita](docs/darktable.md): sidecars, development, tools
- [Remote control](docs/remote-control.md): the JSON-RPC interface

The same pages are in the program under Help > Documentation.

## License

GPL-3.0-or-later, see [LICENSE](LICENSE).
