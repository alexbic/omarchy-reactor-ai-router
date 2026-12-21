"""Authenticated listeners for an HTTPS reverse proxy or explicit VPN address pairs."""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
import hashlib
import hmac
from ipaddress import ip_address
import json
import logging
import re
import secrets
import socket
from typing import TYPE_CHECKING

from aiohttp import web

from .native import atomic
from .routing import Rejected

if TYPE_CHECKING:
    from .tunnels import Tunnel

EXTERNAL = web.AppKey('external', bool)
CHECK_INTERVAL = 1.0
PROBE_TIMEOUT = 10.0
MAX_BINDINGS = 16
log = logging.getLogger(__name__)


def discover(selected=None):
    # Local installations never need the VPN/Helper integration.
    from .tunnels import discover as probe
    return probe(selected)


def interfaces():
    return [dict(name=t.name, ip=t.ip, kind=t.kind) for t in discover()]


def _proxy_url(value):
    # Validate the original string: URL splitters may silently strip controls.
    match = re.fullmatch(r'https://(\[[0-9a-fA-F:.]+\]|[a-zA-Z0-9.-]+)(?::([0-9]{1,5}))?/v1', value)
    if not match or not 1 <= int(match[2] or '443') <= 65535:
        return False
    host = match[1]
    try:
        ip = ip_address(host.strip('[]'))
    except ValueError:
        label = r'[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?'
        return (len(host) <= 253 and all(re.fullmatch(label, part) for part in host.split('.'))
                and not re.fullmatch(r'(?:[0-9]+|0[xX][0-9a-fA-F]+)', host.split('.')[-1]))
    return (host.startswith('[') == (ip.version == 6) and not ip.is_unspecified
            and not ip.is_multicast)


def _vpn_pair(target):
    parts = target.split(':', 2)
    if (len(parts) != 3 or parts[0] != 'vpn' or parts[1] in ('lo', '.', '..')
            or not re.fullmatch(r'[A-Za-z0-9_.+-]{1,15}', parts[1])):
        raise Rejected('invalid_address')
    _, name, ip = parts
    try:
        addr = ip_address(ip)
    except ValueError:
        raise Rejected('invalid_address') from None
    if (str(addr) != ip or '%' in ip or addr.is_unspecified or addr.is_multicast
            or addr.is_loopback or addr.is_link_local or getattr(addr, 'ipv4_mapped', None)):
        raise Rejected('invalid_address')
    return name, ip


def _grant(target, vpn):
    # Ifindex is checked throughout the live session, but can change on reboot.
    return dict(target=target, kind=vpn.kind, source=getattr(vpn, 'source', 'local'),
                network_id=getattr(vpn, 'network_id', ''))


def _grants(cfg):
    target = cfg['target']
    if set(cfg) == {'target', 'salt'} and target.startswith('proxy:') and _proxy_url(target[6:]):
        return [dict(target=target)]
    rows = cfg.get('bindings')
    if (not isinstance(rows, list) or not 1 <= len(rows) <= MAX_BINDINGS
            or set(cfg) != {'target', 'salt', 'bindings'}):
        return []
    seen_ips = set()
    for row in rows:
        if (not isinstance(row, dict) or set(row) != {'target', 'kind', 'source', 'network_id'}
                or not all(isinstance(value, str) for value in row.values())
                or not row['kind'] or not row['source']):
            return []
        _, ip = _vpn_pair(row['target'])
        if ip in seen_ips:
            return []
        seen_ips.add(ip)
    return rows if target == rows[0]['target'] else []


@dataclass
class _Listener:
    target: str
    vpn: 'Tunnel | None'
    runner: web.AppRunner
    sock: socket.socket | None
    watcher: asyncio.Task | None = None

    def check_device(self):
        if self.sock is not None:
            device = self.sock.getsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, 16)
            if self.vpn is None or device.rstrip(b'\0') != self.vpn.name.encode():
                raise Rejected('address_unavailable', 409)

    async def close(self):
        try:
            await self.runner.cleanup()
        finally:
            if self.sock is not None:
                self.sock.close()


class Network:
    def __init__(self, path, key, port, *, enabled=False, on_loss=None, on_activate=None):
        self.path, self.key, self.port = path, key.encode(), port
        self._enabled = enabled is True
        self.on_loss = on_loss
        self.on_activate = on_activate
        self.salt = ''
        self.listeners: dict[str, _Listener] = {}
        self._restores = []
        self._scans = {}
        self._probes = set()
        self._draining = {}
        self._stopping = False
        self.lock = asyncio.Lock()

    def require_enabled(self):
        if not self._enabled:
            raise Rejected('network_disabled', 403)

    @property
    def primary(self):
        return next(iter(self.listeners.values()), None)

    @property
    def runner(self):
        return self.primary.runner if self.primary else None

    @property
    def watcher(self):
        return self.primary.watcher if self.primary else None

    def token(self):
        self.require_enabled()
        if not self.runner or not self.salt:
            raise Rejected('network_disabled', 403)
        return 'rnet_' + hmac.digest(self.key, b'reactor/network/v1/' + self.salt.encode(), 'sha256').hex()

    def _binding(self, vpn):
        host = f'[{vpn.ip}]' if ':' in vpn.ip else vpn.ip
        return dict(name=vpn.name, ip=vpn.ip, kind=vpn.kind, url=f'http://{host}:{self.port}/v1')

    def status(self):
        first = self.primary
        vpn = first.vpn if first else None
        mode = 'vpn' if vpn else 'proxy' if first else 'local'
        bind = vpn.ip if vpn else '127.0.0.1' if first else ''
        status = dict(bind=bind, lastBind=bind, port=self.port, active=bool(first), mode=mode,
                      url=first.target.removeprefix('proxy:') if first else '',
                      interface=vpn.name if vpn else '', suffix=self.token()[-6:] if first else '')
        if vpn:
            status['bindings'] = [self._binding(item.vpn) for item in self.listeners.values()]
            status['url'] = status['bindings'][0]['url']
        return status

    def authorize(self, req, header):
        self.require_enabled()
        if (any(req.app is item.runner.app for item in self.listeners.values()) and
                hmac.compare_digest(header, ('Bearer ' + self.token()).encode())):
            return 'client-net-' + hashlib.sha256(header).hexdigest()[:16]
        raise Rejected('unauthorized', 401)

    def configure(self, models, chat, errors, artifact):
        self.routes = [web.get('/v1/models', models), web.post('/v1/chat/completions', chat),
                       web.post('/v1/responses', chat), web.get('/v1/media/{filename}', artifact)]
        self.errors = errors

    async def _scan(self, name):
        self.require_enabled()
        # Share a probe only before it starts. In particular, never reuse a
        # pre-bind observation for the check after bind, or on a later boot.
        async def probe():
            del self._scans[name]
            try:
                return await asyncio.to_thread(discover, name)
            except Exception:
                return ()

        if name not in self._scans:
            # A cancelled waiter cannot stop a worker thread. Count those jobs
            # until completion, leaving room for fresh shutdown checks.
            if len(self._probes) >= 2 * MAX_BINDINGS:
                raise Rejected('address_unavailable', 409)
            task = self._scans[name] = asyncio.create_task(probe())
            self._probes.add(task)
            task.add_done_callback(self._probes.discard)
        async with asyncio.timeout(PROBE_TIMEOUT):
            return await asyncio.shield(self._scans[name])

    async def _resolve(self, target):
        if target.startswith('proxy:') and _proxy_url(target[6:]):
            return None
        name, ip = _vpn_pair(target)
        candidates = [t for t in await self._scan(name)
                      if (t.name, t.ip) == (name, ip)]
        if len(candidates) != 1:
            raise Rejected('address_unavailable', 409)
        return candidates[0]

    @staticmethod
    def _check_index(vpn):
        if socket.if_nametoindex(vpn.name) != vpn.index:
            raise Rejected('address_unavailable', 409)

    async def _verify(self, vpn):
        self._check_index(vpn)
        if vpn != await self._resolve(f'vpn:{vpn.name}:{vpn.ip}'):
            raise Rejected('address_unavailable', 409)
        self._check_index(vpn)

    async def _start(self, target, vpn):
        self.require_enabled()
        app = web.Application(middlewares=[self.errors], client_max_size=2**21)
        app[EXTERNAL] = True
        app.add_routes(self.routes)
        runner = web.AppRunner(app, access_log=None, handler_cancellation=True, shutdown_timeout=2)
        item = _Listener(target, vpn, runner, None)
        try:
            await runner.setup()
            if vpn is None:
                await web.TCPSite(runner, '127.0.0.1', self.port).start()
            else:
                self._check_index(vpn)
                ipv6 = ':' in vpn.ip
                sock = item.sock = socket.socket(socket.AF_INET6 if ipv6 else socket.AF_INET, socket.SOCK_STREAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, vpn.name.encode() + b'\0')
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                if ipv6:
                    sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                sock.bind((vpn.ip, self.port))
                # Check both sides of bind, before handing the socket to aiohttp.
                await self._verify(vpn)
                item.check_device()
                await web.SockSite(runner, sock).start()
        except BaseException:
            await item.close()
            raise
        return item

    def _publish_loss(self):
        if self.on_loss is not None and not self._stopping:
            try:
                self.on_loss()
            except Exception:
                log.warning('Could not publish listener removal')

    async def _watch(self, item):
        while self.listeners.get(item.target) is item:
            await asyncio.sleep(CHECK_INTERVAL)
            try:
                await self._verify(item.vpn)
                item.check_device()
            except Exception:
                # Revoke synchronously, even if another command owns the lock.
                if self.listeners.get(item.target) is not item:
                    return
                del self.listeners[item.target]
                self._publish_loss()
                self._draining[item.vpn.ip] = item.watcher
                try:
                    await item.close()
                except Exception:
                    log.warning('Could not clean up lost VPN listener')
                finally:
                    del self._draining[item.vpn.ip]
                return

    async def stop(self):
        async with self.shutdown():
            pass

    @asynccontextmanager
    async def shutdown(self):
        # Close now, grant one restart only if all remaining teardown succeeds.
        self._stopping = True
        try:
            items = []
            for item in self.listeners.values():
                try:
                    item.check_device()
                except (OSError, Rejected):
                    continue
                items.append(item)
            await self._close()
            yield
            if not items:
                return
            if items[0].vpn is None:
                self._save(items[0].target, self.salt)
                return
            checks = await asyncio.gather(*(self._verify(item.vpn) for item in items),
                                          return_exceptions=True)
            grants = [_grant(item.target, item.vpn) for item, result in zip(items, checks)
                      if result is None]
            if grants:
                self._save(grants[0]['target'], self.salt, bindings=grants)
        finally:
            self._stopping = False

    async def _close(self, target=None):
        pending, self._restores = self._restores, []
        for task in pending:
            task.cancel()
        items = [self.listeners.pop(target)] if target else list(self.listeners.values())
        if target is None:
            self.listeners.clear()
        if items:
            self._publish_loss()
        watchers = [item.watcher for item in items if item.watcher]
        for watcher in watchers:
            watcher.cancel()
        await asyncio.gather(*pending, *watchers, return_exceptions=True)
        await asyncio.gather(*(item.close() for item in items))
        if target is None and self._draining:
            await asyncio.gather(*self._draining.values())

    def _save(self, target, salt, **extra):
        try:
            atomic(self.path, json.dumps(dict(target=target, salt=salt, **extra)) + '\n')
        except OSError:
            if not target:
                raise
            log.warning('Could not save network restart state')
        self.salt = salt

    def _disarm(self, salt):
        try:
            self._save('', salt)
        except OSError:
            log.warning('Could not save disabled network state')
            raise Rejected('address_unavailable', 409) from None

    def _consume_grant(self):
        try:
            self._disarm(self.salt)
        except Rejected:
            # Even a full disk may still allow removing the stale grant.
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                log.error('Could not remove unconsumed network restart state')
            raise

    def _ip_in_use(self, ip):
        return ip in self._draining or any(item.vpn and item.vpn.ip == ip for item in self.listeners.values())

    async def _prepare(self, target, *, add=False):
        self.require_enabled()
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise Rejected('invalid_address')
        if add:
            if not target.startswith('vpn:') or (self.primary and not self.primary.vpn):
                raise Rejected('invalid_address')
            _, ip = _vpn_pair(target)
            if self._ip_in_use(ip) or len(self.listeners) >= MAX_BINDINGS:
                raise Rejected('address_unavailable', 409)
        elif len(self.listeners) == 1 and target in self.listeners:
            item = self.listeners[target]
            if item.vpn:
                try:
                    await self._verify(item.vpn)
                    item.check_device()
                except Exception:
                    if self.listeners.get(target) is item:
                        await self._close(target)
                    raise
                if self.listeners.get(target) is not item:
                    raise Rejected('address_unavailable', 409)
            return
        elif self.listeners:
            # A failed switch must not resurrect the old listener on restart.
            await self._close()
        vpn = await self._resolve(target)
        if not self.listeners:
            self._disarm(self.salt or secrets.token_hex(32))
        return await self._start(target, vpn)

    async def _activate(self, item, grants=None):
        if item.vpn and self._ip_in_use(item.vpn.ip):
            await item.close()
            raise Rejected('address_unavailable', 409)
        self.listeners[item.target] = item
        if grants:
            # Parallel restores may finish out of order. Publish in grant order.
            self.listeners = {g['target']: self.listeners[g['target']] for g in grants
                              if g['target'] in self.listeners}
        try:
            snapshot = self.on_activate() if self.on_activate else None
            if item.vpn:
                item.watcher = asyncio.create_task(self._watch(item))
            return snapshot
        except BaseException:
            # No await between admission, publication and revocation. A failed
            # write may have replaced status.json; retry only the removal.
            del self.listeners[item.target]
            self._publish_loss()
            await item.close()
            raise

    async def _restore(self, grant, grants):
        target = grant['target']
        vpn = await self._resolve(target)
        if vpn is not None and _grant(target, vpn) != grant:
            return
        item = await self._start(target, vpn)
        # Cancellation alone is not authority: a site may finish starting
        # concurrently with network-off or shutdown.
        if asyncio.current_task() not in self._restores:
            await item.close()
            return
        try:
            await self.lock.acquire()
        except BaseException:
            await item.close()
            raise
        try:
            await self._activate(item, grants)
        finally:
            self.lock.release()

    async def load(self):
        if not self._enabled:
            return
        async with self.lock:
            if self.listeners or self._restores or self._stopping:
                return
            try:
                cfg = json.loads(self.path.read_text())
                if (not isinstance(cfg, dict) or not isinstance(cfg.get('target'), str)
                        or not isinstance(cfg.get('salt'), str) or not re.fullmatch('[0-9a-f]{64}', cfg['salt'])):
                    return
                self.salt = cfg['salt']
                if not cfg['target']:
                    return
                # Consume the entire grant before discovery, bind or any other await.
                self._consume_grant()
                grants = _grants(cfg)
                if not grants or type(self.port) is not int or not 1 <= self.port <= 65535:
                    return
            except (OSError, ValueError, RecursionError, Rejected):
                return
            pending = self._restores = [asyncio.create_task(self._restore(g, grants)) for g in grants]
        # Slow or unavailable devices cannot block off, or invalidate siblings.
        try:
            await asyncio.gather(*pending, return_exceptions=True)
        finally:
            if self._restores is pending:
                self._restores = []

    async def change(self, action, value):
        self.require_enabled()
        async with self.lock:
            if self._stopping or (self._restores and action != 'network-off'):
                raise Rejected('busy', 409)
            if action == 'network-rotate':
                if not self.runner:
                    raise Rejected('network_disabled', 403)
                try:
                    self._disarm(secrets.token_hex(32))
                except Rejected:
                    await self._close()
                    raise
            elif action == 'network-off':
                if self.runner or self._restores or self._draining:
                    await self._close()
                elif self.salt:
                    self._consume_grant()
                else:
                    # A failed load may have left an unread restart grant.
                    try:
                        self.path.unlink(missing_ok=True)
                    except OSError:
                        raise Rejected('address_unavailable', 409) from None
            elif action == 'network-remove' and isinstance(value, str):
                if not value.startswith('vpn:') or value not in self.listeners:
                    raise Rejected('invalid_address')
                await self._close(value)
            elif action in ('network-on', 'network-add') and isinstance(value, str):
                try:
                    item = await self._prepare(value, add=action == 'network-add')
                except OSError:
                    raise Rejected('address_unavailable', 409) from None
                if item is None:  # Already active and revalidated, not a new grant.
                    return self.on_activate() if self.on_activate else None
                return await self._activate(item)
            else:
                raise Rejected('invalid_address')
