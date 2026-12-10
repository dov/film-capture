'''Logging for film-capture: everything that is shown in the status bar, every
camera command with its result or error (with traceback), and, with --debug-gphoto,
libgphoto2's own debug output. Written to a rotating file that survives the run.'''
import logging
import logging.handlers
import os

LOG_FILE = os.path.join(
    os.environ.get('XDG_STATE_HOME') or os.path.expanduser('~/.local/state'),
    'film-capture', 'film-capture.log')


def setup(debug_gphoto=False, path=None):
    path = path or LOG_FILE
    os.makedirs(os.path.dirname(path), exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        path, maxBytes=5_000_000, backupCount=3, encoding='utf-8')
    handler.setFormatter(logging.Formatter(
        '%(asctime)s.%(msecs)03d %(levelname)-7s %(name)s: %(message)s',
        '%Y-%m-%d %H:%M:%S'))
    root = logging.getLogger('film-capture')
    root.setLevel(logging.DEBUG)
    root.addHandler(handler)
    root.info('---- film-capture started (pid %d, cwd %s)', os.getpid(), os.getcwd())
    # libgphoto2's messages: errors and warnings always, everything on request
    import gphoto2 as gp
    gp.use_python_logging(mapping={
        gp.GP_LOG_ERROR: logging.ERROR,
        gp.GP_LOG_VERBOSE: logging.INFO,
        gp.GP_LOG_DEBUG: logging.DEBUG,
        gp.GP_LOG_DATA: logging.DEBUG - 5})
    lg = logging.getLogger('gphoto2')
    lg.setLevel(logging.DEBUG if debug_gphoto else logging.WARNING)
    lg.addHandler(handler)
    lg.propagate = False
    root.info('libgphoto2 %s, log file %s', gp.gp_library_version(0)[0], path)
    return path


def tail(lines=100, path=None):
    '''The last lines of the log file, as a list of strings.'''
    path = path or LOG_FILE
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            return [l.rstrip('\n') for l in f.readlines()[-lines:]]
    except OSError:
        return []
