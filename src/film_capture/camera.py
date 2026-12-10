#!/usr/bin/env python3
######################################################################
#  Camera control through python-gphoto2, with ONE session that is held
#  open for the whole run.
#
#  Everything that touches the camera happens in a single thread
#  (CameraSession). Other threads send it commands with submit().
#  While the session is open no other process (e.g. the gphoto2
#  command line) can use the camera.
#
#  What was found to work (on a recent Canon EOS with libgphoto2 2.5.34;
#  the camera features are set in config.toml, see config.py):
#
#   - Live view over USB is started by the first capture_preview().
#     Unzoomed frames are small (960x640), zoomed ones are 1:1 crops.
#   - eoszoom (PTP Zoom, 0x9158) gives the camera's live view
#     magnification (1, 5, 10). It must not be sent within ~0.5 s of
#     live view starting, or the camera answers Device Busy (0x2019).
#   - eoszoomposition ("x,y") moves the magnified view, like the joystick
#     on the camera. x,y is the top-left corner of the crop in SENSOR
#     pixels (sensor_width x sensor_height in config.toml), so it ranges
#     over 0..W-W/zoom_factor, 0..H-H/zoom_factor. The camera clamps
#     values outside that. (Measured by locating the zoomed frame in the
#     unzoomed one.)
#   - A capture inside the live view session works, and the camera
#     drops back to x1 afterwards, so the zoom is sent again.
#   - Capture target must be the card. With sdram libgphoto2 spins in
#     an unbounded wait loop and the camera may hang.
#   - Live view over USB replaces the HDMI output of the camera.
#     With live_view=False the session never starts live view, and the
#     HDMI picture is left alone.
######################################################################

import os
import subprocess
import sys
import queue
import threading
import time

import io
import logging
import traceback

import numpy as np
from PIL import Image
import gphoto2 as gp

from .config import SENSOR_W, SENSOR_H, ZOOM_FACTOR, MAGNIFY, AF_METHOD   # config.toml
ZOOM_MAX_X = SENSOR_W - SENSOR_W // ZOOM_FACTOR
ZOOM_MAX_Y = SENSOR_H - SENSOR_H // ZOOM_FACTOR
ZOOM_CENTER = (ZOOM_MAX_X // 2, ZOOM_MAX_Y // 2)
CAPTURE_MAX_WAIT_S = 30      # wait this long for the camera to report the picture
LIVE_VIEW_SETTLE_S = 0.6     # min time from first frame to the zoom command
AUTOFOCUS_MAX_WAIT_S = 5     # give up waiting for the camera to finish focusing
AUTOFOCUS_MIN_WAIT_S = 0.5   # focusing takes at least this long to start moving
AUTOFOCUS_STABLE_S = 0.4     # the picture must be this long stable...
AUTOFOCUS_STABLE_FRAC = 0.04 # ...within this fraction of its sharpness
AUTOFOCUS_BLIND_WAIT_S = 2.0 # without live view we cannot see: wait this long


log = logging.getLogger('film-capture.camera')


class CameraError(Exception):
    pass


def _sharpness(jpeg):
    '''A number that is larger for a sharper picture: the mean squared
    gradient of a reduced grayscale version of the JPEG.'''
    img = Image.open(io.BytesIO(jpeg))
    img.draft('L', (480, 320))             # fast: decode at reduced size
    a = np.asarray(img.convert('L'), dtype=np.float32)
    return float((np.diff(a, axis=1) ** 2).mean() + (np.diff(a, axis=0) ** 2).mean())


def _exif_shutter(path):
    '''The exposure time the picture was taken with, from its EXIF, e.g.
    "1/160" (None if exiftool is missing or fails).'''
    try:
        out = subprocess.run(['exiftool', '-s3', '-ExposureTime', path],
                             capture_output=True, text=True, timeout=20).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return out or None


def _is_stable(history):
    '''True if the sharpness of the last AUTOFOCUS_STABLE_S seconds of frames
    varied less than AUTOFOCUS_STABLE_FRAC.'''
    if not history:
        return False
    t_end = history[-1][0]
    if t_end - history[0][0] < AUTOFOCUS_STABLE_S:
        return False
    recent = [v for t, v in history if t > t_end - AUTOFOCUS_STABLE_S]
    if len(recent) < 5:
        return False
    return (max(recent) - min(recent)) < AUTOFOCUS_STABLE_FRAC * (sum(recent) / len(recent))


class CameraSession(threading.Thread):
    def __init__(self, live_view=True, image_format='RAW',
                 on_frame=None, on_ready=None, aperture=None):
        '''live_view   : show the USB live view (calls on_frame(jpeg_bytes))
        image_format: value for the camera's "imageformat", e.g. RAW
        aperture    : f-number to set when the camera is opened, e.g. "5.6"
                      (None: leave it as it is)
        on_ready    : called once from the camera thread, with an error
                      string if the camera could not be opened, else None'''
        super().__init__(daemon=True, name='camera')
        self.live_view = live_view
        self.image_format = image_format
        self.wanted_aperture = aperture
        self.aperture_error = None  # why the wanted aperture could not be set
        self.on_frame = on_frame
        self.on_ready = on_ready
        self.commands = queue.Queue()
        self.cam = None
        self.zoom = 1
        self.zoom_pos = ZOOM_CENTER       # wanted position of the zoomed view
        self._zoom_pos_applied = None
        self._pos_lock = threading.Lock()
        self.ev = None              # exposure compensation, e.g. "-0.3"
        self.aperture = None        # f-number as the camera reports it, e.g. "4"
        self.iso = None             # "Auto", "100", "125", ...
        self.shutter = None         # shutter speed of the last capture, e.g. "1/125"
        # (the camera does not report the metered speed while in live view:
        # the property stays at its old value until after the exposure)
        self.iso_choices = []
        self.format = None          # the image format the camera reports
        self.live_started = None    # time of the first live view frame
        self._stopping = False
        self._frame_errors = 0
        self._last_drain = 0.0

    # ---------------------------------------------------------------
    # Interface for other threads
    # ---------------------------------------------------------------
    def submit(self, name, *args, done=None):
        '''Run method _cmd_<name>(*args) in the camera thread.
        done(result, exception) is called from the camera thread.'''
        self.commands.put((name, args, done))

    def move_zoom(self, x, y):
        '''Set the position of the magnified view (top-left corner of the
        crop, in sensor pixels). Does not block: the camera thread applies
        the newest position between live view frames, so holding down a key
        is fine. Returns the clamped position.'''
        pos = (max(0, min(ZOOM_MAX_X, int(x))), max(0, min(ZOOM_MAX_Y, int(y))))
        with self._pos_lock:
            self.zoom_pos = pos
        return pos

    def stop(self, timeout=15):
        '''Ask the thread to finish, which closes the camera session
        (which also ends live view).'''
        self._stopping = True
        if self.is_alive():
            self.join(timeout)

    # ---------------------------------------------------------------
    # Thread
    # ---------------------------------------------------------------
    def run(self):
        try:
            self._open()
        except Exception as e:
            log.error('Opening the camera failed: %s', e, exc_info=True)
            self._close()
            if self.on_ready:
                self.on_ready(f'{e}')
            return
        log.info('Camera open: format %s, EV %s, aperture %s, ISO %s',
                 self.format, self.ev, self.aperture, self.iso)
        if self.on_ready:
            self.on_ready(None)
        try:
            self._loop()
        finally:
            self._close()

    def _open(self):
        try:
            self.cam = gp.Camera()
            self.cam.init()
        except gp.GPhoto2Error as e:
            self.cam = None
            raise CameraError(f'Cannot open the camera: {e}')
        # Without this libgphoto2 may wait forever for the picture
        # (Some cameras, e.g. PowerShots, have neither setting: not fatal.)
        try:
            if self._get('capturetarget') != 'Memory card':
                self._set('capturetarget', 'Memory card')
        except CameraError as e:
            log.warning('Not setting the capture target: %s', e)
        try:
            self._set_image_format()
        except CameraError as e:
            self.format = None
            log.warning('Not setting the image format: %s', e)
        if AF_METHOD:
            try:
                w = self.cam.get_single_config('afmethod')
                log.info('AF method choices: %s',
                         [w.get_choice(i) for i in range(w.count_choices())])
                self._set('afmethod', AF_METHOD)
            except (gp.GPhoto2Error, CameraError) as e:
                log.warning('Not setting the AF method to %s: %s', AF_METHOD, e)
        try:
            self.ev = self._get('exposurecompensation')
        except CameraError:
            self.ev = None
        try:
            self.aperture = self._get('aperture')
        except CameraError:
            self.aperture = None      # e.g. a lens without electronic aperture
        if self.wanted_aperture and self.aperture != self.wanted_aperture:
            try:
                self._set('aperture', self.wanted_aperture)
                self.aperture = self._get('aperture')
            except CameraError as e:
                # Not fatal: e.g. the camera is in a mode where it cannot be set
                self.aperture_error = str(e)
                log.warning('Could not set the aperture to %s: %s',
                            self.wanted_aperture, e)
        try:
            w = self.cam.get_single_config('iso')
            self.iso = w.get_value()
            self.iso_choices = [w.get_choice(i) for i in range(w.count_choices())]
        except gp.GPhoto2Error:
            self.iso = None

    def _set_image_format(self):
        last = None
        for name in ('imageformat', 'imageformatsd'):
            try:
                self._set(name, self.image_format)
                self.format = self._get(name)
                if self.format == self.image_format:
                    return
            except CameraError as e:
                last = e
        raise CameraError(f'Could not set the image format to '
                          f'{self.image_format} (it is {self.format}). {last or ""}')

    def _close(self):
        if self.cam is not None:
            try:
                self.cam.exit()
            except gp.GPhoto2Error:
                pass
            self.cam = None

    def _loop(self):
        while not self._stopping:
            try:
                name, args, done = self.commands.get_nowait()
            except queue.Empty:
                self._idle()
                continue
            result, error = None, None
            t0 = time.time()
            log.info('Command %s%r', name, args)
            try:
                result = getattr(self, '_cmd_' + name)(*args)
                log.info('Command %s done in %.2f s: %r', name,
                         time.time() - t0, result)
            except Exception as e:     # reported to the caller, not fatal
                error = e
                log.error('Command %s failed after %.2f s: %s\n%s', name,
                          time.time() - t0, e, traceback.format_exc())
            if done:
                done(result, error)

    def _idle(self):
        '''One step when there is nothing to do: a live view frame, or
        a short sleep. Events are drained regularly in both cases.'''
        self._apply_zoom_pos()
        self._pump(0.05)

    def _apply_zoom_pos(self, force=False):
        '''Send the wanted zoom position to the camera if it changed.'''
        if not self.live_view or self.zoom == 1:
            return
        with self._pos_lock:
            pos = self.zoom_pos
        if pos == self._zoom_pos_applied and not force:
            return
        try:
            self._set('eoszoomposition', f'{pos[0]},{pos[1]}')
        except CameraError:
            pass                      # don't retry in a tight loop
        self._zoom_pos_applied = pos

    def _pump(self, idle_s):
        if self.live_view:
            self._frame()
        else:
            time.sleep(idle_s)
        now = time.time()
        if now - self._last_drain > 0.5:
            self._drain(0)
            self._last_drain = now

    def _frame(self):
        '''Get one live view frame, pass it on, and return its bytes (None
        if there was no usable frame).'''
        try:
            f = self.cam.capture_preview()
            data = bytes(f.get_data_and_size())
        except gp.GPhoto2Error:
            # Busy etc. while the camera is doing something else
            self._frame_errors += 1
            if self._frame_errors in (1, 20, 200):    # not every frame
                log.warning('Live view frame failed (%d in a row): %s',
                            self._frame_errors, sys.exc_info()[1])
            time.sleep(0.1)
            return None
        # Live view sends empty frames for the first calls, and some junk
        # while the camera is busy. Skip anything that is not a JPEG.
        if not data.startswith(b'\xff\xd8'):
            self._frame_errors += 1
            time.sleep(0.05)
            return None
        self._frame_errors = 0
        if self.live_started is None:
            self.live_started = time.time()
        if self.on_frame:
            try:
                self.on_frame(data)
            except Exception:
                pass        # a bad frame must never stop the camera thread
        return data

    def _drain(self, timeout_ms):
        '''Read pending camera events. libgphoto2 expects them to be read,
        and the camera may answer BUSY to the next command otherwise.'''
        for _ in range(500):
            try:
                ev_type, _data = self.cam.wait_for_event(timeout_ms)
            except gp.GPhoto2Error:
                return
            if ev_type == gp.GP_EVENT_TIMEOUT:
                return

    # ---------------------------------------------------------------
    # Config helpers
    # ---------------------------------------------------------------
    def _get(self, name):
        try:
            return self.cam.get_single_config(name).get_value()
        except gp.GPhoto2Error as e:
            raise CameraError(f'Cannot read {name}: {e}')

    def _set(self, name, value):
        try:
            w = self.cam.get_single_config(name)
            w.set_value(value)
            self.cam.set_single_config(name, w)
        except (gp.GPhoto2Error, TypeError) as e:
            raise CameraError(f'Cannot set {name}={value}: {e}')

    # ---------------------------------------------------------------
    # Commands (run in the camera thread)
    # ---------------------------------------------------------------
    def _cmd_set_zoom(self, level):
        '''Live view magnification: 1 or the configured zoom factor.'''
        if not self.live_view:
            raise CameraError('Magnification needs the USB live view')
        # Zoom right after live view started gets Device Busy
        if self.live_started is not None:
            wait = self.live_started + LIVE_VIEW_SETTLE_S - time.time()
            if wait > 0:
                time.sleep(wait)
        self._set('eoszoom', str(level))
        self.zoom = level
        self._apply_zoom_pos(force=True)
        return level

    def _step_choice(self, name, delta):
        '''Move the config <name> by delta places in its list of choices
        (clamped at the ends). Returns the new value.'''
        try:
            w = self.cam.get_single_config(name)
            cur = w.get_value()
            choices = [w.get_choice(i) for i in range(w.count_choices())]
        except gp.GPhoto2Error as e:
            raise CameraError(f'Cannot read {name}: {e}')
        if cur not in choices:
            raise CameraError(f'Unexpected {name} {cur!r}')
        new = choices[max(0, min(len(choices) - 1, choices.index(cur) + delta))]
        if new != cur:
            self._set(name, new)
        return new

    def _cmd_step_ev(self, delta):
        '''Move the exposure compensation by delta steps (1/3 EV).
        Returns the new value, e.g. "-0.3".'''
        self.ev = self._step_choice('exposurecompensation', delta)
        return self.ev

    def _cmd_step_aperture(self, delta):
        '''Move the aperture by delta steps (1/3 stop); positive = a higher
        f-number (stopped down). Returns the new f-number, e.g. "4". The
        camera must be in a mode where the aperture can be set (Av or M).'''
        self.aperture = self._step_choice('aperture', delta)
        return self.aperture

    def _cmd_step_iso(self, delta):
        '''Move the ISO delta places in the camera's list (Auto, 100, 125, ...).'''
        self.iso = self._step_choice('iso', delta)
        return self.iso

    def _cmd_set_iso(self, value):
        '''Set the ISO to one of the camera's choices, e.g. "Auto" or "100".'''
        value = str(value)
        match = [c for c in self.iso_choices if c.lower() == value.lower()]
        if not match:
            raise CameraError(f'ISO {value!r} is not one of {self.iso_choices}')
        self._set('iso', match[0])
        self.iso = match[0]
        return self.iso

    def _cmd_autofocus(self):
        '''Autofocus once, and return when it seems to be done (returns the
        seconds it took). The session stays open, which autofocus needs.

        The camera sends no "focus done" event: the only property that
        changed during focusing in a USB trace (0xd1b7) stays silent when the
        scene is already in focus. So the end is detected in the live view:
        focusing is over when the sharpness of the picture has stopped
        changing. Without live view we just wait AUTOFOCUS_BLIND_WAIT_S.'''
        self._set('autofocusdrive', 1)
        t0 = time.time()
        history = []                       # (time, sharpness)
        while True:
            waited = time.time() - t0
            if waited > AUTOFOCUS_MAX_WAIT_S:
                break
            if self.live_view:
                data = self._frame()
                if data is not None:
                    history.append((time.time(), _sharpness(data)))
                self._drain(0)
                if waited >= AUTOFOCUS_MIN_WAIT_S and _is_stable(history):
                    break
            else:
                time.sleep(0.05)
                self._drain(0)
                if waited >= AUTOFOCUS_BLIND_WAIT_S:
                    break
        try:
            self._set('cancelautofocus', 1)
        except CameraError:
            pass
        return time.time() - t0

    def _take_picture(self):
        '''Release the shutter and return the CameraFilePath of the picture.

        libgphoto2's capture() half-presses WITH autofocus first, and refuses
        to take the picture ("Auto-Focus failed, could not capture", seen as
        "[-1] Unspecified error") when the camera cannot focus, even when the
        program did not ask for autofocus. The program does its own focusing
        (_cmd_autofocus), so on Canon EOS cameras the shutter is released
        with the camera's autofocus disabled ("Press Full MF"), and the
        picture is waited for as an event. Other cameras use capture().'''
        try:
            self.cam.get_single_config('eosremoterelease')
        except gp.GPhoto2Error:
            return self.cam.capture(gp.GP_CAPTURE_IMAGE)
        self._drain(0)
        self._set('eosremoterelease', 'Press Full MF')
        try:
            self._set('eosremoterelease', 'Release')
        except CameraError as e:
            log.warning('Releasing the shutter failed: %s', e)
        deadline = time.time() + CAPTURE_MAX_WAIT_S
        while time.time() < deadline:
            ev_type, data = self.cam.wait_for_event(500)
            if ev_type == gp.GP_EVENT_FILE_ADDED:
                return data
        raise CameraError(f'The camera did not report a picture within '
                          f'{CAPTURE_MAX_WAIT_S} s')

    def _cmd_capture(self, stem, autofocus=False):
        '''Take a picture, download it to <stem>.<extension of the camera
        file> and delete it from the card.

        Returns (local_path, camera_path, shutter speed used, from the EXIF)'''
        try:
            if autofocus:
                self._cmd_autofocus()
            try:
                path = self._take_picture()
            except gp.GPhoto2Error as e:
                raise CameraError(f'Capture failed: {e}')
            camera_path = f'{path.folder}/{path.name}'
            local = stem + os.path.splitext(path.name)[1]
            try:
                f = self.cam.file_get(path.folder, path.name,
                                      gp.GP_FILE_TYPE_NORMAL)
                f.save(local)
            except gp.GPhoto2Error as e:
                raise CameraError(f'Download of {camera_path} failed '
                                  f'(it is still on the card): {e}')
            try:
                self.cam.file_delete(path.folder, path.name)
            except gp.GPhoto2Error as e:
                raise CameraError(f'Saved {local}, but could not delete '
                                  f'{camera_path} from the card: {e}')
            self.shutter = _exif_shutter(local)
            return local, camera_path, self.shutter
        finally:
            # The camera keeps working for a while after the exposure
            # (events), and drops back to x1.
            self._drain(500)
            if self.live_view and self.zoom != 1:
                try:
                    self._set('eoszoom', str(self.zoom))
                    self._apply_zoom_pos(force=True)
                except CameraError:
                    self.zoom = 1


if __name__ == '__main__':
    # Simple test: open the camera, take a picture, close.
    import argparse
    parser = argparse.ArgumentParser(description='test the camera')
    parser.add_argument('stem', nargs='?', default='capture_test')
    parser.add_argument('--no-live-view', dest='live_view', action='store_false')
    args = parser.parse_args()
    frames = [0]
    ready = threading.Event()
    err = []
    def _ready(e):
        err.append(e)
        ready.set()
    s = CameraSession(live_view=args.live_view,
                      on_frame=lambda d: frames.__setitem__(0, frames[0] + 1),
                      on_ready=_ready)
    s.start()
    ready.wait(30)
    if err[0]:
        raise SystemExit(err[0])
    print(f'image format: {s.format}, EV: {s.ev}')
    time.sleep(1)
    out = []
    ev = threading.Event()
    t0 = time.time()
    s.submit('capture', args.stem, done=lambda r, e: (out.append((r, e)), ev.set()))
    ev.wait(120)
    print(out[0], f'{time.time() - t0:.1f} s, live view frames so far: {frames[0]}')
    s.stop()
