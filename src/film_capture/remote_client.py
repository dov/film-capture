'''Command line client for the film-capture JSON-RPC server (on by default; film-capture --no-remote turns it off).

  film-capture-remote get_state
  film-capture-remote key key=c
  film-capture-remote wait_idle timeout=60
  film-capture-remote screenshot path=/tmp/shot.png
  film-capture-remote methods

Parameters are name=value; the value is parsed as JSON if possible, else a string.
'''
import json
import socket
import sys
import os


def default_socket_path():
    base = os.environ.get('XDG_RUNTIME_DIR')
    return os.path.join(base, 'film-capture.sock') if base \
        else f'/tmp/film-capture-{os.getuid()}.sock'


def call(method, params=None, path=None):
    s = socket.socket(socket.AF_UNIX)
    s.connect(path or os.environ.get('FILM_CAPTURE_SOCK') or default_socket_path())
    f = s.makefile('rwb')
    f.write(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method,
                        'params': params or {}}).encode() + b'\n')
    f.flush()
    return json.loads(f.readline())


def main(argv=None):
    argv = sys.argv if argv is None else argv
    if len(argv) < 2:
        sys.exit(__doc__)
    params = {}
    for a in argv[2:]:
        k, _, v = a.partition('=')
        try:
            params[k] = json.loads(v)
        except ValueError:
            params[k] = v
    try:
        reply = call(argv[1], params)
    except (FileNotFoundError, ConnectionRefusedError):
        sys.exit("film-capture is not running (or started with --no-remote)")
    if 'error' in reply:
        sys.exit(f"Error {reply['error']['code']}: {reply['error']['message']}")
    print(json.dumps(reply['result'], indent=2))


if __name__ == '__main__':
    main()
