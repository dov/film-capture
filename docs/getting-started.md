# Getting started

## Requirements

- Python 3.11 or newer, on Linux
- GTK 3 and GStreamer with their Python bindings (PyGObject; on Fedora
  `python3-gobject gtk3 gstreamer1-plugins-base gstreamer1-plugins-good`)
- numpy and Pillow
- [python-gphoto2](https://pypi.org/project/gphoto2/) and a libgphoto2 that
  supports your camera. For a new camera that may need a newer libgphoto2 than
  your distribution's. python-gphoto2 from pip uses the system library unless it
  is built against another one.
- pyserial, only for `slide_controller.py` (the slide changer)
- Optional: [darktable](https://www.darktable.org/) (`darktable-cli`) for
  developing, `exiftool`, and GIMP or Krita for the tools menu

## Install and run

```
git clone https://github.com/dov/film-capture
cd film-capture
pip install --user numpy pillow gphoto2   # PyGObject from your distribution
python3 film-capture.py
```

The program holds one python-gphoto2 session to the camera for the whole run, so
no other program (including the `gphoto2` command line) can use the camera while
it runs. At startup the camera is asked to shoot RAW (`--image-format` changes
that) and the aperture is set to f/5.6 (`--aperture F` to change it,
`--aperture keep` to leave the camera as it is).

## Options

| Option | |
|---|---|
| `-C DIR` / `--cwd` | Start in `DIR` / in the current directory (default: the directory used last time) |
| `--hdmi` | Use an HDMI capture dongle for the preview instead of USB live view (1920x1080, no magnification) |
| `--autofocus` | Focus before every capture (autofocus) |
| `--image-format F` | The camera's image format (default `RAW`) |
| `--aperture F` | Aperture at startup, or `keep` |
| `--idx N` | First capture number |
| `--debug-gphoto` | Write libgphoto2's full debug output to the log |
| `--no-remote`, `--remote-socket PATH` | See [remote control](remote-control.md) |

## Configuration

What depends on the camera is set by feature in
`~/.config/film-capture/config.toml` (or the file named by `FILM_CAPTURE_CONFIG`),
so that nothing is tied to a camera model. Copy
[`config.example.toml`](../config.example.toml) and adjust it. Without a file the
features are off:

- `[camera]` `magnify`, `sensor_width`, `sensor_height`, `zoom_factor`: live view
  magnification (a crop of the sensor that the camera can move).
- `[darktable.rawprepare]` `black_level`, `white_level`, `active_left`,
  `active_top`: for raw files that darktable does not know yet (it develops them
  white). See [darktable](darktable.md).

External tools for the tools menu are in `~/.config/film-capture/tools.json`, see
[darktable](darktable.md).

## Log file

Everything shown in the status bar, every camera command with its result or error
(with traceback), and libgphoto2's errors are written to
`~/.local/state/film-capture/film-capture.log` (rotating, 5 MB x 4). Status
messages are also printed on stdout.
