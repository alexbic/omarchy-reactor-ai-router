"""Installation access profile and local application tokens."""
from contextlib import suppress
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat

# The installer imports this module before the runtime dependencies exist.
_PROFILE = 'access-profile'
_PROFILES = {'local': b'local\n', 'network': b'network\n'}
_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _read_at(directory: int) -> str | None:
    # A missing file is a safe default only on startup, not at write readback.
    try:
        fd = os.open(_PROFILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1
                or info.st_size not in (6, 8)):
            raise ValueError('unsafe access profile')
        data = os.read(fd, 8)
        if len(data) != info.st_size or os.fstat(fd).st_size != info.st_size:
            raise ValueError('unstable access profile')
    finally:
        os.close(fd)
    for profile, expected in _PROFILES.items():
        if data == expected:
            return profile
    raise ValueError('invalid access profile')


def read_profile(private: Path) -> str:
    """Default only a missing marker to Local; report unsafe state to setup."""
    try:
        directory = os.open(private, _DIRECTORY)
    except FileNotFoundError:
        return 'local'
    try:
        return _read_at(directory) or 'local'
    finally:
        os.close(directory)


def write_profile(private: Path, profile: str, *, expected_previous: str | None = None) -> None:
    """Atomically publish the selection in an existing private directory."""
    if not isinstance(profile, str) or profile not in _PROFILES:
        raise ValueError('invalid access profile')
    data = _PROFILES[profile]
    tmp = '.access-' + secrets.token_hex(12)
    directory = os.open(private, _DIRECTORY)
    try:
        old = _read_at(directory)
        if expected_previous is not None and (old or 'local') != expected_previous:
            raise OSError('access profile changed')
        fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                     0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, 'wb', buffering=0) as stream:
                os.fchmod(fd, 0o600)
                if stream.write(data) != len(data):
                    raise OSError('short access profile write')
                os.fsync(fd)
            if _read_at(directory) != old:
                raise OSError('access profile changed')
            os.replace(tmp, _PROFILE, src_dir_fd=directory, dst_dir_fd=directory)
            os.fsync(directory)
            if _read_at(directory) != profile:
                raise OSError('access profile readback failed')
        finally:
            with suppress(FileNotFoundError):
                os.unlink(tmp, dir_fd=directory)
    finally:
        os.close(directory)


class Tokens:
    def __init__(self,path):
        self.path=path
        self.items={}

    def load(self):
        if self.path.exists():
            saved=json.loads(self.path.read_text())
            if not isinstance(saved,list) or len(saved)>16 or not all(
                    isinstance(v,str) and re.fullmatch('[0-9a-f]{64}',v) for v in saved):
                raise ValueError('invalid token store')
            self.items={v[:12]:v for v in saved}

    def update(self,action,value):
        from .paths import atomic
        from .routing import Rejected
        updated=self.items.copy()
        if action=='token-add':
            if not re.fullmatch('[0-9a-f]{64}',value) or value[:12] in updated or len(updated)>=16:
                raise Rejected('invalid_token_or_limit')
            updated[value[:12]]=value
        elif action=='token-revoke' and value in updated:
            del updated[value]
        else:
            raise Rejected('unknown_token')
        atomic(self.path,json.dumps(list(updated.values()))+'\n')
        self.items=updated

    def authorize(self,header):
        from .routing import Rejected
        if header.startswith(b'Bearer rct_'):
            digest=hashlib.sha256(header[7:]).hexdigest()
            if hmac.compare_digest(self.items.get(digest[:12],''),digest):
                return 'client-'+digest[:12]
        raise Rejected('unauthorized',401)
