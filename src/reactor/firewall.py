"""Client-only inspection and explicit management of a saved IPv4 VPN UFW rule."""
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import threading

from . import ufw_transaction as ufw
from .ufw_transaction import Rule, _ENV, _require, _saved

# Release pin, never computed from a mutable checkout at authorization time.
_SIZE = 29168
_SHA = '3f17965d260d4a2df691a160b70b75ac583613defe7da062c28be57a1e7c5d05'
_BOOTSTRAP = (
    '"Reactor UFW";import hashlib,sys;'
    f'd=sys.stdin.buffer.read({_SIZE + 1});'
    f'len(d)=={_SIZE} and hashlib.sha256(d).hexdigest()=="{_SHA}" or sys.exit({ufw.FAILED});'
    'exec(d);sys.exit(main(sys.argv[1:]))'
)


def _payload():
    path = Path(__file__).with_name('ufw_transaction.py')
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), 'rb') as stream:
        info = os.fstat(stream.fileno())
        _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size == _SIZE)
        data = stream.read(_SIZE + 1)
    _require(len(data) == _SIZE and sha256(data).hexdigest() == _SHA)
    return data


_OPERATIONS = {
    'firewall-allow': ('allow', 'Reactor: разрешить TCP из подключённой подсети VPN в UFW'),
    'firewall-remove': ('delete', 'Reactor: удалить правило UFW для VPN'),
    'firewall-check': ('check', 'Reactor: сверить действующее и сохранённое правила UFW для VPN'),
    'firewall-reconcile-allow': ('reconcile-allow', 'Reactor: сохранить действующее разрешение VPN в файле UFW'),
    'firewall-reconcile-remove': ('reconcile-remove', 'Reactor: удалить недействующее разрешение VPN из файла UFW'),
}
_DIAGNOSTICS = {ufw.LIVE_ONLY: 'live-only', ufw.SAVED_ONLY: 'saved-only', ufw.UNCERTAIN: 'uncertain',
                ufw.BOTH_PRESENT: 'both-present', ufw.BOTH_ABSENT: 'both-absent'}


def _arguments(args):
    action, target, flag, generation, *scope = args
    _require(action == 'firewall-info' or action in _OPERATIONS)
    _require(flag == '--generation' and re.fullmatch('[0-9a-f]{16}', generation))
    if action == 'firewall-info':
        _require(not scope)
        confirmed = None
    else:
        subnet_flag, subnet, port_flag, port = scope
        _require(subnet_flag == '--subnet' and port_flag == '--port')
        confirmed = (subnet, port)
    mode, name, ip = target.split(':')
    _require(mode == 'vpn')
    ufw._target(name, ip)
    return action, (name, ip, generation), confirmed


def _binding(control, name, ip, generation):
    status = control()
    _require(status['accessProfile'] == 'network' and status['generation'] == generation)
    network = status['network']
    _require(network['mode'] == 'vpn' and network['active'] is True)
    port = network['port']
    _require(type(port) is int and 1 <= port <= 65535)
    row, = [r for r in network['bindings'] if r['ip'] == ip]
    _require(row['name'] == name and row['url'] == f'http://{ip}:{port}/v1')
    _require(row['kind'] in ufw._KINDS)
    return row['kind'], port


def _resolve(control, name, ip, generation):
    kind, port = _binding(control, name, ip, generation)
    info = control('network-info', '', generation)
    row, = [r for r in info['interfaces'] if r['ip'] == ip]
    _require(row['name'] == name and row['kind'] == kind)
    subnet, index = ufw._connected(name, ip)
    # Inventory may block; loss of the listener need not change the generation.
    _require(_binding(control, name, ip, generation) == (kind, port))
    return Rule(name, ip, kind, port, subnet, index)


@contextmanager
def _locked():
    # Coordinate Reactor clients across Polkit and the independent readback.
    # The privileged worker separately locks the native UFW writer inode.
    with ufw._directory() as fd:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield fd


def _respond(channel, control, target, rule):
    # The detached, unprivileged worker alone can contact the control socket.
    # Echo exactly one unpredictable post-authorization challenge, never IPC data.
    with channel:
        try:
            channel.settimeout(120)
            challenge = channel.recv(33)
            _require(len(challenge) == 32 and _resolve(control, *target) == rule)
            channel.sendall(challenge)
            return True
        except Exception:
            pass  # EOF is refusal, including on stale generation or IPC failure.


def _authorized(cmd, data, control, target, rule):
    # Keep stdin strictly payload + EOF (including the extra-byte check).
    # pkexec only inherits standard descriptors; fd 1 is a private duplex pair.
    worker, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    acknowledged = threading.Event()

    def respond():
        if _respond(worker, control, target, rule):
            acknowledged.set()

    with child:
        responder = threading.Thread(target=respond, daemon=True)
        responder.start()
        code = subprocess.run(['/usr/bin/pkexec', '--disable-internal-agent', *cmd], cwd='/', env=_ENV,
                              timeout=120, input=data, stdout=child.fileno(), stderr=subprocess.DEVNULL).returncode
    if code == 0 or code in _DIAGNOSTICS:
        responder.join(timeout=1)
        if not acknowledged.is_set():
            return ufw.UNCERTAIN
    return code


def _wanted(action, snapshot):
    if action == 'firewall-check':
        return snapshot.state
    return 'missing' if action.endswith('-remove') else 'configured'


def _edit(fd, control, target, rule, snapshot, action):
    verb, reason = _OPERATIONS[action]
    data = _payload()
    cmd = ['/usr/bin/python3', '-IBS', '-c', _BOOTSTRAP, *rule.operation(verb, snapshot.digest)]
    desktop = dict(_ENV, OMARCHY_PATH='/usr/share/omarchy')
    for key in ('XDG_RUNTIME_DIR', 'WAYLAND_DISPLAY', 'DBUS_SESSION_BUS_ADDRESS', 'HYPRLAND_INSTANCE_SIGNATURE'):
        if key in os.environ:
            desktop[key] = os.environ[key]
    expect = ['/usr/bin/omarchy-shell', 'omarchy.polkit', 'expect', ' '.join(cmd), reason]
    reply = subprocess.run(expect, cwd='/', env=desktop, timeout=5, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if reply.returncode != 0 or reply.stdout.strip() != b'ok':
        return rule.result('failed')

    _require(_resolve(control, *target) == rule)
    before = _saved(fd, rule)
    if before != snapshot:
        return rule.result('conflict' if before.state == 'conflict' else 'failed')
    try:
        code = _authorized(cmd, data, control, target, rule)
    except FileNotFoundError:
        code = ufw.FAILED
    except (OSError, subprocess.SubprocessError):
        code = ufw.UNCERTAIN
    try:
        _require(_resolve(control, *target) == rule)
        after = _saved(fd, rule)
    except Exception:
        if code in (ufw.FAILED, 126, 127):
            raise  # early refusal, no transaction effect
        return rule.result('uncertain')
    if code == 126:
        return rule.result('cancelled')
    if code == ufw.CONFLICT:
        return rule.result('conflict')
    if code < 0 or code >= 128 or code == ufw.UNCERTAIN:
        return rule.result('uncertain')
    if code and code not in _DIAGNOSTICS:
        return rule.result('failed')

    # Validate the saved side independently, including non-success observations.
    remove = snapshot.state == 'configured'
    if code in (ufw.LIVE_ONLY, ufw.SAVED_ONLY):
        if code != (ufw.SAVED_ONLY if remove else ufw.LIVE_ONLY) or after != snapshot:
            return rule.result('uncertain')
    elif verb == 'check':
        if code or after != snapshot:
            return rule.result('uncertain')
    elif (code not in (0, ufw.BOTH_ABSENT if remove else ufw.BOTH_PRESENT)
          or after.state != _wanted(action, snapshot) or after.other != snapshot.other
          or after.text != ufw._edited(snapshot.text, rule, remove)):
        return rule.result('uncertain')
    return rule.result(_DIAGNOSTICS.get(code, after.state))


def _isolated_edit(fd, control, target, rule, snapshot, action):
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
                result = _edit(fd, control, target, rule, snapshot, action)
                payload = result['state'].encode('ascii')
                if writer.write(payload) == len(payload):
                    code = 0
            finally:
                # Never unwind into the CLI, even on EPIPE after readback.
                os._exit(code)
        writer.close()
        try:
            _, status = os.waitpid(pid, 0)
            _require(status == 0)
            result = reader.read(16).decode('ascii')
            _require(result in (_wanted(action, snapshot), 'cancelled', 'conflict', 'failed', *_DIAGNOSTICS.values()))
            return rule.result(result)
        except (OSError, ValueError):
            return rule.result('uncertain')


def command(args, control):
    failure = 'unavailable'
    try:
        action, target, confirmed = _arguments(args)
        _require(os.getuid() == os.geteuid() != 0)
        with _locked() as fd:
            rule = _resolve(control, *target)
            if action != 'firewall-info':
                _require(confirmed == (rule.subnet, str(rule.port)))
            ufw._program()
            snapshot = _saved(fd, rule)
            state = snapshot.state
            if action == 'firewall-info' or state == 'conflict':
                return rule.result(state)
            if action in ('firewall-allow', 'firewall-remove') and state == _wanted(action, snapshot):
                # The file alone cannot confirm the live rule. Checking requires explicit consent.
                return rule.result('conflict')
            failure = 'failed'
            return _isolated_edit(fd, control, target, rule, snapshot, action)
    except Exception:
        # No raw IPC, command or OS diagnostics cross the panel boundary.
        pass
    return dict(state=failure, subnet='', port=0)