# Intro

A project for capturing film and slides.

# Goal

- Written in python
- Image display by gir binding to the giv image viewer
- Preview through hdmi captured by an HDMI to USB dongle, and by gstreamer.
- capture RAW through gphoto
- develop by darktable

# Running

Use the wrapper script:

```
./run-film-capture.sh [film-capture.py options]
```

It sets `GI_TYPELIB_PATH` and `LD_LIBRARY_PATH` so Python can find the Giv
typelib and `libgiv.so` (default `/home/dov/github/giv-widgets`), then runs
`film-capture.py`. Without them, `film-capture.py` fails with
`Failed to load shared library 'libgiv.so'`. To use a different Giv build:

```
GIV_DIR=/other/path ./run-film-capture.sh
```

# Preview and capture

By default the preview is the camera's own live view over USB, and the program
holds one python-gphoto2 session to the camera for the whole run, which is also
used for capture, autofocus and exposure compensation. At startup the camera is
asked to shoot RAW (`--image-format` changes that). Live view magnification
(`m`: x1 / x5) is a real crop of the sensor: at x5 it is 1:1 with the sensor
pixels (1392 of 6960). The camera also accepts x10 over USB, but shows the same
view as x5.
While magnified, a small map in the status bar shows the whole picture (as it was
at x1) with a yellow square for the current view. Drag the square, or click
elsewhere on the map, to move the view; the arrow keys and Home do the same.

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
Editing these tags in the dialog changes the roll thumbnail. No other program (including
the `gphoto2` command line) can use the camera while the program runs.

# Menus and toolbar

The window has a File / Edit / Help menu bar and a toolbar with the common
actions (capture, autofocus, negative, rotate, magnify, exposure, film
directories and info). Everything is also on the keyboard (F1 lists the keys), and
the menu items show their key. Toggles in the menus and toolbar follow the state
whichever way it is changed. The toolbar does not take the keyboard focus.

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

`--hdmi` uses the HDMI capture dongle for the preview instead (1920x1080, but no
magnification). The camera session is the same, but live view is never started.

Unzoomed USB live view frames are only 960x640 (zoomed: 1392x928). The camera
does that for every program, including EOS Utility.

# Subgoals

- "Remotely" run darktable

