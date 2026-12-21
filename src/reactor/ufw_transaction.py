"""Shared UFW inspection and single-operation, release-pinned Polkit payload.

No Reactor imports: the isolated interpreter receives only these exact bytes.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
from hashlib import sha256
from ipaddress import IPv4Address, IPv4Network
import json
import os
import re
import socket
import stat
import struct
import subprocess
import sys
import time

_ENV = {'PATH': '/usr/bin', 'LC_ALL': 'C'}
_UFW = '/usr/bin/ufw'

_PRIVATE = tuple(map(IPv4Network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))
_KINDS = ('ZeroTier', 'WireGuard', 'Tailscale', 'NetBird')
_LOCK = '/run/ufw.lock'
_PENDING = '/run/reactor-ufw.pending'
_ACTIONS = ('allow', 'delete', 'check', 'reconcile-allow', 'reconcile-remove')
_PACKAGE = '/usr/lib/python3.14/site-packages/ufw'
CONFLICT = 10
FAILED = 11
LIVE_ONLY = 12
SAVED_ONLY = 13
UNCERTAIN = 14
BOTH_PRESENT = 15
BOTH_ABSENT = 16


def _require(condition):
    if not condition:
        raise ValueError('unavailable')


def _target(name, ip):
    _require(name != 'lo' and re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_.-]{0,14}', name))
    address = IPv4Address(ip)
    _require(str(address) == ip and any(address in network for network in _PRIVATE))


@dataclass(frozen=True)
class Rule:
    name: str
    ip: str
    kind: str
    port: int
    subnet: str
    index: int

    @property
    def label(self):
        return f'REACTOR-{self.kind}-{self.port}'

    def result(self, state):
        return dict(state=state, subnet=self.subnet, port=self.port)

    def request(self, remove, digest):
        return self.operation('delete' if remove else 'allow', digest)

    def operation(self, action, digest):
        _require(action in _ACTIONS)
        return [digest, str(self.index), self.kind, 'UFW', action,
                self.name, self.subnet, self.ip, str(self.port)]

    @property
    def header(self):
        return (f'### tuple ### allow tcp {self.port} {self.ip} any {self.subnet} '
                f'in_{self.name} comment={self.label.encode().hex()}')

    @property
    def body(self):
        return (f'-A ufw-user-input -i {self.name} -p tcp -d {self.ip} '
                f'--dport {self.port} -s {self.subnet} -j ACCEPT')


def _request(args):
    digest, index, kind, marker, action, name, subnet, ip, port = args
    _require(marker == 'UFW' and action in _ACTIONS and kind in _KINDS)
    _require(re.fullmatch('[0-9a-f]{64}', digest))
    _require(re.fullmatch('[1-9][0-9]{0,9}', index) and int(index) <= 0x7fffffff)
    _require(re.fullmatch('[1-9][0-9]{0,4}', port) and int(port) <= 65535)
    _target(name, ip)
    net = IPv4Network(subnet)
    _require(str(net) == subnet and net.prefixlen < 32 and IPv4Address(ip) in net)
    _require(any(net.subnet_of(private) for private in _PRIVATE))
    _require(net.prefixlen == 31 or IPv4Address(ip) not in (net.network_address, net.broadcast_address))
    return Rule(name, ip, kind, int(port), subnet, int(index)), action, digest


def _ip(operation):
    mode = '-d' if operation == 'link' else '-4'
    proc = subprocess.run(['/usr/bin/ip', '-j', mode, operation], env=_ENV, cwd='/', timeout=3,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    _require(proc.returncode == 0 and len(proc.stdout) <= 4194304)
    rows = json.loads(proc.stdout)
    _require(isinstance(rows, list) and all(isinstance(r, dict) for r in rows))
    return rows


def _connected(name, ip):
    devices = _ip('addr')
    dev, = [d for d in devices if d['ifname'] == name]
    index = dev['ifindex']
    _require(type(index) is int and index > 0 and sum(d['ifindex'] == index for d in devices) == 1)
    flags = dev['flags']
    _require(isinstance(flags, list) and 'UP' in flags and 'LOWER_UP' in flags
             and not {'LOOPBACK', 'NO-CARRIER', 'SLAVE'}.intersection(flags)
             and 'master' not in dev and dev.get('operstate') in ('UP', 'UNKNOWN'))
    (owner, entry), = [(d, a) for d in devices for a in d['addr_info'] if a['local'] == ip]
    _require(owner is dev)
    flags = entry.get('flags', [])
    bad = ('tentative', 'dadfailed', 'deprecated')
    _require(entry['family'] == 'inet' and entry['scope'] == 'global' and isinstance(flags, list)
             and not any(flag.lower() in bad for flag in flags) and all(entry.get(k, False) is False for k in bad)
             and entry.get('valid_life_time') != 0 and entry.get('preferred_life_time') != 0)
    prefix = entry['prefixlen']
    _require(type(prefix) is int and 0 < prefix < 32 and 'peer' not in entry)
    subnet = IPv4Network((ip, prefix), strict=False)
    _require(any(subnet.subnet_of(private) for private in _PRIVATE))
    _require(prefix == 31 or IPv4Address(ip) not in (subnet.network_address, subnet.broadcast_address))
    routes = []
    for route in _ip('route'):
        if route['dst'] == 'default':
            continue
        destination = IPv4Network(route['dst'])
        if destination.overlaps(subnet):
            routes.append(route)
    route, = routes
    _require(route['dst'] == str(subnet) and route['dev'] == name and route['scope'] == 'link'
             and route['protocol'] == 'kernel' and route['prefsrc'] == ip
             and route.get('type', 'unicast') == 'unicast' and route.get('flags', []) == []
             and not {'gateway', 'via', 'nexthops', 'nhid', 'encap'} & route.keys())
    return str(subnet), index


def _check_vpn(rule):
    # Recheck the kernel identity, not a client-provided interface prefix.
    link, = [d for d in _ip('link') if d['ifname'] == rule.name or d['ifindex'] == rule.index]
    info = link['linkinfo']
    _require(link['ifname'] == rule.name and link['ifindex'] == rule.index and 'info_slave_kind' not in info)
    if rule.kind == 'WireGuard':
        _require(info['info_kind'] == 'wireguard')
    else:
        driver = 'tap' if rule.kind == 'ZeroTier' else 'tun'
        _require(info['info_kind'] == 'tun' and info['info_data']['type'] == driver)
    _require(_connected(rule.name, rule.ip) == (rule.subnet, rule.index))


def _trusted(info, predicate):
    _require(predicate(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022)


def _regular(path):
    info = os.lstat(path)
    _trusted(info, stat.S_ISREG)
    _require(info.st_nlink == 1)
    return info


@contextmanager
def _directory():
    _trusted(os.lstat('/etc'), stat.S_ISDIR)
    fd = os.open('/etc/ufw', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        _trusted(os.fstat(fd), stat.S_ISDIR)
        yield fd
    finally:
        os.close(fd)


def _read(fd, name, *, empty=False, fingerprint=None):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=fd), 'rb') as stream:
        info = os.fstat(stream.fileno())
        _trusted(info, stat.S_ISREG)
        _require(info.st_nlink == 1 and (empty or info.st_size > 0) and info.st_size <= 4194304)
        data = stream.read(info.st_size + 1)
        _require(len(data) == info.st_size and b'\0' not in data)
        current = os.stat(name, dir_fd=fd, follow_symlinks=False)
        _require(os.path.samestat(current, info) and current.st_ctime_ns == info.st_ctime_ns)
        if fingerprint is not None:
            # Also reject byte-identical inode swaps and change-then-restore.
            fingerprint.update(f'{info.st_dev}:{info.st_ino}:{info.st_ctime_ns};'.encode())
        return data.decode('utf-8')


def _program():
    # Arch 0.36.2: the root CLI takes lockf(/run/ufw.lock). Refuse unknown
    # launchers or backends rather than guessing the locking or rule ABI.
    for path in ('/', '/usr', '/usr/bin', '/usr/lib', '/usr/lib/python3.14',
                 '/usr/lib/python3.14/site-packages', _PACKAGE):
        _trusted(os.lstat(path), stat.S_ISDIR)
    _require(os.access(_UFW, os.X_OK))
    _require(sha256(_read(None, _UFW).encode()).hexdigest() ==
             'fe7cb9f8beb4c6f59b785fea5482c50d2e2ae98ec1c6d124cce38375f133c329')
    modules = ('__init__', 'applications', 'backend', 'backend_iptables', 'common', 'frontend', 'parser', 'util')
    files = {name + '.py' for name in modules}
    _require(set(os.listdir(_PACKAGE)) - {'__pycache__'} == files)
    data = b'\0'.join(_read(None, _PACKAGE + '/' + name, empty=True).encode() for name in sorted(files))
    _require(sha256(data).hexdigest() == 'b2ebde0310f30e542b56fdc644aad978108026d35c9eb9bd2836582943e63229')


@dataclass(frozen=True)
class Snapshot:
    state: str
    other: tuple
    digest: str
    text: str = ''


def _envelope(prefix, suffix):
    # Stock initial file, or the logging/limit sections emitted by the
    # pinned backend. Never treat arbitrary restore commands as boilerplate.
    directions = ('input', 'output', 'forward')
    chains = [f':ufw-user-{d} - [0:0]' for d in directions]
    logs = [f':ufw-{when}-logging-{d} - [0:0]'
            for when in ('before', 'user', 'after') for d in directions]
    logs += [':ufw-logging-deny - [0:0]', ':ufw-logging-allow - [0:0]']
    limits = [':ufw-user-limit - [0:0]', ':ufw-user-limit-accept - [0:0]']
    if prefix not in (chains, chains + logs, chains + logs + limits):
        return False
    if not suffix:
        return prefix == chains
    if suffix[:2] != ['', '### LOGGING ###'] or '### END LOGGING ###' not in suffix:
        return False
    end = suffix.index('### END LOGGING ###')
    for line in suffix[2:end]:
        if not re.fullmatch(
                r'-(?:A|I) ufw-(?:(?:before|after|user)-logging-(?:input|output|forward)|logging-(?:deny|allow))'
                r'(?: -m conntrack --ctstate INVALID)? -j (?:RETURN|LOG --log-prefix "\[UFW (?:AUDIT INVALID|AUDIT|BLOCK|ALLOW)\] ")'
                r'(?: -m conntrack --ctstate NEW)?(?: -m limit --limit 3/min --limit-burst 10)?', line):
            return False
    tail = suffix[end + 1:]
    if prefix == chains + logs:
        return not tail
    limit_log = '-A ufw-user-limit -m limit --limit 3/minute -j LOG --log-prefix "[UFW LIMIT BLOCK] "'
    return (prefix == chains + logs + limits and tail[:2] == ['', '### RATE LIMITING ###']
            and tail[2:-3] in ([], [limit_log]) and tail[-3:] == [
                '-A ufw-user-limit -j REJECT', '-A ufw-user-limit-accept -j ACCEPT', '### END RATE LIMITING ###'])


def _saved(fd, rule):
    fingerprint = sha256()
    config = _read(fd, 'ufw.conf', fingerprint=fingerprint)
    rules = _read(fd, 'user.rules', fingerprint=fingerprint)
    fingerprint.update((config + '\0' + rules).encode())
    digest = fingerprint.hexdigest()
    lines = config.splitlines()
    _require([s.strip() for s in lines if 'ENABLED' in s.upper() and not s.lstrip().startswith('#')] == ['ENABLED=yes'])
    lines = rules.splitlines()
    markers = ('*filter', '### RULES ###', '### END RULES ###', 'COMMIT')
    _require(all(lines.count(s) == 1 for s in markers))
    start, begin, end, commit = map(lines.index, markers)
    _require(start < begin < end < commit)
    if (start != 0 or commit != len(lines) - 1 or rules != '\n'.join(lines) + '\n'
            or not _envelope(lines[1:begin], lines[end + 1:commit])):
        return Snapshot('conflict', (), digest)
    return Snapshot(*_classify(lines[begin + 1:end], rule), digest, rules)


def _edited(text, rule, remove):
    block = f'{rule.header}\n{rule.body}\n'
    marker = '### END RULES ###\n'
    _require(text.count(marker) == 1 and text.count(block) == int(remove))
    # UFW's generated layout separates tuples and the footer with a blank line.
    if marker + '\n### LOGGING ###\n' in text and (not remove or block + '\n' in text):
        block += '\n'
    if remove:
        return text.replace(block, '', 1)
    return text.replace(marker, block + marker, 1)


def _unrelated(header, bodies, rule):
    # Only simple, independently disjoint UFW tuples with their exact body.
    match = re.fullmatch(
        r'### tuple ### (allow|deny) (tcp|udp|any) ([1-9][0-9]{0,4}) ([0-9./]+) any ([0-9./]+) '
        r'(in|out)(?:_([a-zA-Z0-9][a-zA-Z0-9_.-]{0,14}))?(?: comment=(?:[0-9a-f]{2})+)?', header)
    if not match:
        return False
    action, proto, port, dst, src, direction, device = match.groups()
    if int(port) > 65535 or (proto != 'udp' and int(port) == rule.port and IPv4Address(rule.ip) in IPv4Network(dst)):
        return False
    for addr in (src, dst):
        net = IPv4Network(addr)
        if addr not in (str(net), str(net.network_address)):
            return False
    body = f'-A ufw-user-{direction}put'
    if device:
        body += f' -{direction[0]} {device}'
    body += f' -p {proto}'
    if dst != '0.0.0.0/0':
        body += f' -d {dst}'
    body += f' --dport {port}'
    if src != '0.0.0.0/0':
        body += f' -s {src}'
    body += ' -j ACCEPT' if action == 'allow' else ' -j DROP'
    if proto == 'any':
        return bodies == [body.replace(' -p any ', f' -p {p} ') for p in ('tcp', 'udp')]
    return bodies == [body]


def _classify(section, rule):
    found = False
    other = []
    i = 0
    while i < len(section):
        line = section[i]
        i += 1
        if not line.strip():
            continue
        start = i
        while i < len(section) and section[i].startswith('-A '):
            i += 1
        lines = section[start:i]
        if not found and line == rule.header and lines == [rule.body]:
            found = True
        elif _unrelated(line, lines, rule):
            other.append(line)
            other.extend(lines)
        else:
            return 'conflict', ()
    return ('configured' if found else 'missing'), tuple(other)


def _check_directory(fd):
    _require(os.path.samestat(os.fstat(fd), os.lstat('/etc/ufw')))


def _check_lock(fd):
    held = os.fstat(fd)
    _trusted(held, stat.S_ISREG)
    _require(held.st_nlink == 1 and held.st_size == 0 and os.path.samestat(held, _regular(_LOCK)))


@contextmanager
def _native_lock():
    # Same POSIX record lock as ufw.util.create_lock; never truncate or
    # unlink. Closing ANY fd for this inode would drop our process's lock.
    _trusted(os.lstat('/run'), stat.S_ISDIR)
    flags = os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        prior = _regular(_LOCK)
    except FileNotFoundError:
        prior = None
        flags |= os.O_CREAT | os.O_EXCL
    fd = os.open(_LOCK, flags, 0o600)
    try:
        _require(prior is None or os.path.samestat(prior, os.fstat(fd)))
        _check_lock(fd)
        fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _check_lock(fd)
        yield fd
    finally:
        os.close(fd)


def _preflight():
    apps = '/etc/ufw/applications.d'
    _trusted(os.lstat(apps), stat.S_ISDIR)
    _trusted(os.lstat('/etc/default'), stat.S_ISDIR)
    _regular('/etc/default/ufw')
    for name in ('user6.rules', 'before.rules', 'before6.rules', 'after.rules', 'after6.rules'):
        _regular('/etc/ufw/' + name)
    for name in os.listdir(apps):
        _regular(apps + '/' + name)
    _regular('/usr/bin/ip')

    # Arch's iptables is a multicall symlink in the trusted /usr/bin.
    _require(os.readlink('/usr/bin/iptables') == 'xtables-nft-multi')
    _regular('/usr/bin/xtables-nft-multi')


def _iptables(*args):
    proc = subprocess.run(['/usr/bin/iptables', *args], env=_ENV, cwd='/', timeout=3,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    _require(proc.returncode == 0 and not proc.stderr and len(proc.stdout) <= 4194304)
    return proc.stdout.decode('utf-8')


def _kernel_input(text):
    # Translate only previously validated simple bodies to iptables -S form.
    expected = []
    for line in text.splitlines():
        if not line.startswith('-A ufw-user-input '):
            continue
        parts = line.split()[2:]
        opts = dict(zip(parts[::2], parts[1::2], strict=True))
        row = '-A ufw-user-input'
        for key in ('-s', '-d'):
            if key in opts:
                row += f' {key} {IPv4Network(opts[key])}'
        if '-i' in opts:
            row += ' -i ' + opts['-i']
        proto = opts['-p']
        expected.append(f"{row} -p {proto} -m {proto} --dport {opts['--dport']} -j {opts['-j']}")
    return expected


def _active(text):
    lines = _iptables('-S').splitlines()
    for direction in ('input', 'output', 'forward'):
        _require(lines.count('-N ufw-user-' + direction) == 1)
    jumps = [line for line in lines if line.endswith((' -j ufw-user-input', ' -g ufw-user-input'))]
    _require(jumps == ['-A INPUT -j ufw-user-input'] or (
        jumps == ['-A ufw-before-input -j ufw-user-input'] and lines.count('-A INPUT -j ufw-before-input') == 1))
    # An orphan, a duplicate, reordering or an opaque match in the target
    # chain is not ours. Other chains and the entire IPv6 family stay intact.
    actual = [line for line in lines if line.split(maxsplit=2)[:2] == ['-A', 'ufw-user-input']]
    return actual == _kernel_input(text) and len(actual) == len(set(actual))


def _confirm(fd=1):
    with socket.socket(fileno=os.dup(fd)) as channel:
        _require(channel.family == socket.AF_UNIX and channel.type == socket.SOCK_SEQPACKET)
        challenge = os.urandom(32)
        deadline = time.monotonic() + 5
        channel.settimeout(5)
        channel.sendall(challenge)
        channel.settimeout(deadline - time.monotonic())
        _require(channel.recv(33) == challenge and time.monotonic() < deadline)
        return deadline


def _listener(rule):
    # Linux inet_diag_req_v2 / inet_diag_msg. Unlike /proc/net/tcp, this
    # exposes idiag_if (SO_BINDTODEVICE). Accept only a complete kernel dump.
    diag, listen = 20, 10  # SOCK_DIAG_BY_FAMILY, TCP_LISTEN
    request = struct.pack('=IHHII4BI48x', 72, diag, 0x301, 1, 0,
                          socket.AF_INET, socket.IPPROTO_TCP, 0, 0, 1 << listen)
    address = IPv4Address(rule.ip).packed
    matches = 0
    deadline = time.monotonic() + 2
    with socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 4) as sock:  # NETLINK_SOCK_DIAG
        sock.settimeout(2)
        sock.sendto(request, (0, 0))
        while True:
            sock.settimeout(deadline - time.monotonic())
            packet, _, flags, peer = sock.recvmsg(65536)
            _require(packet and peer == (0, 0) and not flags & socket.MSG_TRUNC)
            offset = 0
            while offset < len(packet):
                size, kind, attrs, seq, _ = struct.unpack_from('=IHHII', packet, offset)
                _require(16 <= size <= len(packet) - offset and seq == 1 and not attrs & 0x10)  # DUMP_INTR
                body = packet[offset + 16:offset + size]
                offset += (size + 3) & ~3
                if kind == 3:  # NLMSG_DONE
                    _require(offset == len(packet) and body == bytes(4) and matches == 1)
                    return
                _require(kind == diag and len(body) >= 72 and body[:2] == bytes((socket.AF_INET, listen)))
                if int.from_bytes(body[4:6], 'big') == rule.port and body[8:12] in (address, bytes(4)):
                    _require(body[8:12] == address and struct.unpack_from('=I', body, 40)[0] == rule.index)
                    matches += 1


@contextmanager
def _stage(fd, text):
    # A sibling on the same filesystem, never a path supplied by the caller.
    # Decline ACLs/xattrs and special modes rather than silently dropping them.
    with os.fdopen(os.open('user.rules', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), 'rb') as src:
        info = os.fstat(src.fileno())
        _trusted(info, stat.S_ISREG)
        _require(info.st_nlink == 1 and info.st_mode & 0o7711 == 0o600 and not os.listxattr(src.fileno()))
    data = text.encode()
    _require(len(data) <= 4194304)
    name = '.reactor-' + os.urandom(16).hex()
    published = False
    tmp = os.open(name, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o600, dir_fd=fd)
    try:
        with os.fdopen(tmp, 'wb') as stream:
            _require(stream.write(data) == len(data))
            stream.flush()
            os.fchown(tmp, info.st_uid, info.st_gid)
            os.fchmod(tmp, stat.S_IMODE(info.st_mode))
            os.fsync(tmp)
            staged = os.fstat(tmp)
            _require(not os.listxattr(tmp) and (staged.st_uid, staged.st_gid, staged.st_mode) ==
                     (info.st_uid, info.st_gid, info.st_mode))

        def publish():
            nonlocal published
            current = os.stat(name, dir_fd=fd, follow_symlinks=False)
            _require(os.path.samestat(current, staged) and current.st_ctime_ns == staged.st_ctime_ns)
            os.replace(name, 'user.rules', src_dir_fd=fd, dst_dir_fd=fd)
            published = True
            os.fsync(fd)
            _require(os.path.samestat(staged, os.stat('user.rules', dir_fd=fd, follow_symlinks=False)))
        yield publish
    finally:
        if not published:
            os.unlink(name, dir_fd=fd)


def _observed(lock, fd, rule, before, text, remove):
    # Never infer the effect from a subprocess status or a successful rename.
    after = _saved(fd, rule)
    live = _active(text)
    _check_lock(lock)
    _check_directory(fd)
    if live and after == before:
        return SAVED_ONLY if remove else LIVE_ONLY
    if (live and after.state == ('missing' if remove else 'configured')
            and after.text == text and after.other == before.other):
        return BOTH_ABSENT if remove else BOTH_PRESENT
    return UNCERTAIN


def _pending_time():
    return time.clock_gettime_ns(time.CLOCK_BOOTTIME)


class _Pending:
    """One boot-local intent under the native lock, never a caller-supplied path.

    Intent alone cannot authorize adoption. Append the witness only after the
    command returned cleanly AND we saw the exact transition under this lock.
    Missing, stale or ambiguous evidence requires administrator inspection.
    """
    def __init__(self, lock, rule, before, text, remove):
        held = os.fstat(lock)
        chain = sha256('\n'.join(_kernel_input(text)).encode()).hexdigest()
        self.binding = ' '.join([*rule.request(remove, before.digest), chain,
                                 str(held.st_dev), str(held.st_ino), str(held.st_ctime_ns)])
        self.identity = None

    def _data(self, info, stamp):
        return f'v1 {stamp} {info.st_dev} {info.st_ino} {self.binding}\n'.encode('ascii')

    def _check(self, fd):
        info = os.fstat(fd)
        _trusted(info, stat.S_ISREG)
        _require(stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1 and not os.listxattr(fd))
        current = _regular(_PENDING)
        _require(os.path.samestat(info, current) and info.st_ctime_ns == current.st_ctime_ns)
        return info

    def _write(self, fd, data):
        _require(os.write(fd, data) == len(data))
        os.fsync(fd)
        self.identity = self._check(fd)

    def start(self):
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        fd = os.open(_PENDING, flags, 0o600)
        try:
            self._write(fd, self._data(self._check(fd), _pending_time()))
        finally:
            os.close(fd)
        _require(self.matches(verified=False))

    def matches(self, *, verified=True):
        try:
            prior = _regular(_PENDING)  # reject links and special files before open
            _require(0 < prior.st_size <= 1024 and stat.S_IMODE(prior.st_mode) == 0o600)
            fd = os.open(_PENDING, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                data = os.read(fd, 1025)
                info = self._check(fd)
            finally:
                os.close(fd)
            _require(os.path.samestat(prior, info) and len(data) == info.st_size <= 1024)
            if self.identity is not None:
                _require(os.path.samestat(self.identity, info) and self.identity.st_ctime_ns == info.st_ctime_ns)
            stamp = int(data.split(b' ', 2)[1])
            _require(0 <= _pending_time() - stamp < 300_000_000_000)
            _require(data == self._data(info, stamp) + (b'verified\n' if verified else b''))
            self.identity = info
            return True
        except (OSError, ValueError, IndexError):
            return False

    def witness(self):
        _require(self.matches(verified=False))
        fd = os.open(_PENDING, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = self._check(fd)
            _require(os.path.samestat(self.identity, info) and self.identity.st_ctime_ns == info.st_ctime_ns)
            self._write(fd, b'verified\n')
        finally:
            os.close(fd)
        _require(self.matches())

    def clear(self):
        current = _regular(_PENDING)
        _require(os.path.samestat(self.identity, current) and self.identity.st_ctime_ns == current.st_ctime_ns)
        os.unlink(_PENDING)


def _transaction(args):
    rule, action, digest = _request(args)
    _program()
    with _native_lock() as lock, _directory() as fd:
        before = _saved(fd, rule)
        if before.digest != digest or before.state == 'conflict':
            return CONFLICT
        remove = before.state == 'configured'
        check = action == 'check'
        repair = action in ('reconcile-allow', 'reconcile-remove')
        if not check and remove != (action in ('delete', 'reconcile-remove')):
            return CONFLICT
        _preflight()
        text = _edited(before.text, rule, remove)
        pending = _Pending(lock, rule, before, text, remove)

        def inspect():
            try:
                if _active(before.text):
                    return CONFLICT if repair else 0
                if (check or repair) and pending.matches() and _active(text):
                    return SAVED_ONLY if remove else LIVE_ONLY
                return CONFLICT
            except (OSError, ValueError, subprocess.SubprocessError):
                if check:
                    return UNCERTAIN
                raise

        initial = inspect()
        if initial in (CONFLICT, UNCERTAIN):
            return initial
        deadline = _confirm()
        _check_vpn(rule)
        _listener(rule)

        def unchanged():
            _check_lock(lock)
            _check_directory(fd)
            return _saved(fd, rule) == before

        def revalidate():
            current = inspect()
            if current == UNCERTAIN:
                return UNCERTAIN
            _listener(rule)
            if current != initial or not unchanged():
                return CONFLICT
            if (not check or initial != 0) and not pending.matches(verified=check or repair):
                return CONFLICT
            _require(time.monotonic() < deadline)
            return 0

        if not unchanged():
            return CONFLICT
        if check:
            return revalidate() or initial

        attempted = awaiting_verification = failed = False
        try:
            with _stage(fd, text) as publish:
                if not repair:
                    try:
                        pending.start()
                    except FileExistsError:
                        return CONFLICT
                try:
                    if revalidate():
                        return CONFLICT
                    # No UFW rewrite/reload, positional delete, retry or rollback.
                    attempted = True
                finally:
                    if not attempted and not repair:
                        pending.clear()
                if not repair:
                    _require(_iptables('-D' if remove else '-A', *rule.body.split()[1:]) == '')
                    awaiting_verification = True
                    transitioned = _active(text) and unchanged()
                    awaiting_verification = False
                    _require(transitioned)
                    pending.witness()
                    _require(_active(text) and unchanged() and pending.matches())
                publish()
        except (Exception, SystemExit):
            if not attempted:
                raise
            failed = True

        # Diagnose even when iptables raised after applying the change. A lost
        # command acknowledgement is not authority to repair a later match.
        try:
            observed = _observed(lock, fd, rule, before, text, remove)
            if observed in (BOTH_ABSENT, BOTH_PRESENT):
                pending.clear()
                return observed if failed else 0
            if awaiting_verification and observed in (LIVE_ONLY, SAVED_ONLY):
                pending.witness()  # transient read failure; exact transition now proven
            elif not repair and pending.matches(verified=False):
                pending.clear()
            return observed
        except (Exception, SystemExit):
            return UNCERTAIN


def main(args):
    try:
        _require(os.getuid() == os.geteuid() == 0 and sys.flags.isolated and sys.flags.no_site
                 and sys.flags.dont_write_bytecode and sys.version_info[:2] == (3, 14))
        os.chdir('/')
        os.environ.clear()
        os.environ.update(_ENV)
        return _transaction(args)
    except (Exception, SystemExit):
        return FAILED
