# darktable, GIMP, Krita

film-capture does not develop pictures itself: it prepares each capture for
[darktable](https://www.darktable.org/) and launches your tools on it.

## Sidecars

Every capture gets an `.xmp` sidecar with its tags, its comment, and its rotation
written as darktable's own `flip` edit, so darktable shows the image turned the
same way. darktable only reads a sidecar when it imports the image: for an image
that is already in its library use "history stack > load sidecar file" in the
lighttable. A rotation that you did in darktable yourself is never reset by this
program unless the image had a rotation tag.

`D` (shift+d, Tools > Open directory in darktable, or the toolbar button) first
writes the rotation tags of all sidecars in the directory into darktable's edit
history (for captures made before, or sidecars that darktable rewrote), and then
opens darktable. For an image already in its library, close darktable, press `D`,
and load the sidecar in the lighttable.

The sidecar also gets history hashes that mark it as edited: otherwise darktable
treats the rotation as an automatic default, and the lighttable thumbnail (the
camera's embedded JPEG) stays unrotated.

## Cameras that darktable does not know

If darktable does not know the black level and white balance of a camera, it
develops the raw files white. Set `[darktable.rawprepare]` in `config.toml` (see
`docs/config.example.toml`) and a sidecar that has no edits of yours gets basic edits
too: the black level, the as-shot white balance and an automatic exposure. They are
written when the image is captured and by `D`, and they are the same edits that
the developed view and the exports use. A sidecar that already has other edits is
not touched. One way to find the black level is to compare the colors with the
camera's own JPEG.

"Redevelop" (right click menu) starts the darktable edits of a raw file again from
the standard development and its rotation. The sidecar is kept as `.xmp.bak`, and
you are asked first if it holds edits of your own. Use it when an image is still
white in darktable, or after the way of developing changed; then load the sidecar
again in darktable.

## The developed view

In the image window the radio buttons Embedded JPEG / Developed choose which
picture is shown. Developing takes a couple of seconds, and the embedded JPEG is
shown meanwhile. The developed picture is made without the rotation, which the
window applies itself, and a negative is inverted by the program unless the sidecar
has a negadoctor edit.

## Tools

The tools in the menu are in `~/.config/film-capture/tools.json` (darktable, GIMP and
Krita if installed, when there is no file). Each has a `source`:

- `raw`: the captured file
- `preview`: the camera's full size JPEG embedded in the raw file
- `export`: a 16 bit TIFF developed by `darktable-cli` with the sidecar's edits
  including the rotation, kept in `exports/` of the film directory and made again
  when the edits change

GIMP and Krita use `export` by default. Example:

```
[{"name": "GIMP", "command": "gimp {file}", "source": "preview"},
 {"name": "darktable", "command": "darktable {file}", "directory": "darktable {dir}", "source": "raw"}]
```

Tools > Open last capture with does the same for the newest image in the roll.
