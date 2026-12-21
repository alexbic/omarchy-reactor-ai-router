"""Read-only systemd socket-activated observer. No request protocol or TCP listener."""
import os
from pathlib import Path
import runpy
import socket
import stat
import sys
import threading
import time
from types import SimpleNamespace


POLL_INTERVAL = 1.0
_DIRECTORY = Path('/usr/local/lib/reactor-network-helper')


def serve(listener, tunnels, stop):
    ready = threading.Condition()
    latest = None

    def refresh():
        nonlocal latest
        while not stop.is_set():
            # Collection time counts against freshness, not the client's budget.
            expires = time.monotonic() + tunnels.MAX_AGE
            try:
                data = tunnels.snapshot()
            except Exception:
                data = b''
            with ready:
                latest = data, expires
                ready.notify()
            if stop.wait(POLL_INTERVAL):
                break

    listener.settimeout(0.1)
    collector = threading.Thread(target=refresh, daemon=True)
    collector.start()
    try:
        while not stop.is_set():
            try:
                conn, _ = listener.accept()
            except (TimeoutError, ConnectionAbortedError, BlockingIOError):
                continue
            with conn:
                try:
                    conn.settimeout(0.1)
                    with ready:
                        # Only the first client can wait for cold startup.
                        if latest is None:
                            ready.wait(timeout=0.5)
                            if latest is None:
                                latest = b'', 0.0
                        data, expires = latest
                    if data and not stop.is_set() and time.monotonic() < expires:
                        conn.sendall(data)
                except OSError:
                    pass
    finally:
        stop.set()
        collector.join(timeout=2.0)


def _listener(path):
    if os.getenv('LISTEN_PID') != str(os.getpid()) or os.getenv('LISTEN_FDS') != '1':
        raise ValueError
    os.set_inheritable(3, False)
    listener = socket.socket(fileno=3)
    if (listener.family != socket.AF_UNIX or listener.type != socket.SOCK_STREAM
            or not listener.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN)
            or listener.getsockname() != path):
        listener.close()
        raise ValueError
    return listener


def _check(path, *, directory):
    info = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if info.st_uid != 0 or info.st_mode & 0o022 or not expected(info.st_mode):
        raise ValueError


def _load():
    script = _DIRECTORY / 'network_helper.py'
    if Path(__file__) != script:
        raise ValueError
    for parent in reversed(script.parents):
        _check(parent, directory=True)
    _check(script, directory=False)
    source = _DIRECTORY / 'tunnels.py'
    _check(source, directory=False)
    # Run exactly this source file without adding its directory to sys.path.
    return SimpleNamespace(**runpy.run_path(str(source)))


def main():
    if (len(sys.argv) != 1 or os.geteuid() != 0 or not sys.flags.isolated
            or not sys.flags.no_site or not sys.flags.dont_write_bytecode):
        raise ValueError
    tunnels = _load()
    with _listener(tunnels.SOCKET_PATH) as listener:
        serve(listener, tunnels, threading.Event())


if __name__ == '__main__':
    try:
        main()
    except Exception:
        # No paths, subprocess details, or provider data in the journal.
        raise SystemExit(1) from None