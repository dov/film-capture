# Using film-capture

Press **F1** in the program for the keyboard shortcuts. Everything is on the
keyboard, the menus show their key, and toggles in the menus and toolbar follow
the state however it is changed.

## Preview and capture

The preview is the camera's own live view over USB. `c` captures a RAW file into
the current directory as `capture_NNN.CR3` (the extension is the camera's) with an
`.xmp` sidecar and a `preview_NNN.jpg`; the number continues after the highest one
there. The status line shows the shutter speed of the last capture (read from its
EXIF): the camera does not report the metered speed during live view.

- **Focus**: `F` (the Focus button) focuses once; `a` (the Autofocus toggle) focuses before every capture.
  The camera focuses with its own autofocus area and mode (set on the camera).
  Focusing needs contrast: if the picture is far out of focus, focus roughly by
  hand first.
- **Exposure**: compensation `+` / `-`, aperture `p` / `P`, ISO `o` / `O` (also in the toolbar).
- **Negative**: `n` shows the live view as a positive; captures made with it on are
  tagged `negative`. `r` rotates the picture in steps of 90 degrees (recorded as a tag).

## Magnify, for focusing

`m` toggles live view magnification x1 / x5. At x5 the view is a real 1:1 crop of
the sensor, so you can focus on the grain. While magnified, a small map in the
status bar shows the whole picture (as it was at x1) with a yellow square for the
current view. Drag the square, or click elsewhere on the map, to move the view;
the arrow keys (with Shift: bigger steps) and Home do the same. Magnification is a
camera feature that is switched on in `config.toml` (see
[getting started](getting-started.md#configuration)).

## Histogram

A histogram of the live view (red, green, blue) is in the status bar next to the
map. It shows the frame as the camera sends it (so not inverted in negative mode),
which is what the exposure depends on. Click it to switch between log and linear
scale; a red mark in its top right corner means that over 1 % of the pixels are
clipped at the bright end, a blue one at the dark end. `h` shows and hides it.

## The roll and the image window

A roll of thumbnails (from the RAW files' embedded previews) is shown to the right
of the picture. At startup it is filled with the `capture_*` files that are already
in the directory (the newest 200).

Double click an image to open it in a window with the embedded JPEG or the
developed picture, where tags and a comment can be edited (Ctrl+Enter saves).
They are stored in the image's `.xmp` sidecar (`dc:subject` and `dc:description`,
which darktable reads as tags and description); the image file itself is never
written to. The tag `negative` marks a negative, and `rot90`, `rot180`, `rot270`
that the picture was rotated counter clockwise.

Right click an image for a menu: open, "Open with" a tool, redevelop and delete.
Delete moves the capture, its sidecar, preview and exports to the trash (if the
disk has no trash it asks before deleting for good).

## Film directories

Use one directory per set of negative strips (or slides). `d` opens a tree of
directories to pick one, or to create a new one ("Create and use"); the roll then
shows that directory's captures. `i` edits the film info (title, film stock, format,
date, owner/source, notes), stored as `film.json` in the directory. The program
starts in the directory used last time (kept in `~/.config/film-capture/state.json`).
Switching is refused while the camera is busy.

Next: [darktable and other tools](darktable.md).
