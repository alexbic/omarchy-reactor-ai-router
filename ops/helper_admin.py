"""Closed, stdlib-only deployment operation. Re-pin this file in helper_setup after review."""
import fcntl
from hashlib import sha256
import os
from pathlib import Path
import re
import stat
import subprocess

ROOT = Path('/')
OWNER = (0, 0)
NAME = 'reactor-network-helper'
SERVICE, SOCKET = NAME + '.service', NAME + '.socket'
ZT_NAME = 'reactor-zt-status'
ZT_SOCKET, ZT_TEMPLATE = ZT_NAME + '.socket', ZT_NAME + '@.service'
ZT_PROBE = ZT_NAME + '@probe.service'
STOP_UNITS = (SOCKET, SERVICE, ZT_SOCKET)
# Two sets of eight SHA-256 lines, plus header and checksum.
JOURNAL_LIMIT = 1152
# Only this release's pending v1 installation may finish or be removed.
V1_DIGESTS = (
    b'3e798b2587e8cba11964d9e60839b1c14a4848ee19044ef38aa3a9ca21b7381f',
    b'4d4cef954303374b4d5e7ffefd580026f6541b3dbe2c5a65117c7fb658fbd4b1',
    b'c1a6205b7b5a3ec2b9176630399cada810fe6aad91717de2fbb02ea1a2bacea8',
    b'8e6b922e0be8c5f88732ccc918a2e116f8ac294d2889177fb5a8b3efa4f30e35',
)
PINS = (
    ('src/reactor/network_helper.py', 3549, '3e798b2587e8cba11964d9e60839b1c14a4848ee19044ef38aa3a9ca21b7381f'),
    ('src/reactor/tunnels.py', 18655, '4c164bbc386308bae6432486447d71e42a8aa471178d217da2f0799130a90c76'),
    ('ops/' + SERVICE, 1070, 'c1a6205b7b5a3ec2b9176630399cada810fe6aad91717de2fbb02ea1a2bacea8'),
    ('ops/' + SOCKET, 300, '5872f0dbc4c3b81b2bae8457c3e6c1fbdd377ada476d8436de9dbf4eff18567e'),
    ('ops/' + ZT_SOCKET, 298, 'f71889ef0e9c541e4ad98a4a6cae299874f271ba474fa2f92b463020c6c08666'),
    ('ops/' + ZT_TEMPLATE, 1080, '48be9a457e04b5dcc4835974351a95b3e9c23b1877fe158c2929e39567fa4764'),
)


def require(ok, message='Unsafe or foreign Reactor helper installation'):
    if not ok:
        raise SystemExit(message)


def verify(data, size, digest):
    require(len(data) == size and sha256(data).hexdigest() == digest,
            'Reactor helper release digest mismatch')
    return data


def _ctl(*args):
    result = subprocess.run(['/usr/bin/systemctl', *args], cwd='/', stdin=subprocess.DEVNULL,
                            env={'PATH': '/usr/bin', 'LC_ALL': 'C'}, stdout=subprocess.PIPE,
                            text=True, timeout=120)
    require(result.returncode == 0 or (args[0] == 'show' and result.returncode == 4),
            'Reactor helper systemctl operation failed: ' + args[0])
    return result.stdout


def _stat(path):
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def _directory(path):
    if path != ROOT:
        _directory(path.parent)
    info = _stat(path)
    if not info:
        return False
    require(stat.S_ISDIR(info.st_mode) and (info.st_uid, info.st_gid) == OWNER
            and not info.st_mode & 0o022)
    return True


def _read(path, limit=65536):
    info = path.lstat()
    require((info.st_uid, info.st_gid) == OWNER and info.st_nlink == 1
            and info.st_mode == stat.S_IFREG | 0o644 and info.st_size <= limit)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as file:
        require(os.path.samestat(info, os.fstat(file.fileno())))
        data = file.read(limit + 1)
    require(len(data) == info.st_size)
    return data


def _publish(path, data, old=None):
    require(path.parent.is_relative_to(ROOT) and '..' not in path.parts and _directory(path.parent))
    if data == old:
        require(_read(path) == old)
        return
    dest = path
    if old is not None:
        # Never leave a staging name inside either exact-set directory.
        staging = path.parent
        if staging.name in (NAME, SOCKET + '.d'):
            staging = staging.parent
        dest = staging / ('.reactor-' + os.urandom(12).hex())
    fd = os.open(path.parent, os.O_TMPFILE | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(data)
        stream.flush()
        os.fchmod(fd, 0o644)
        os.fsync(fd)
        info = os.fstat(fd)
        require((info.st_uid, info.st_gid) == OWNER and info.st_nlink == 0
                and info.st_mode == stat.S_IFREG | 0o644 and info.st_size == len(data) <= 65536
                and os.pread(fd, len(data), 0) == data)
        # src_dir_fd selects linkat(AT_SYMLINK_FOLLOW) on our anonymous fd.
        # The destination appears with exactly one link, or fails on collision.
        proc = os.open('/proc/self/fd', os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.link(str(fd), dest, src_dir_fd=proc, follow_symlinks=True)
        finally:
            os.close(proc)
        if old is not None:
            try:
                require(os.path.samestat(info, dest.lstat()) and _read(dest) == data)
                require(_read(path) == old)
                dest.replace(path)
            except BaseException:
                if _stat(dest) and os.path.samestat(info, dest.lstat()):
                    dest.unlink()
                raise
    require(_read(path) == data)


class Deployment:
    def __init__(self, uid):
        require(uid.isascii() and uid.isdecimal() and not uid.startswith('0')
                and len(uid) <= 10 and int(uid) < 4294967295 and uid != '65535')
        self.uid = uid
        self.lib = ROOT / 'usr/local/lib' / NAME
        self.units = ROOT / 'etc/systemd/system'
        self.drop = self.units / (SOCKET + '.d')
        self.marker = self.lib / '.marketplace-owner'
        self.pending = self.lib.parent / ('.' + NAME + '.pending')
        self.link = self.units / 'sockets.target.wants' / SOCKET
        self.node = ROOT / 'run' / (NAME + '.sock')
        self.zt_node = ROOT / 'run' / (ZT_NAME + '.sock')
        self.paths = (self.lib / 'network_helper.py', self.lib / 'tunnels.py',
                      self.units / SERVICE, self.units / SOCKET,
                      self.units / ZT_SOCKET, self.units / ZT_TEMPLATE, self.drop / '10-user.conf')
        self.v1_header = self.receipt((), version=1)
        self.config = f'[Socket]\nSocketUser={uid}\n'.encode()

    def receipt(self, files, version=2):
        hashes = ''.join(sha256(data).hexdigest() + '\n' for data in files)
        return (f'{NAME} v{version}\n{self.uid}\n' + hashes).encode()

    def snapshot(self):
        return tuple(_read(path) if _stat(path) else None for path in (*self.paths, self.marker))

    @staticmethod
    def hashes(files):
        return tuple(sha256(data).hexdigest().encode() if data is not None else b'-' for data in files)

    def journal(self, before, after, version=2):
        # Only root can write this. As with the v1 marker, UID and hashes are
        # public so preflight can prove ownership without elevating.
        body = self.receipt((), version) + b'pending\n' + b'\n'.join((*before, *after)) + b'\n'
        return body + sha256(body).hexdigest().encode() + b'\n'

    def recoverable(self, record, files):
        legacy = record.startswith(self.v1_header)
        if legacy:
            require(files[4:6] == (None, None))
            files = files[:4] + files[6:]
        version = 1 if legacy else 2
        n = len(files)
        parts = record.split(b'\n')[3:-2]
        require(len(parts) == 2 * n and all(re.fullmatch(rb'-|[0-9a-f]{64}', h) for h in parts))
        before, after = tuple(parts[:n]), tuple(parts[n:])
        require(record == self.journal(before, after, version))
        config, = self.hashes((self.config,))
        digests = V1_DIGESTS if legacy else tuple(digest.encode() for _, _, digest in PINS)
        target = (*digests, config)
        marker = self.receipt((), version) + b'\n'.join(target) + b'\n'
        require(before[-2] in (b'-', config) and after in ((b'-',) * n, target + self.hashes((marker,))))
        # During a v1 upgrade the old marker survives until the last slot.
        # The journal authenticates its exact bytes; check UID and config too.
        receipt = files[-1]
        if receipt is not None and receipt != self.v1_header:
            if receipt.startswith(self.v1_header):
                pattern = re.escape(self.v1_header) + rb'(?:[0-9a-f]{64}\n){4}'
            else:
                require(not legacy)
                pattern = re.escape(self.receipt(())) + rb'(?:[0-9a-f]{64}\n){6}'
            require(re.fullmatch(pattern + config + b'\n', receipt))
        # Each atomic replacement or unlink advances exactly one fixed slot.
        actual = self.hashes(files)
        require(any(actual == after[:i] + before[i:] for i in range(n + 1)))

    def managed(self):
        # A unit name alone says nothing about ownership. Only inspect the
        # whole set after a public receipt in a trusted directory claims us.
        for path in (self.pending, self.marker):
            try:
                if not _directory(path.parent):
                    continue
            except SystemExit:
                continue  # Not a trusted parent; never follow it to look for proof.
            info = _stat(path)
            if (info and stat.S_ISREG(info.st_mode) and info.st_mode & stat.S_IROTH
                    and (info.st_uid, info.st_gid) == OWNER
                    and _read(path, JOURNAL_LIMIT).startswith((self.v1_header, self.receipt(())))):
                return self.inspect() is not None
        return False

    def inspect(self):
        require(_directory(self.units) and _directory(self.node.parent) and _directory(self.lib.parent))
        _directory(self.link.parent)
        lib, drop = _directory(self.lib), _directory(self.drop)
        # Detect shadowed vendor/runtime units as well as per-name and prefix overrides.
        for base in ('etc/systemd/system', 'run/systemd/system', 'usr/local/lib/systemd/system',
                     'usr/lib/systemd/system', 'run/systemd/transient', 'etc/systemd/system.control',
                     'run/systemd/system.control', 'run/systemd/generator',
                     'run/systemd/generator.early', 'run/systemd/generator.late',
                     'etc/systemd/system.attached', 'run/systemd/system.attached'):
            directory = ROOT / base
            if not _directory(directory):
                continue
            # A probe alone cannot see a replacement specific to a real
            # Accept=yes instance. Reserve all instance names, even dangling links.
            for entry in os.listdir(directory):
                if entry.startswith(ZT_NAME + '@'):
                    require(entry == ZT_TEMPLATE and directory == self.units)
            wants = directory / 'sockets.target.wants'
            if _directory(wants):
                require(not _stat(wants / ZT_SOCKET))
            for unit in (SERVICE, SOCKET, ZT_SOCKET, ZT_TEMPLATE):
                if directory != self.units:
                    require(not _stat(directory / unit))
                for suffix in ('.wants', '.requires', '.upholds', '.d'):
                    override = directory / (unit + suffix)
                    if override != self.drop:
                        require(not _stat(override))
            for prefix in ('reactor-network-', 'reactor-zt-', 'reactor-'):
                for suffix in ('.service.d', '.socket.d'):
                    require(not _stat(directory / (prefix + suffix)))
        for folder, exists, allowed in ((self.lib, lib, (*self.paths[:2], self.marker)),
                                        (self.drop, drop, (self.paths[-1],))):
            if exists:
                require(stat.S_IMODE(folder.lstat().st_mode) == 0o755
                        and all(p in allowed for p in folder.iterdir()))
        if _stat(self.pending):
            require(not _stat(self.node) and not _stat(self.zt_node) and not _stat(self.link))
            self.recoverable(_read(self.pending, JOURNAL_LIMIT), self.snapshot())
            return ()
        if not lib or not drop:
            require(not drop and not any(_stat(p) for p in (*self.paths, self.link, self.node, self.zt_node)))
            if not lib:
                return None
            # Previous releases used a v1 marker for pending removal.
            require(_stat(self.marker) and _read(self.marker) == self.v1_header)
            return ()
        snapshot = self.snapshot()
        files, marker = snapshot[:-1], snapshot[-1]
        require(files[-1] == self.config and marker is not None)
        if marker.startswith(self.v1_header):
            # Normalize v1 to the fixed v2 slot order, never adopt extra files.
            require(files[4:6] == (None, None) and not _stat(self.zt_node))
            legacy = (*files[:4], files[-1])
            require(None not in legacy and marker == self.receipt(legacy, version=1))
        else:
            require(None not in files and marker == self.receipt(files))
        self.check_link()
        for path, uid in ((self.node, int(self.uid)), (self.zt_node, OWNER[0])):
            node = _stat(path)
            if node:
                require(node.st_mode == stat.S_IFSOCK | 0o600 and node.st_uid == uid
                        and node.st_gid == OWNER[1] and node.st_nlink == 1)
        return files

    def check_link(self):
        _directory(self.link.parent)
        link = _stat(self.link)
        if link:
            require(stat.S_ISLNK(link.st_mode) and link.st_nlink == 1
                    and (link.st_uid, link.st_gid) == OWNER
                    and os.readlink(self.link) in (str(self.units / SOCKET), '../' + SOCKET))
        return bool(link)

    def disable(self):
        # systemctl disable would remove unrelated admin-created aliases too.
        if self.check_link():
            self.link.unlink()
        require(not _stat(self.link))

    def manager(self, installed, *, stopped=False, identity_only=False, legacy=False, status_expected=None):
        # Do not stop a different loaded unit, or activate one with extra drop-ins.
        # Accept=yes uses a template. Query an inactive instance, never start it.
        for name in (SOCKET, SERVICE, ZT_SOCKET, ZT_PROBE):
            fragment = self.units / (ZT_TEMPLATE if name == ZT_PROBE else name)
            output = _ctl('show', '--all', '--property=LoadState,FragmentPath,DropInPaths,ActiveState', name)
            lines = output.splitlines()
            require(len(lines) == 4 and all('=' in line for line in lines))
            fields = dict(line.split('=', 1) for line in lines)
            require(len(fields) == 4 and fields.get('ActiveState'))
            state = fields.pop('ActiveState')
            expected = False if legacy and name in (ZT_SOCKET, ZT_PROBE) else installed
            if expected is None:
                # Interrupted reload: only inactive units, possibly cached or
                # partially written. Never stop or start under this weaker check.
                require(state == 'inactive' and fields.pop('DropInPaths', None) in
                        ('', str(self.paths[-1]) if name == SOCKET else '') and fields in (
                            {'LoadState': 'not-found', 'FragmentPath': ''},
                            {'LoadState': 'loaded', 'FragmentPath': str(fragment)}))
                continue
            require(fields == {
                'LoadState': 'loaded' if expected else 'not-found',
                'FragmentPath': str(fragment) if expected else '',
                'DropInPaths': str(self.paths[-1]) if expected and name == SOCKET else '',
            })
            if not expected or name == ZT_PROBE or stopped:
                require(state == 'inactive')
            elif identity_only:
                continue
            elif name in (SOCKET, ZT_SOCKET):
                if status_expected is not None:
                    require(state == ('active' if name == SOCKET or status_expected else 'inactive'))
                else:
                    node = self.node if name == SOCKET else self.zt_node
                    require(state == 'active' if _stat(node) else state in ('inactive', 'failed'))
            else:
                require(state in ('inactive', 'active', 'failed', 'activating'))

    def apply(self, action, payload):
        old = self.inspect()
        if old is None and action == 'remove':
            return
        before = self.snapshot()
        previous = _read(self.pending, JOURNAL_LIMIT) if _stat(self.pending) else None
        if old:
            legacy = old[4] is None
            self.manager(True, legacy=legacy)
            units = (SOCKET, SERVICE) if legacy else STOP_UNITS
            _ctl('stop', *units)
            self.manager(True, stopped=True, legacy=legacy)
            require(self.inspect() == old and not _stat(self.node) and not _stat(self.zt_node))
            self.disable()
        else:
            legacy = old == () and (previous is None or previous.startswith(self.v1_header))
            self.manager(False if old is None else None, legacy=legacy)
        require(self.inspect() == old and self.snapshot() == before)
        installing = action == 'install'
        files = (*payload, self.config)
        after = (*files, self.receipt(files)) if installing else (None,) * len(before)
        record = self.journal(self.hashes(before), self.hashes(after))
        _publish(self.pending, record, previous)
        if installing:
            for folder in (self.lib, self.drop):
                if not _directory(folder):
                    folder.mkdir(mode=0o755)
        for path, data, prior in zip((*self.paths, self.marker), after, before, strict=True):
            if installing:
                _publish(path, data, prior)
            elif prior is not None:
                require(_read(path) == prior)
                path.unlink()
        if not installing:
            for folder in (self.drop, self.lib):
                if _directory(folder):
                    folder.rmdir()
        require(self.inspect() == () and self.snapshot() == after)
        _ctl('daemon-reload')
        self.manager(installing, stopped=True)
        require(self.inspect() == () and self.snapshot() == after and _read(self.pending, JOURNAL_LIMIT) == record)
        self.pending.unlink()
        if not installing:
            require(self.inspect() is None)
            return
        require(self.inspect() == files and not _stat(self.node) and not _stat(self.zt_node))
        try:
            _ctl('enable', '--now', SOCKET)
            # Wants= tolerates a failed dependency. Only the deliberate
            # ConditionFileIsExecutable skip is a valid inactive result.
            cli = ROOT / 'usr/bin/zerotier-cli'
            wanted = cli.is_file() and os.access(cli, os.X_OK)
            self.manager(True, status_expected=wanted)
            require(self.inspect() == files and _stat(self.link) and _stat(self.node)
                    and bool(_stat(self.zt_node)) == wanted)
        except BaseException:
            # Even a failing enable can have started both sockets. Never rely on
            # the failed socket-mode readback to identify them, or unlink /run.
            try:
                self.manager(True, identity_only=True)
                _ctl('stop', *STOP_UNITS)
                self.manager(True, stopped=True)
                require(not _stat(self.node) and not _stat(self.zt_node))
            finally:
                self.disable()
            _ctl('daemon-reload')
            self.manager(True, stopped=True)
            require(not _stat(self.node) and not _stat(self.zt_node) and not self.check_link())
            raise


def main(action, stream):
    require(os.geteuid() == 0 and action in ('install', 'remove'))
    deployment = Deployment(os.environ.get('PKEXEC_UID', ''))
    payload = ()
    if action == 'install':
        payload = tuple(verify(stream.read(size), size, digest) for _, size, digest in PINS)
    require(not stream.read(1))
    require(_directory(deployment.units))
    fd = os.open(deployment.units, os.O_DIRECTORY | os.O_NOFOLLOW)
    mask = os.umask(0o022)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        deployment.apply(action, payload)
    finally:
        os.umask(mask)
        os.close(fd)
