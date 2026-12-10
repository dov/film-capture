'''A JSON-RPC 2.0 server for remote controlling film-capture, for testing.

Transport: a Unix domain socket, one JSON request per line, one JSON response
per line (newline delimited). Several requests may be sent on one connection.
The socket is user-private (mode 0600). Default path:
$XDG_RUNTIME_DIR/film-capture.sock (or /tmp/film-capture-<uid>.sock).

The methods live in the application (see GTKApp.rpc_methods); this module only
does the transport and runs every method in the GTK main thread.
'''
import json
import os
import socket
import threading
import time
from gi.repository import GLib


def default_socket_path():
    base = os.environ.get('XDG_RUNTIME_DIR')
    if base:
        return os.path.join(base, 'film-capture.sock')
    return f'/tmp/film-capture-{os.getuid()}.sock'


class RpcError(Exception):
    def __init__(self, message, code=-32000):
        super().__init__(message)
        self.code = code


class RemoteServer:
    def __init__(self, path, methods):
        '''methods: name -> callable(**params), called in the GTK thread.
        A method named in `threaded` (see wait_idle) may be registered with
        add_threaded(); those run in the connection thread.'''
        self.path = path
        self.methods = dict(methods)
        self.threaded = {}
        self.sock = None

    def add_threaded(self, name, fn):
        self.threaded[name] = fn

    def start(self):
        if os.path.exists(self.path):
            # Refuse to take over a socket that is alive
            probe = socket.socket(socket.AF_UNIX)
            try:
                probe.connect(self.path)
                raise RuntimeError(f"Another film-capture is listening on {self.path}")
            except (ConnectionRefusedError, FileNotFoundError):
                os.unlink(self.path)
            finally:
                probe.close()
        self.sock = socket.socket(socket.AF_UNIX)
        old = os.umask(0o177)
        try:
            self.sock.bind(self.path)
        finally:
            os.umask(old)
        self.sock.listen(4)
        threading.Thread(target=self.accept_loop, daemon=True).start()

    def stop(self):
        if self.sock:
            self.sock.close()
            self.sock = None
        try:
            os.unlink(self.path)
        except OSError:
            pass

    def accept_loop(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except (OSError, AttributeError):
                return
            threading.Thread(target=self.serve, args=(conn,), daemon=True).start()

    def serve(self, conn):
        with conn, conn.makefile('rwb') as f:
            for line in f:
                if not line.strip():
                    continue
                reply = self.handle(line)
                if reply is not None:
                    f.write(json.dumps(reply).encode() + b'\n')
                    f.flush()

    def handle(self, line):
        try:
            req = json.loads(line)
        except ValueError:
            return self.error(None, -32700, 'Parse error')
        if not isinstance(req, dict) or 'method' not in req:
            return self.error(None, -32600, 'Invalid request')
        rid = req.get('id')
        name = req['method']
        params = req.get('params') or {}
        if isinstance(params, list):
            args, kwargs = params, {}
        elif isinstance(params, dict):
            args, kwargs = [], params
        else:
            return self.error(rid, -32602, 'Invalid params')
        try:
            if name in self.threaded:
                result = self.threaded[name](*args, **kwargs)
            elif name in self.methods:
                result = self.call_in_gtk(self.methods[name], args, kwargs)
            else:
                return self.error(rid, -32601, f'Method not found: {name}')
        except TypeError as e:
            return self.error(rid, -32602, f'Invalid params: {e}')
        except RpcError as e:
            return self.error(rid, e.code, str(e))
        except Exception as e:
            return self.error(rid, -32000, f'{type(e).__name__}: {e}')
        if 'id' not in req:          # a notification gets no reply
            return None
        return {'jsonrpc': '2.0', 'id': rid, 'result': result}

    @staticmethod
    def error(rid, code, message):
        return {'jsonrpc': '2.0', 'id': rid, 'error': {'code': code, 'message': message}}

    @staticmethod
    def call_in_gtk(fn, args, kwargs):
        done = threading.Event()
        box = {}

        def run():
            try:
                box['result'] = fn(*args, **kwargs)
            except BaseException as e:
                box['error'] = e
            done.set()
            return False
        GLib.idle_add(run)
        if not done.wait(60):
            raise RpcError('Timed out waiting for the GTK main thread')
        if 'error' in box:
            raise box['error']
        return box['result']
