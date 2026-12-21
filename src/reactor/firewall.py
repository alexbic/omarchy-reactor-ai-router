"""Client-only inspection and explicit management of a saved IPv4 VPN UFW rule."""
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
from ipaddress import IPv4Address, IPv4Network
import json
import os
import re
import stat
import subprocess

from .tunnels import _addresses, _up

_ENV = {'PATH': '/usr/bin', 'LC_ALL': 'C'}
_UFW = '/usr/bin/ufw'

_PRIVATE = tuple(map(IPv4Network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))


def _require(condition):
    if not condition:
        raise ValueError('unavailable')


def _arguments(args):
    action, target, flag, generation, *scope = args
    _require(action in ('firewall-info', 'firewall-allow', 'firewall-remove'))
    _require(flag == '--generation' and re.fullmatch('[0-9a-f]{16}', generation))
    if action == 'firewall-info':
        _require(not scope)
        confirmed = None
    else:
        subnet_flag, subnet, port_flag, port = scope
        _require(subnet_flag == '--subnet' and port_flag == '--port')
        confirmed = (subnet, port)
    mode, name, ip = target.split(':')
    _require(mode == 'vpn' and name != 'lo' and re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_.-]{0,14}', name))
    address = IPv4Address(ip)
    _require(str(address) == ip and any(address in network for network in _PRIVATE))
    return action, (name, ip, generation), confirmed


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


def _binding(control, name, ip, generation):
    status = control()
    _require(status['accessProfile'] == 'network' and status['generation'] == generation)
    network = status['network']
    _require(network['mode'] == 'vpn' and network['active'] is True)
    port = network['port']
    _require(type(port) is int and 1 <= port <= 65535)
    row, = [r for r in network['bindings'] if r['ip'] == ip]
    _require(row['name'] == name and row['url'] == f'http://{ip}:{port}/v1')
    _require(row['kind'] in ('ZeroTier', 'WireGuard', 'Tailscale', 'NetBird'))
    return row['kind'], port


def _ip(operation):
    proc = subprocess.run(['/usr/bin/ip', '-j', '-4', operation], env=_ENV, cwd='/', timeout=3,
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
    _require(_up(dev) and ip in _addresses(dev))
    entry, = [a for d in devices for a in d['addr_info'] if a['local'] == ip]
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


def _resolve(control, name, ip, generation):
    kind, port = _binding(control, name, ip, generation)
    info = control('network-info', '', generation)
    row, = [r for r in info['interfaces'] if r['ip'] == ip]
    _require(row['name'] == name and row['kind'] == kind)
    subnet, index = _connected(name, ip)
    # Inventory may block; loss of the listener need not change the generation.
    _require(_binding(control, name, ip, generation) == (kind, port))
    return Rule(name, ip, kind, port, subnet, index)


def _trusted(info, predicate):
    _require(predicate(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022)


def _program():
    _trusted(os.lstat(_UFW), stat.S_ISREG)
    _require(os.access(_UFW, os.X_OK))


@contextmanager
def _locked():
    # Stable across user.rules atomic replacements. Only coordinates Reactor
    # clients, not other administrators or changes while Polkit is open.
    _trusted(os.lstat('/etc'), stat.S_ISDIR)
    fd = os.open('/etc/ufw', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        _trusted(os.fstat(fd), stat.S_ISDIR)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield fd
    finally:
        os.close(fd)


def _read(fd, name):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=fd), 'rb') as stream:
        info = os.fstat(stream.fileno())
        _trusted(info, stat.S_ISREG)
        _require(info.st_nlink == 1 and 0 < info.st_size <= 4194304)
        data = stream.read(info.st_size + 1)
        _require(len(data) == info.st_size and b'\0' not in data)
        current = os.stat(name, dir_fd=fd, follow_symlinks=False)
        _require(os.path.samestat(current, info) and current.st_ctime_ns == info.st_ctime_ns)
        return data.decode('utf-8')


def _saved(fd, rule):
    _program()
    lines = _read(fd, 'ufw.conf').splitlines()
    _require([s.strip() for s in lines if 'ENABLED' in s.upper() and not s.lstrip().startswith('#')] == ['ENABLED=yes'])
    lines = _read(fd, 'user.rules').splitlines()
    markers = ('*filter', '### RULES ###', '### END RULES ###', 'COMMIT')
    _require(all(lines.count(s) == 1 for s in markers))
    start, begin, end, commit = map(lines.index, markers)
    _require(start < begin < end < commit)
    outside = lines[:begin] + lines[end + 1:]
    if any('### tuple' in line or ' ufw-user-input ' in line for line in outside):
        return 'conflict', ()
    return _classify(lines[begin + 1:end], rule)


def _disjoint(rule, protocol, port, destination):
    # Accept only provably unrelated rules; ranges and unknown syntax fail closed.
    if protocol == 'udp':
        return True
    if port and re.fullmatch('[1-9][0-9]{0,4}', port) and int(port) != rule.port:
        return True
    return bool(destination and IPv4Address(rule.ip) not in IPv4Network(destination))


def _unrelated(header, bodies, rule):
    words = header.split()
    if words[:3] != ['###', 'tuple', '###'] or len(words) < 10 or not bodies:
        return False
    if not _disjoint(rule, *words[4:7]):
        return False
    # UFW matches tuples; check the independent packet-filter representation too.
    for line in bodies:
        parts = line.split()
        if len(parts) < 4 or parts[0] != '-A' or len(parts) % 2:
            return False
        options = dict(zip(parts[2::2], parts[3::2]))
        if (len(options) * 2 != len(parts) - 2 or not options.keys() <= {
                '-i', '-o', '-p', '-s', '-d', '-m', '--sport', '--dport', '-j', '--comment'}
                or not _disjoint(rule, options.get('-p'), options.get('--dport'), options.get('-d'))):
            return False
    return True


def _classify(section, rule):
    header = (f'### tuple ### allow tcp {rule.port} {rule.ip} any {rule.subnet} '
              f'in_{rule.name} comment={rule.label.encode().hex()}')
    body = (f'-A ufw-user-input -i {rule.name} -p tcp -d {rule.ip} '
            f'--dport {rule.port} -s {rule.subnet} -j ACCEPT')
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
        if not found and line == header and lines == [body]:
            found = True
        elif _unrelated(line, lines, rule):
            other.append(line)
            other.extend(lines)
        else:
            return 'conflict', ()
    return ('configured' if found else 'missing'), tuple(other)


def _quiet(argv, env, timeout):
    return subprocess.run(argv, cwd='/', env=env, timeout=timeout, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode


def _edit(fd, control, target, rule, state, other, remove):
    wanted = 'missing' if remove else 'configured'
    # No shell, interpreter, user file or arbitrary argv in the privileged path.
    cmd = [_UFW] + (['delete'] if remove else []) + [
        'allow', 'in', 'on', rule.name, 'proto', 'tcp', 'from', rule.subnet,
        'to', rule.ip, 'port', str(rule.port), 'comment', rule.label]
    reason = ('Reactor: удалить правило UFW для VPN' if remove else
              'Reactor: разрешить TCP из подключённой подсети VPN в UFW')
    desktop = dict(_ENV, OMARCHY_PATH='/usr/share/omarchy')
    for key in ('XDG_RUNTIME_DIR', 'WAYLAND_DISPLAY', 'DBUS_SESSION_BUS_ADDRESS', 'HYPRLAND_INSTANCE_SIGNATURE'):
        if key in os.environ:
            desktop[key] = os.environ[key]
    expect = ['/usr/bin/omarchy-shell', 'omarchy.polkit', 'expect', ' '.join(cmd), reason]
    reply = subprocess.run(expect, cwd='/', env=desktop, timeout=5, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if reply.returncode != 0 or reply.stdout.strip() != b'ok':
        return rule.result('failed')

    # UFW can update a foreign comment on allow and ignores comments on delete.
    # Recheck both representations right before handoff. Direct pkexec cannot
    # close a race with an independent administrator during authentication.
    _require(_resolve(control, *target) == rule)
    before, remaining = _saved(fd, rule)
    if before != state or remaining != other:
        return rule.result('conflict' if before == 'conflict' else 'failed')
    try:
        code = _quiet(['/usr/bin/pkexec', '--disable-internal-agent', *cmd], _ENV, 120)
    except (OSError, subprocess.SubprocessError):
        code = -1
    _require(_resolve(control, *target) == rule)
    after, remaining = _saved(fd, rule)
    if code == 126:
        return rule.result('cancelled')
    if code or after != wanted or remaining != other:
        return rule.result('failed')
    return rule.result(after)


def _isolated_edit(fd, control, target, rule, state, other, remove):
    # Single-threaded reactorctl only. The panel can kill its direct child;
    # the worker inherits the same open file description (and its flock).
    rx, tx = os.pipe()
    with os.fdopen(rx, 'rb') as reader, os.fdopen(tx, 'wb', buffering=0) as writer:
        pid = os.fork()
        if pid == 0:
            code = 1
            try:
                os.setsid()
                # Drop the read end and all panel pipes, including non-stdio FDs.
                with open(os.devnull, 'r+b', buffering=0) as null:
                    for stream in (0, 1, 2):
                        if stream not in (fd, tx):
                            os.dup2(null.fileno(), stream)
                for entry in map(int, os.listdir('/proc/self/fd')):
                    if entry > 2 and entry not in (fd, tx):
                        os.closerange(entry, entry + 1)  # listdir's own FD is already closed
                result = _edit(fd, control, target, rule, state, other, remove)
                payload = result['state'].encode('ascii')
                if writer.write(payload) == len(payload):
                    code = 0
            finally:
                # Never unwind into the CLI, even on EPIPE after readback.
                os._exit(code)
        writer.close()
        _, status = os.waitpid(pid, 0)
        _require(status == 0)
        result = reader.read(16).decode('ascii')
        _require(result in ('missing' if remove else 'configured', 'cancelled', 'conflict', 'failed'))
        return rule.result(result)


def command(args, control):
    failure = 'unavailable'
    try:
        action, target, confirmed = _arguments(args)
        _require(os.getuid() == os.geteuid() != 0)
        with _locked() as fd:
            rule = _resolve(control, *target)
            if action != 'firewall-info':
                _require(confirmed == (rule.subnet, str(rule.port)))
            state, other = _saved(fd, rule)
            remove = action == 'firewall-remove'
            if action == 'firewall-info' or state in ('conflict', 'missing' if remove else 'configured'):
                return rule.result(state)
            failure = 'failed'
            return _isolated_edit(fd, control, target, rule, state, other, remove)
    except Exception:
        # No raw IPC, command or OS diagnostics cross the panel boundary.
        pass
    return dict(state=failure, subnet='', port=0)
