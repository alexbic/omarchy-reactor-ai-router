"""Linux VPN discovery: join kernel link details and addresses by identity."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from ipaddress import ip_address, ip_interface
import json
import os
import re
import select
import selectors
import socket
import stat
import struct
import subprocess
import threading
import time
from typing import NamedTuple


class Tunnel(NamedTuple):
    name: str
    ip: str
    kind: str
    index: int
    source: str = 'local'
    network_id: str = ''


SOCKET_PATH = '/run/reactor-network-helper.sock'
_ZT_SOCKET_PATH = '/run/reactor-zt-status.sock'
_HELPER_UID = 0
_SOCKET_TIMEOUT = 1.0
_MAX_BYTES = 32768
_MAX_INTERFACES = 128
MAX_AGE = 4.0
_NAME = re.compile('[a-zA-Z0-9_.-]{1,15}')
_ZT_ID = re.compile('[0-9a-fA-F]{16}')
_COMMANDS = {
    ('ip', '-j', '-d', 'link'), ('ip', '-j', 'addr'),
    ('tailscale', 'status', '--json'), ('netbird', 'status', '--json'),
    ('zerotier-cli', 'listnetworks', '-j'),
}
_CLI_LIMIT = 1024 * 1024
_CLI_TIMEOUT = 0.6
_TUN_SOCKETS = {'Tailscale': '/run/tailscale/tailscaled.sock', 'NetBird': '/var/run/netbird.sock'}
_TUN_LOCKS = {kind: threading.Lock() for kind in _TUN_SOCKETS}
_SO_PEERPIDFD = getattr(socket, 'SO_PEERPIDFD', 77)  # Linux asm-generic, absent in Python 3.11
_TUN_RDEV = os.makedev(10, 200)  # PrivateDevices may hide /dev/net/tun from the observer.
_TUN_TIMEOUT = 0.1
_MAX_FDS = 1024
_MAX_FDINFO = 4096


def _output(argv):
    # Bound the pipe while reading, not after communicate() has buffered it.
    deadline = time.monotonic() + _CLI_TIMEOUT
    with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, cwd='/',
                          env={'LC_ALL': 'C', 'PATH': '/usr/bin'}) as proc:
        try:
            assert proc.stdout is not None  # stdout=PIPE
            data = bytearray()
            with selectors.DefaultSelector() as events:
                events.register(proc.stdout, selectors.EVENT_READ)
                while len(data) <= _CLI_LIMIT:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not events.select(remaining):
                        break
                    part = os.read(proc.stdout.fileno(), 65536)
                    if not part:
                        if proc.wait(timeout=deadline - time.monotonic()) == 0:
                            return data
                        break
                    data.extend(part)
            raise ValueError
        finally:
            if proc.poll() is None:
                proc.kill()


def _unique_fields(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError
    return obj


def _decode(raw):
    return json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_fields)


def _query(*args, fallback=None):
    if args not in _COMMANDS:
        return None
    try:
        raw = _output(['/usr/bin/' + args[0], *args[1:]])
    except (OSError, ValueError, subprocess.SubprocessError):
        return fallback() if fallback is not None else None
    # A completed query is authoritative, even on denial or invalid JSON.
    try:
        return _decode(raw)
    except (ValueError, RecursionError):
        return None


def _rows(data):
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict):
                yield item


def _up(dev):
    flags = dev.get('flags')
    return (isinstance(flags, list) and 'UP' in flags and 'LOWER_UP' in flags
            and not any(f in flags for f in ('LOOPBACK', 'NO-CARRIER', 'SLAVE'))
            and 'master' not in dev and dev.get('operstate') in ('UP', 'UNKNOWN'))


def _unique_devices(rows):
    names = Counter(d['ifname'] for d in rows if isinstance(d.get('ifname'), str))
    indexes = Counter(d['ifindex'] for d in rows if type(d.get('ifindex')) is int)
    for dev in rows:
        name, index = dev.get('ifname'), dev.get('ifindex')
        if (isinstance(name, str) and names[name] == 1 and type(index) is int
                and 0 < index <= 0x7fffffff and indexes[index] == 1):
            yield dev


def _usable(ip):
    return not (ip.is_unspecified or ip.is_loopback or ip.is_link_local or ip.is_multicast
                or ip.is_reserved or getattr(ip, 'ipv4_mapped', None))


def _addresses(dev, *, all_local=False):
    for entry in _rows(dev.get('addr_info')):
        value = entry.get('local')
        if not isinstance(value, str) or '%' in value:
            continue
        try:
            ip = ip_address(value)
        except ValueError:
            continue
        if all_local:
            yield str(ip)
            continue
        flags = entry.get('flags', [])
        if not isinstance(flags, list) or not all(isinstance(f, str) for f in flags):
            continue
        bad = ('tentative', 'dadfailed', 'deprecated')
        if any(f.lower() in bad for f in flags) or any(entry.get(k, False) is not False for k in bad):
            continue
        if entry.get('valid_life_time') == 0 or entry.get('preferred_life_time') == 0:
            continue
        if (_usable(ip) and entry.get('scope') == 'global'
                and entry.get('family') == ('inet' if ip.version == 4 else 'inet6')):
            yield str(ip)


def _ips(values):
    if isinstance(values, list):
        for value in values:
            if isinstance(value, str) and '%' not in value:
                try:
                    yield str(ip_interface(value).ip)
                except ValueError:
                    continue


def _tun_name(proc, deadline):
    def opener(path, flags):
        return os.open(path, flags, dir_fd=proc)

    name = ''
    with ExitStack() as stack:
        directory = opener('fd', os.O_RDONLY | os.O_DIRECTORY)
        stack.callback(os.close, directory)
        entries = stack.enter_context(os.scandir(directory))
        for i, entry in enumerate(entries):
            if i >= _MAX_FDS or time.monotonic() >= deadline or not entry.name.isdecimal():
                return ''
            path = 'fd/' + entry.name
            before = os.stat(path, dir_fd=proc)
            if not stat.S_ISCHR(before.st_mode) or before.st_rdev != _TUN_RDEV:
                continue
            # Never open the underlying descriptor. Only TUN kernel metadata is relevant.
            with open('fdinfo/' + entry.name, 'rb', opener=opener) as stream:
                raw = stream.read(_MAX_FDINFO + 1)
            after = os.stat(path, dir_fd=proc)
            if (not os.path.samestat(before, after) or not stat.S_ISCHR(after.st_mode)
                    or after.st_rdev != _TUN_RDEV or len(raw) > _MAX_FDINFO or not raw.endswith(b'\n')):
                return ''
            fields = [line for line in raw.split(b'\n') if line.startswith(b'iff:')]
            if len(fields) != 1 or not fields[0].startswith(b'iff:\t'):
                return ''
            current = fields[0][5:].decode('ascii')
            if not _NAME.fullmatch(current) or current in ('.', '..') or (name and current != name):
                return ''
            name = current  # Multiple queues of the same TUN are allowed.
    return name


def _peer_tun(kind, deadline):
    with ExitStack() as stack:
        conn = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
        conn.settimeout(_TUN_TIMEOUT)
        conn.connect(_TUN_SOCKETS[kind])
        cred = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('iII'))
        pid, uid, _ = struct.unpack('iII', cred)
        if uid != 0 or pid <= 0 or os.readlink('/proc/self') != str(os.getpid()):
            return ''
        # A socket-derived pidfd, unlike reopening the numeric PID, detects PID reuse.
        pidfd = conn.getsockopt(socket.SOL_SOCKET, _SO_PEERPIDFD)
        stack.callback(os.close, pidfd)
        exited = select.poll()
        exited.register(pidfd, select.POLLIN)
        proc = os.open(f'/proc/{pid}', os.O_PATH | os.O_DIRECTORY)
        stack.callback(os.close, proc)
        net = os.stat('/proc/self/ns/net')
        if exited.poll(0) or not os.path.samestat(net, os.stat('ns/net', dir_fd=proc)):
            return ''
        name = _tun_name(proc, deadline)
        if exited.poll(0) or not os.path.samestat(net, os.stat('ns/net', dir_fd=proc)):
            return ''
        return name


def _tun_device(kind: str) -> str:
    # fdinfo can wait on the kernel's RTNL lock. Bound caller latency and allow
    # at most one outstanding read per provider, even if a syscall stalls.
    lock = _TUN_LOCKS.get(kind)
    if lock is None:
        return ''
    deadline = time.monotonic() + _TUN_TIMEOUT
    name = ''

    def probe():
        nonlocal name
        try:
            name = _peer_tun(kind, deadline)
        except (OSError, ValueError, struct.error):
            pass
        finally:
            lock.release()

    worker = threading.Thread(target=probe, daemon=True)
    if not lock.acquire(timeout=_TUN_TIMEOUT):
        return ''
    try:
        worker.start()
    except RuntimeError:
        lock.release()
        return ''
    worker.join(deadline - time.monotonic())
    return name if not worker.is_alive() and time.monotonic() < deadline else ''


def _owners(ts, nb, zt):
    if isinstance(ts, dict) and ts.get('BackendState') == 'Running' and ts.get('TUN') is True:
        if name := _tun_device('Tailscale'):
            for ip in _ips(ts.get('TailscaleIPs')):
                yield ip, 'Tailscale', name, ''
    if isinstance(nb, dict) and nb.get('interfaceType') == 'Userspace':
        management = nb.get('management')
        if isinstance(management, dict) and management.get('connected') is True:
            if name := _tun_device('NetBird'):
                for ip in _ips([nb.get('netbirdIp')]):
                    yield ip, 'NetBird', name, ''
    networks = list(_rows(zt))
    names = Counter(n['portDeviceName'] for n in networks if isinstance(n.get('portDeviceName'), str))
    ids = Counter(n['id'].lower() for n in networks if isinstance(n.get('id'), str))
    for net in networks:
        name, network_id = net.get('portDeviceName'), net.get('id')
        if (net.get('status') == 'OK' and net.get('bridge') is False and isinstance(name, str)
                and isinstance(network_id, str) and _ZT_ID.fullmatch(network_id)
                and names[name] == 1 and ids[network_id.lower()] == 1):
            for ip in _ips(net.get('assignedAddresses')):
                yield ip, 'ZeroTier', name, network_id


def _zt_status():
    try:
        node = os.lstat(_ZT_SOCKET_PATH)
        if (not stat.S_ISSOCK(node.st_mode) or stat.S_IMODE(node.st_mode) != 0o600
                or node.st_uid != 0 or node.st_gid != 0):
            return None
        # The listening peer is systemd, not the service user writing stdout.
        return _receive_json(_ZT_SOCKET_PATH, 0, _CLI_TIMEOUT, _CLI_LIMIT)
    except (OSError, ValueError, RecursionError, struct.error):
        return None


def _providers(candidates, *, system):
    drivers = {row[3] for row in candidates}
    with ThreadPoolExecutor(max_workers=3) as pool:
        ts = pool.submit(_query, 'tailscale', 'status', '--json') if 'tun' in drivers else None
        nb = pool.submit(_query, 'netbird', 'status', '--json') if 'tun' in drivers else None
        zt = (pool.submit(_query, 'zerotier-cli', 'listnetworks', '-j', fallback=_zt_status)
              if system and 'tap' in drivers else None)
    owners = {}
    for ip, kind, device, network_id in _owners(*(f.result() if f else None for f in (ts, nb, zt))):
        owners.setdefault(ip, []).append((kind, device, network_id))
    matches, kinds = [], {}
    for name, ip, index, driver in candidates:
        if len(owners.get(ip, ())) != 1:
            continue
        kind, device, network_id = owners[ip][0]
        if name == device and driver == ('tap' if kind == 'ZeroTier' else 'tun'):
            kinds.setdefault(index, set()).add(kind)
            matches.append(Tunnel(name, ip, kind, index, 'helper' if system else 'local', network_id))
    # A single device cannot be attributed to two independent clients.
    return [t for t in matches if len(kinds[t.index]) == 1]


def _kernel():
    links = _query('ip', '-j', '-d', 'link')
    if not isinstance(links, list):
        return None, 0
    live = {}
    observed = 0
    for link in _unique_devices(list(_rows(links))):
        flags = link.get('flags')
        if isinstance(flags, list) and 'LOOPBACK' not in flags:
            observed += 1
        name, index = link['ifname'], link['ifindex']
        info = link.get('linkinfo')
        if (not _NAME.fullmatch(name) or not _up(link)
                or not isinstance(info, dict) or 'info_slave_kind' in info):
            continue
        driver = info.get('info_kind')
        if driver == 'wireguard':
            live[index] = name, driver
        elif driver == 'tun':
            data = info.get('info_data')
            if isinstance(data, dict) and data.get('type') in ('tun', 'tap'):
                live[index] = name, data['type']

    addresses = _query('ip', '-j', 'addr')
    if not isinstance(addresses, list):
        return None, observed
    addresses = list(_rows(addresses))
    # Even an ineligible interface can make an IP ambiguous.
    counts = Counter(ip for dev in addresses for ip in _addresses(dev, all_local=True))
    candidates = []
    for dev in _unique_devices(addresses):
        index = dev['ifindex']
        if not _up(dev) or index not in live or live[index][0] != dev['ifname']:
            continue
        for ip in _addresses(dev):
            if counts[ip] == 1:
                candidates.append((dev['ifname'], ip, index, live[index][1]))
    return candidates, observed


def snapshot() -> bytes:
    # The privileged observer only sends evidence that needs a provider.
    stamp = time.monotonic()
    candidates, observed = _kernel()
    if candidates is None:
        return b''
    interfaces = [dict(name=t.name, ip=t.ip, kind=t.kind, index=t.index, network_id=t.network_id)
                  for t in _providers(candidates, system=True)]
    if len(interfaces) > _MAX_INTERFACES:
        return b''
    data = json.dumps(dict(version=1, monotonic=stamp, observed=observed, interfaces=interfaces),
                      separators=(',', ':')).encode()
    return data if len(data) <= _MAX_BYTES else b''


def _receive_json(path, uid, timeout, limit):
    deadline = time.monotonic() + timeout
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(timeout)
        conn.connect(path)
        cred = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('iII'))
        if struct.unpack('iII', cred)[1] != uid:
            raise ValueError
        raw = bytearray()
        while len(raw) <= limit:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            conn.settimeout(remaining)
            part = conn.recv(limit + 1 - len(raw))
            if not part:
                if time.monotonic() >= deadline:
                    break
                return _decode(raw)
            raw.extend(part)
    raise ValueError


def _receive():
    return _receive_json(SOCKET_PATH, _HELPER_UID, _SOCKET_TIMEOUT, _MAX_BYTES)


def _validate(doc):
    if (not isinstance(doc, dict) or doc.keys() != {'version', 'monotonic', 'observed', 'interfaces'}
            or type(doc['version']) is not int or doc['version'] != 1):
        raise ValueError
    stamp, count, rows = doc['monotonic'], doc['observed'], doc['interfaces']
    now = time.monotonic()
    if (type(stamp) not in (float, int) or not max(0, now - MAX_AGE) <= stamp <= now
            or type(count) is not int or not 0 <= count <= 0x7fffffff
            or not isinstance(rows, list) or len(rows) > _MAX_INTERFACES):
        raise ValueError
    names, indexes, networks, ips = {}, {}, {}, set()
    result = []
    for row in rows:
        if not isinstance(row, dict) or row.keys() != {'name', 'index', 'ip', 'kind', 'network_id'}:
            raise ValueError
        t = Tunnel(source='helper', **row)
        if (not isinstance(t.name, str) or not _NAME.fullmatch(t.name)
                or type(t.index) is not int or not 0 < t.index <= 0x7fffffff
                or not isinstance(t.ip, str) or '%' in t.ip or t.ip in ips
                or t.kind not in ('ZeroTier', 'NetBird', 'Tailscale')
                or not isinstance(t.network_id, str)):
            raise ValueError
        ip = ip_address(t.ip)
        if str(ip) != t.ip or not _usable(ip):
            raise ValueError
        if t.kind == 'ZeroTier':
            if (not _ZT_ID.fullmatch(t.network_id)
                    or networks.setdefault(t.network_id.lower(), t.name) != t.name):
                raise ValueError
        elif t.network_id:
            raise ValueError
        identity = (t.index, t.kind, t.network_id)
        if (names.setdefault(t.name, identity) != identity or len(names) > count
                or indexes.setdefault(t.index, t.name) != t.name):
            raise ValueError
        ips.add(t.ip)
        result.append(t)
    return result


def _scan(selected=None):
    doc = None
    try:
        doc = _receive()
        state = 'ready'
    except FileNotFoundError:
        state = 'absent'
    except (OSError, ValueError, RecursionError):
        state = 'unavailable'
    candidates, observed = _kernel()
    candidates = [row for row in (candidates or []) if selected is None or selected == row[0]]
    result = [Tunnel(name, ip, 'WireGuard', index) for name, ip, index, driver in candidates
              if driver == 'wireguard']
    if state == 'ready':
        try:
            for t in _validate(doc):
                driver = 'tap' if t.kind == 'ZeroTier' else 'tun'
                if (t.name, t.ip, t.index, driver) in candidates:
                    result.append(t)
        except ValueError:
            state = 'unavailable'
    if state != 'ready':
        result.extend(_providers(candidates, system=False))
    return result, state, observed


def discover(selected=None) -> list[Tunnel]:
    """Live binding identities, including the attestation source and ZeroTier ID."""
    return _scan(selected)[0]


def inventory() -> dict:
    """Only approved address pairs are public; other devices contribute a count."""
    tunnels, helper, observed = _scan()
    return dict(interfaces=[dict(name=t.name, ip=t.ip, kind=t.kind) for t in tunnels],
                helper=helper, observed=observed)