# Remote control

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
film-capture-remote get_state
film-capture-remote capture && film-capture-remote wait_idle timeout=60
film-capture-remote screenshot path=/tmp/shot.png
```

`film-capture-remote` takes `name=value` parameters (JSON values) and uses the
socket in `$FILM_CAPTURE_SOCK`, or the default one.

At startup the aperture is set to f/5.6 (`--aperture F` to change it, `--aperture keep`
to leave the camera as it is). `p` / `P` step it; ISO is `o` / `O`. The status line shows the shutter speed of the
last capture (read from its EXIF): the camera does not report the metered speed
during live view, so the speed of the next capture cannot be known in advance.

Over the remote control `get_log` (`lines`) returns the end of the [log file](getting-started.md#log-file).
