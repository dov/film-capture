#!/usr/bin/env python3
######################################################################
#  External programs to open captured images with (darktable, GIMP,
#  Krita, ...). The list is in ~/.config/film-capture/tools.json, e.g.
#
#    [{"name": "GIMP", "command": "gimp {file}", "source": "export"},
#     {"name": "darktable", "command": "darktable {file}",
#      "directory": "darktable {dir}", "source": "raw"}]
#
#  command    run with {file} replaced (a string, or a list of arguments)
#  directory  optional: how to open a whole directory ({dir})
#  source     which file the program gets:
#               raw      the captured file itself
#               preview  the JPEG preview embedded in the raw file
#               export   a full quality TIFF developed by darktable-cli,
#                        with the sidecar's edits (rotation, ...), kept in
#                        the "exports" folder of the film directory
#  Without a config file darktable, GIMP and Krita are offered, if they
#  are installed.
######################################################################

import json
import os
import shlex
import shutil
import subprocess
import struct
import tempfile

import xmpmeta

CONFIG = os.path.join(os.path.expanduser('~'), '.config', 'film-capture', 'tools.json')
CACHE = os.path.join(os.path.expanduser('~'), '.cache', 'film-capture', 'darktable')
EXPORTS = 'exports'
RAW_EXTENSIONS = ('.cr3', '.cr2')

DEFAULTS = [
    {'name': 'darktable', 'command': 'darktable {file}',
     'directory': 'darktable {dir}', 'source': 'raw'},
    {'name': 'GIMP', 'command': 'gimp {file}', 'source': 'export'},
    {'name': 'Krita', 'command': 'krita {file}', 'source': 'export'},
]


class ToolError(Exception):
    pass


def _argv(command, **values):
    args = shlex.split(command) if isinstance(command, str) else list(command)
    return [a.format(**values) for a in args]


def load_tools():
    '''The tools whose program is installed, as dicts.'''
    try:
        with open(CONFIG, encoding='utf-8') as f:
            tools = json.load(f)
    except (OSError, ValueError):
        tools = DEFAULTS
    found = []
    for t in tools:
        try:
            if shutil.which(_argv(t['command'], file='x', dir='x')[0]):
                found.append(t)
        except (KeyError, TypeError, ValueError, IndexError):
            continue
    return found


def launch(argv):
    '''Start a program that goes on after this one.'''
    try:
        subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as e:
        raise ToolError(f"Could not start {argv[0]}: {e}")


def open_directory(tool, directory):
    command = tool.get('directory')
    if not command:
        raise ToolError(f"{tool['name']} has no directory command")
    launch(_argv(command, dir=directory, file=directory))


def _newer(target, *sources):
    try:
        t = os.path.getmtime(target)
        return all(os.path.getmtime(s) <= t for s in sources if os.path.exists(s))
    except OSError:
        return False


def embedded_jpeg(path):
    '''The bytes of the biggest JPEG in a raw file: the camera's full size
    one (JpgFromRaw, 6960x4640 for the the camera) or else the preview.'''
    for tag in ('-JpgFromRaw', '-PreviewImage'):
        try:
            data = subprocess.run(['exiftool', '-b', tag, path],
                                  capture_output=True, timeout=60).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        if data[:2] == b'\xff\xd8':
            return data
    return None


def prepare(tool, path, rotation=0, status=lambda m: None):
    '''The file to give the tool for the image at path (this may take a while,
    so call it from a thread). rotation: counter clockwise quarter turns,
    for the preview.'''
    source = tool.get('source', 'raw')
    if source == 'raw' or not path.lower().endswith(RAW_EXTENSIONS):
        return path
    folder = os.path.join(os.path.dirname(path), EXPORTS)
    stem = os.path.splitext(os.path.basename(path))[0]
    sidecar = path + '.xmp'
    if source == 'preview':
        out = os.path.join(folder, stem + '-preview.jpg')
        if not _newer(out, path, sidecar):
            os.makedirs(folder, exist_ok=True)
            data = embedded_jpeg(path)
            if not data:
                raise ToolError('No preview in ' + os.path.basename(path))
            with open(out, 'wb') as f:
                f.write(data)
            if rotation % 4:
                from PIL import Image
                im = Image.open(out)
                im.transpose({1: Image.ROTATE_90, 2: Image.ROTATE_180,
                              3: Image.ROTATE_270}[rotation % 4]).save(out, quality=95)
        return out
    if source == 'export':
        return develop(path, 'tif', status)
    raise ToolError(f"Unknown source {source!r} for {tool['name']}")


DEVELOP_VERSION = 3          # change when the way of developing changes (the cache is stale)

# darktable 5.6 does not know the black level and the white balance of the
# the camera, and develops its raw files white (the black frame of
# a slide comes out white too). Without edits of these modules in the
# sidecar, they are added to the temporary sidecar that an image is
# developed with. The black level (512 of 14 bits) was found by comparing the
# colors with those of the JPEG that the camera makes; the active area
# (72, 38) is from darktable's own history of such a file.
def _rawprepare(left, top, black, white):
    return ('rawprepare', 2, (struct.pack('<iiii', left, top, 0, 0) +
                              struct.pack('<HHHHH', black, black, black, black, white) +
                              bytes(6)).hex())


RAWPREPARE = {
    'the camera': _rawprepare(72, 38, 512, 16383),
}
# exposure in the automatic mode, which puts the brightest 1 % of the picture
# at -1 EV (mode 1, black -0.000244, exposure (computed), percentile 99,
# target level -1 EV, compensate the exposure bias)
AUTO_EXPOSURE = ('exposure', 6, struct.pack('<i', 1).hex() + '000080b9' +
                 struct.pack('<fff', 0.0, 99.0, -1.0).hex() + struct.pack('<i', 1).hex())


def baseline_modules(path):
    '''Edits that darktable needs for a raw file to come out right, if the
    history has none of them: (operation, modversion, params) list.'''
    modules = []
    try:
        r = subprocess.run(['exiftool', '-j', '-Model', '-WB_RGGBLevelsAsShot', path],
                           capture_output=True, timeout=30)
        info = json.loads(r.stdout.decode('utf-8', 'replace'))[0]
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        info = {}
    if info.get('Model') in RAWPREPARE:
        modules.append(RAWPREPARE[info['Model']])
    try:
        red, g1, g2, blue = [int(v) for v in str(info['WB_RGGBLevelsAsShot']).split()]
        g = (g1 + g2) / 2
        params = struct.pack('<ffffi', red / g, 1.0, blue / g, 1.0, 0).hex()
        modules.append(('temperature', 4, params))
    except (KeyError, ValueError):
        pass
    modules.append(AUTO_EXPOSURE)
    return modules


def develop(path, kind, status=lambda m: None):
    '''Develop a raw file with darktable-cli, using its sidecar (and the
    additions of baseline_modules()). The sidecar itself is not touched.
    kind "tif": a 16 bit TIFF, rotated as the sidecar says, for other programs.
    kind "view": a JPEG of at most 2400 pixels, not rotated, for looking at.
    The result is in the exports folder, and is reused while it is current.
    Returns its path. Call it from a thread: it takes some seconds.'''
    folder = os.path.join(os.path.dirname(path), EXPORTS)
    stem = os.path.splitext(os.path.basename(path))[0]
    sidecar = path + '.xmp'
    text = ''
    if os.path.exists(sidecar):
        with open(sidecar, encoding='utf-8') as f:
            text = f.read()
    if kind == 'tif':
        out = os.path.join(folder, stem + '.tif')
        flip, size, options = None, [], ['--conf', 'plugins/imageio/format/tiff/bpp=16']
    else:
        out = os.path.join(folder, stem + '-view.jpg')
        flip, size, options = 0, ['--width', '2400', '--height', '2400'], \
            ['--conf', 'plugins/imageio/format/jpeg/quality=95']
    # What the picture depends on: the edits (and the rotation, for the TIFF)
    # and how we develop (DEVELOP_VERSION)
    signature = f"{DEVELOP_VERSION}:" + xmpmeta.history_signature(text, with_flip=flip is None)
    try:
        with open(out + '.key') as f:
            if f.read() == signature and _newer(out, path):
                return out
    except OSError:
        pass
    if not shutil.which('darktable-cli'):
        raise ToolError('darktable-cli is needed to develop')
    status(f"Developing {os.path.basename(path)} with darktable-cli...")
    os.makedirs(folder, exist_ok=True)
    os.makedirs(CACHE, exist_ok=True)
    try:
        edited = xmpmeta.development_sidecar(text, baseline_modules(path), flip)
    except xmpmeta.MetaError as e:
        raise ToolError(str(e))
    ext = os.path.splitext(out)[1]
    with tempfile.TemporaryDirectory() as tmp:
        # Work on copies: darktable-cli writes to the sidecar
        raw = os.path.join(tmp, os.path.basename(path))
        os.symlink(os.path.abspath(path), raw)
        xmp = raw + '.xmp'
        with open(xmp, 'w', encoding='utf-8') as f:
            f.write(edited)
        result = os.path.join(tmp, 'result' + ext)
        # (the size is an option of darktable-cli, the rest are darktable's own)
        r = subprocess.run(['darktable-cli', raw, xmp, result] + size +
                           ['--core', '--configdir', CACHE, '--library', ':memory:'] + options,
                           capture_output=True, timeout=600)
        produced = [os.path.join(tmp, n) for n in os.listdir(tmp) if n.endswith(ext)]
        if r.returncode != 0 or not produced:
            raise ToolError('darktable-cli failed: ' +
                            r.stderr.decode('utf-8', 'replace').strip()[-200:])
        shutil.move(produced[0], out)
    with open(out + '.key', 'w') as f:
        f.write(signature)
    return out


def related_files(path):
    '''Everything that belongs to a capture: the sidecar, its preview
    (capture_NNN -> preview_NNN.jpg) and the files made from it.'''
    import re
    folder, name = os.path.split(path)
    stem = os.path.splitext(name)[0]
    files = [path, path + '.xmp',
             os.path.join(folder, EXPORTS, stem + '.tif'),
             os.path.join(folder, EXPORTS, stem + '-preview.jpg'),
             os.path.join(folder, EXPORTS, stem + '-view.jpg'),
             os.path.join(folder, EXPORTS, stem + '-view.jpg.key'),
             os.path.join(folder, EXPORTS, stem + '.tif.key')]
    m = re.match(r'capture_(\d+)', name)
    if m:
        files.append(os.path.join(folder, f'preview_{m.group(1)}.jpg'))
    return [f for f in files if os.path.exists(f)]
