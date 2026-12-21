"""Unprivileged preflight and explicit Omarchy Polkit handoff for the VPN observer."""
from hashlib import sha256
import os
from pathlib import Path
import stat
import subprocess

# Release pin, not a hash computed from the checkout at runtime. The pinned module
# in turn fixes the six source digests, sizes, destinations and systemd actions.
_ADMIN_SIZE = 19969
_ADMIN_SHA = '5b840bcbafc355ea9a011ecc41377638ba15cb305ce64d8b10751c5cd21ac20c'
_BOOTSTRAP = (
    'import hashlib,sys;f=sys.stdin.buffer;'
    f'd=f.read({_ADMIN_SIZE});hashlib.sha256(d).hexdigest()=="{_ADMIN_SHA}" '
    'or sys.exit("Invalid Reactor helper release");exec(d);'
)
_PYTHON = '/usr/bin/python3'
_SHELL = '/usr/bin/omarchy-shell'
_PKEXEC = '/usr/bin/pkexec'


def _source(repo, name, size, digest):
    path = repo
    for part in Path(name).parts:
        if not stat.S_ISDIR(path.lstat().st_mode):
            raise SystemExit('Unexpected Reactor helper source directory')
        path = path / part
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size != size:
        raise SystemExit('Unexpected Reactor helper source: ' + name)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as file:
        data = file.read(size + 1)
    if len(data) != size or sha256(data).hexdigest() != digest:
        raise SystemExit('Reactor helper release mismatch: ' + name)
    return data


def _run(repo, action):
    if os.geteuid() == 0 or os.getuid() != os.geteuid():
        raise SystemExit('Run Reactor setup as the desktop user')
    try:
        data = _source(repo, 'ops/helper_admin.py', _ADMIN_SIZE, _ADMIN_SHA)
        from ops import helper_admin as admin
        deployment = admin.Deployment(str(os.getuid()))
        if action == 'managed':
            return deployment.managed()
        installed = deployment.inspect()
        if action == 'remove' and installed is None:
            return
        for program in (_PYTHON, _SHELL, _PKEXEC, '/usr/bin/systemctl'):
            if not os.access(program, os.X_OK):
                raise SystemExit('Missing required command: ' + program)
        if action != 'remove':
            data += b''.join(_source(repo, *pin) for pin in admin.PINS)
        if action == 'check':
            return
        if action == 'install':
            reason = 'Reactor: установить наблюдатель VPN с проверкой ZeroTier и включить автозапуск сокета'
            command = _BOOTSTRAP + 'main("install",f)'
        elif action == 'remove':
            reason = 'Reactor: отключить сокеты наблюдателя VPN и удалить его системные файлы'
            command = _BOOTSTRAP + 'main("remove",f)'
        else:
            raise SystemExit('Unknown Reactor helper operation')
        cmd = [_PYTHON, '-IBS', '-c', command]
        print(reason + '. SHA-256 сверяет код установки с проверенной версией.', flush=True)
        expect = [_SHELL, '-q', 'omarchy.polkit', 'expect', ' '.join(cmd), reason]
        if subprocess.run(expect, check=False).returncode:
            raise SystemExit('Omarchy Polkit prompt unavailable')
        status = subprocess.run([_PKEXEC, '--disable-internal-agent', *cmd], cwd='/',
                                input=data, check=False).returncode
        if status in (126, 127):
            raise SystemExit(f'Reactor helper authorization cancelled or denied ({status})')
        if status:
            raise SystemExit('Reactor helper setup failed; verify the installation before retrying')
    except OSError as exc:
        raise SystemExit(f'Reactor helper setup unavailable: {exc.strerror or type(exc).__name__}') from None


def managed(repo: Path) -> bool:
    """Identify this user's installation or verified pending work, without Polkit."""
    return _run(repo, 'managed')


def check(repo: Path) -> None:
    _run(repo, 'check')


def install(repo: Path) -> None:
    _run(repo, 'install')


def remove(repo: Path) -> None:
    _run(repo, 'remove')