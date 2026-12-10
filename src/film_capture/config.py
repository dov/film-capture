'''Camera features and per-camera settings, from a TOML file.

The file is ~/.config/film-capture/config.toml (or the path in the environment
variable FILM_CAPTURE_CONFIG). See docs/config.example.toml. Without it, or for any
key that is missing, a feature is off: nothing here depends on the model of
the camera, only on what the camera can do.
'''
import os
import tomllib

CONFIG_FILE = os.environ.get('FILM_CAPTURE_CONFIG') or os.path.join(
    os.environ.get('XDG_CONFIG_HOME') or os.path.expanduser('~/.config'),
    'film-capture', 'config.toml')


def _load():
    try:
        with open(CONFIG_FILE, 'rb') as f:
            return tomllib.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise SystemExit(f'{CONFIG_FILE}: {e}')


_data = _load()
camera = _data.get('camera', {})

# Live view magnification (a crop of the sensor that the camera can move
# around). Needs the sensor size, to move and draw the view.
SENSOR_W = int(camera.get('sensor_width', 6000))
SENSOR_H = int(camera.get('sensor_height', 4000))
ZOOM_FACTOR = int(camera.get('zoom_factor', 5))
MAGNIFY = bool(camera.get('magnify', False))

# The camera's autofocus area, by the name of its choice in the libgphoto2
# config entry "afmethod" (e.g. "WholeAreaAF"; the choices are logged when
# the camera is opened). None leaves the camera as it is.
AF_METHOD = camera.get('af_method')

# For raw files that darktable does not know yet (it develops them white):
# the black level and active area to develop them with. None if not given.
rawprepare = _data.get('darktable', {}).get('rawprepare')
