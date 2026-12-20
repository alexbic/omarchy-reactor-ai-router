"""Optional IPv4 listener. Never reuse the owner, pairing or local app credentials."""
import asyncio
import hashlib
import hmac
from ipaddress import IPv4Address
import json
import re
import secrets
import subprocess

from aiohttp import web

from .native import atomic
from .routing import Rejected

EXTERNAL = web.AppKey('external',bool)


def address(value):
    try:
        ip = IPv4Address(value)
    except ValueError:
        raise Rejected('invalid_address')
    if ip.is_loopback or ip.is_multicast or ip.is_reserved or (ip.is_unspecified and value!='0.0.0.0'):
        raise Rejected('invalid_address')
    return str(ip)


def interfaces():
    rows = []
    try:
        raw = subprocess.check_output(['/usr/bin/ip','-j','-4','addr','show','up'],timeout=2,
                                      stderr=subprocess.DEVNULL)
        for dev in json.loads(raw):
            for entry in dev.get('addr_info',[]):
                if entry.get('family')!='inet' or entry.get('scope')=='host':
                    continue
                try:
                    ip=address(entry['local'])
                except Rejected:
                    continue
                name=re.sub(r'[^a-zA-Z0-9._:-]','',dev['ifname'])[:32]
                if name and ip!='0.0.0.0':
                    rows.append(dict(ip=ip,name=name))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        pass
    return sorted(rows,key=lambda row: row['name'].startswith(('docker','br-','veth')))[:64]


class Network:
    def __init__(self,path,key,port):
        self.path,self.key,self.port=path,key.encode(),port
        self.bind=''
        self.last_bind=''
        self.salt=''
        self.runner=None
        self.lock=asyncio.Lock()

    def token(self):
        if not self.salt:
            raise Rejected('network_disabled',403)
        return 'rnet_'+hmac.digest(self.key,b'reactor/network/v1/'+self.salt.encode(),'sha256').hex()

    def status(self):
        return dict(bind=self.bind,lastBind=self.last_bind,port=self.port,active=self.runner is not None,
                    suffix=self.token()[-6:] if self.runner else '')

    def authorize(self,req,header):
        if (self.runner and req.app is self.runner.app and
                hmac.compare_digest(header,('Bearer '+self.token()).encode())):
            return 'client-net-'+hashlib.sha256(header).hexdigest()[:16]
        raise Rejected('unauthorized',401)

    def configure(self,models,chat,errors,artifact):
        self.routes=[web.get('/v1/models',models),web.post('/v1/chat/completions',chat),
                     web.post('/v1/responses',chat),web.get('/v1/media/{filename}',artifact)]
        self.errors=errors

    async def start(self,bind):
        app=web.Application(middlewares=[self.errors],client_max_size=2**21)
        app[EXTERNAL]=True
        app.add_routes(self.routes)
        runner=web.AppRunner(app,access_log=None,handler_cancellation=True,shutdown_timeout=2)
        await runner.setup()
        try:
            await web.TCPSite(runner,bind,self.port).start()
        except BaseException:
            await runner.cleanup()
            raise
        self.runner=runner

    async def stop(self):
        runner,self.runner=self.runner,None
        if runner:
            await runner.cleanup()

    async def load(self):
        if not self.path.exists():
            return
        try:
            cfg=json.loads(self.path.read_text())
            if not isinstance(cfg,dict) or not re.fullmatch('[0-9a-f]{64}',cfg.get('salt','')):
                return
            self.salt=cfg['salt']
            saved=cfg['bind'] or cfg.get('lastBind','')
            self.last_bind=address(saved) if saved else ''
            if cfg['bind']:
                self.bind=self.last_bind
                await self.start(self.bind)
        except (OSError,KeyError,TypeError,ValueError,Rejected):
            # A missing address on boot must never widen the bind or break loopback.
            return

    def save(self,bind,salt):
        last=bind or self.last_bind
        atomic(self.path,json.dumps(dict(bind=bind,lastBind=last,salt=salt))+'\n')
        self.bind,self.last_bind,self.salt=bind,last,salt

    async def change(self,action,value):
        async with self.lock:
            if action=='network-rotate':
                if not self.runner:
                    raise Rejected('network_disabled',403)
                self.save(self.bind,secrets.token_hex(32))
                return
            if action=='network-off':
                if self.salt:
                    self.save('',self.salt)
                await self.stop()
                return
            bind=address(value)
            if bind!='0.0.0.0' and bind not in {row['ip'] for row in await asyncio.to_thread(interfaces)}:
                raise Rejected('address_unavailable')
            if self.runner and bind==self.bind:
                return
            previous=self.bind if self.runner else ''
            await self.stop()
            try:
                await self.start(bind)
                self.save(bind,self.salt or secrets.token_hex(32))
            except OSError:
                await self.stop()
                if previous:
                    await self.start(previous)
                raise Rejected('address_unavailable',409)
