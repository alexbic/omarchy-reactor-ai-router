"""Reactor. Separate loopback inference and private Unix administration."""
import asyncio
from collections import defaultdict
from contextlib import AsyncExitStack, aclosing
import hmac
import json
import os
import secrets
import signal
import threading
import time
import aiohttp
from aiohttp import web

from . import claude_bridge, cloud, hardware, jev, pi_bridge, privacy, responses, media
from .sources import Sources
from .storage import Library, source_label
from .management import local_batch, parse_batch
from .weights import Downloads
from .access import Tokens, read_profile
from .network import EXTERNAL, Network
from .room import Room
from .agents import AgentLine
from .catalog import catalog, route_label
from .native import Pool, RUN, PRIVATE, atomic, gpus
from .preferences import Preferences
from .routing import Bindings, MEDIA_NOTICES, Rejected, auto_rows, cards_for, choose, features, route_auto, validate


@web.middleware
async def errors(req, handler):
    try:
        return await handler(req)
    except Rejected as e:
        code, status=e.code, e.status
    except (json.JSONDecodeError,UnicodeError,ValueError,TypeError):
        code,status='invalid_request',400
    except TimeoutError:
        code,status='timeout',504
    except (RuntimeError, OSError, aiohttp.ClientError):
        code,status='upstream_unavailable',503
    if req.path==responses.PATH and (stream:=req.get(responses.OPEN_STREAM)):
        return await stream.fail(code)
    return web.json_response({'error':{'message':code,'code':code}},status=status)


def media_notice(headers):
    return MEDIA_NOTICES.get(headers.get('X-Reactor-Intent'),'') if headers.get('X-Reactor-Task')=='chat' else ''


def mark_brief(result,notice,seen):
    """Mark text only once per completion, including role-only initial SSE chunks."""
    for choice in result.get('choices',[]):
        index=choice.get('index',0)
        chunk=choice.get('delta') or choice.get('message') or {}
        if index not in seen and isinstance(chunk.get('content'),str) and chunk['content']:
            chunk['content']=notice+chunk['content']
            seen.add(index)


_revision_lock=threading.Lock()
_last_snapshot_revision=0


def _snapshot_revision():
    # Clock ticks can repeat; keep the process-wide order exact in JavaScript.
    global _last_snapshot_revision
    with _revision_lock:
        _last_snapshot_revision=max(time.monotonic_ns(),_last_snapshot_revision+1)
        return str(_last_snapshot_revision)


class Reactor:
    def __init__(self,cfg):
        try:
            self.access_profile=read_profile(PRIVATE)
        except (OSError, ValueError):
            self.access_profile='local'
        self.agents=AgentLine()
        self.session=None
        self.pool=Pool(cfg)
        self.library=Library(PRIVATE/'library.json',cfg)
        self.downloads=Downloads(PRIVATE/'downloads.json')
        self.local_offers={}
        self.media=media.Media()
        self.reloading=False
        self.preferences=Preferences(PRIVATE/"auto.json")
        self.port=cfg.get("port",19480)
        self.jev=jev.Selector(PRIVATE/'jev.key')
        self.sources=Sources(PRIVATE/'sources.json',self.agents)
        self.tokens=Tokens(PRIVATE/'tokens.json')
        self.keys={k:(PRIVATE/(k+'.key')).read_text().strip() for k in ('api','pair')}
        if any(len(k)<32 for k in self.keys.values()) or len(set(self.keys.values()))!=2:
            raise ValueError('bad keys')
        self._removal_pending=False
        self._stopping=False
        self.network=Network(PRIVATE/'network.json',self.keys['api'],cfg.get('networkPort',19482),
                             enabled=self.access_profile=='network',on_loss=self._publish_removal,
                             on_activate=self._publish_activation)
        self.network.configure(self.models,self.chat,errors,self.artifact)
        self.cloud='off'
        self.profile=None
        self.selected='auto'
        self.last={}
        self.locks=defaultdict(asyncio.Lock)
        self.active={}
        self.jev_switch=PRIVATE/'jev-enabled'
        self.jev_enabled=self.jev_switch.is_file() and self.jev_switch.read_bytes()==b'on\n'
        self.cloud_epoch=0
        self.bindings=Bindings()
        self.warm={}
        self.cooldown={}
        self.generation=secrets.token_hex(8)
        self.started=time.time()
        self.count=0
        self.devices=[]
        self.device_scan=asyncio.Lock()
        self.scanned_at=0

    def set_jev(self,enabled):
        if enabled and not self.jev.key():
            raise Rejected('missing_key')
        atomic(self.jev_switch,'on\n' if enabled else 'off\n')
        self.jev_enabled=enabled

    def authorize(self,req):
        if isinstance(req,web.Request) and req.app.get(EXTERNAL):
            values=req.headers.getall('Authorization',())
            if len(values)!=1:
                raise Rejected('unauthorized',401)
            return self.network.authorize(req,values[0].encode())
        header=req.headers.get('Authorization','').encode()
        # Only the loopback inference listener accepts requests without a key.
        # Never infer local access from a forwarded address or a Host header alone.
        if ('Authorization' not in req.headers and req.path.startswith('/v1/')
                and req.remote=='127.0.0.1'
                and req.host.lower() in ('127.0.0.1','localhost',f'127.0.0.1:{self.port}',f'localhost:{self.port}')
                and 'Origin' not in req.headers and 'Forwarded' not in req.headers
                and 'X-Forwarded-For' not in req.headers):
            return 'local'
        for kind,key in self.keys.items():
            if hmac.compare_digest(header,('Bearer '+key).encode()):
                if kind=='pair' and not req.path.startswith('/local-ai/'):
                    break
                return kind
        if req.path.startswith('/v1/'):
            return self.tokens.authorize(header)
        raise Rejected('unauthorized',401)

    def managed_rows(self,owner=False):
        # Disabled profiles can still be resident until the worker idles out.
        base=self.previous_rows if self.reloading else self.pool.available()
        rows=self.sources.rows(base,owner)
        for name,row in self.media.rows.items():
            if len(rows)<64:
                rows.setdefault(name,row)
        return rows

    def rows(self,scope='api'):
        rows=self.managed_rows(scope=='api')
        for name in self.library.disabled:
            rows.pop(name,None)
        return rows

    def auto_route(self,body,rows,room,decision=None,*,local_only=False):
        # Preview and dispatch must agree on memory reclaimable from idle workers.
        def available(k,r):
            if r.get('media'):
                return self.cooldown.get(k,0)<=time.monotonic()
            if self.cooldown.get(k,0)>time.monotonic() or not room.possible(r,self.warm):
                return False
            return (r.get('fits') is not False or r.get('active') or
                    k in room.needed and room.options(r) and not room.fits(r,self.warm))
        return route_auto(body,rows,self.warm,decision,available,local_only=local_only)

    def profiles(self,rows):
        return [dict(id=k,capabilities=[r['media']] if r.get('media') else ['text']+(['tools'] if r.get('tools') else []),
                     fileBytes=r.get('fileBytes'),displayName=(r.get('link') or {}).get('label') or k,
                     source=source_label(r.get('file') or (r.get('link') or {}).get('file')),
                     projector=bool(r.get('projector')),policy=self.preferences.get(r),
                     role=r['role'],ctx=r['ctx'],tools=r.get('tools',False),
                     provider=r.get('provider') if r['role']=='cloud' else 'local',
                     warm=k in self.warm or bool(r.get('active'))) for k,r in rows.items()]

    def catalog(self,scope):
        profiles=self.profiles(self.rows(scope))
        return [dict(recipe=m['id'],name=f"{m['id']} ({route_label(m)})",
                     ctx=m['ctx'],kind=m['capabilities'][0] if m.get('role')=='media' else 'text',input=['text'],unit='active',max_tokens=min(4096,m['ctx']//2))
                for m in catalog(profiles,scope=='api' and self.cloud=='connected')]

    async def artifact(self,req):
        path=self.media.lookup(req.match_info['filename'],self.authorize(req))
        return web.FileResponse(path,headers={'Cache-Control':'private, no-store',
            'X-Content-Type-Options':'nosniff','Content-Disposition':'attachment'})

    async def models(self,req):
        data=self.catalog(self.authorize(req))
        if req.path=='/local-ai/models.json':
            return web.json_response(dict(schema=1,models=data))
        return web.json_response(dict(object='list',data=[
            dict(id=r['recipe'],name=r['name'],object='model',owned_by='reactor',context_length=r['ctx'],output=[r['kind']]) for r in data]))

    def snapshot(self):
        rows=self.rows()
        return dict(schema=1,accessProfile=self.access_profile,port=self.port,started=self.started,
                    version='0.10.0',agentsPublished=not self.agents.failed,tokens=list(self.tokens.items),
                    jev=self.jev.status(),jevEnabled=self.jev_enabled,generation=self.generation,mode=self.selected,
                    download=self.downloads.status,cloud=self.cloud,loader='omarchy' if self.pool.omarchy else 'native',
                    models=self.profiles(rows),
                    skipped=list(self.pool.skipped),gpus=gpus(),devices=self.devices,network=self.network.status(),last=self.last,
                    active=[dict(id=k,model=v[0]) for k,v in self.active.items()],
                    total=self.count,snapshotRevision=_snapshot_revision())

    def _publish_activation(self):
        if self._stopping:
            raise Rejected('busy',409)
        return self.publish()

    def _publish_removal(self):
        # Revocation is final. Retry only the status write, never the change.
        self._removal_pending=True
        self.publish()

    def publish(self,*,retry_removal=False):
        if self._stopping:
            return
        snapshot=self.snapshot()
        snapshot['agentsPublished']=self.agents.publish(snapshot)
        data=json.dumps(snapshot)
        try:
            atomic(RUN/'status.json',data)
        except OSError:
            if retry_removal and self._removal_pending:
                return  # Keep the removal pending for the next idle tick.
            raise
        self._removal_pending=False
        return snapshot

    async def relink(self,op,name):
        try:
            models=await asyncio.to_thread(self.library.changed,op,name)
            if op=='source-link' and (name in self.rows() or
                    len(self.pool.config['models'])+len(models)+len(self.sources.local)+len(self.sources.cloud)>64):
                raise Rejected('catalog_full')
            if self.active:
                raise Rejected('busy',409)
            previous=self.library.saved.get(name)
            if op=='source-link':
                self.library.stage(models[name])
            self.warm.clear()
            try:
                await self.pool.stop()
                await self.pool.start(self.session,models)
                if op=='source-link' and name not in self.pool.available():
                    raise Rejected('model_unavailable')
                self.library.save(self.library.workdir,models)
            except BaseException:
                if op=='source-link':
                    self.library.release(models[name])
                await self.pool.stop()
                await self.pool.start(self.session,self.library.saved)
                raise
            if op=='source-unlink':
                self.library.release(previous)
            if op=='source-unlink' and name==self.selected:
                self.selected='auto'
                atomic(PRIVATE/'selection','auto\n')
        finally:
            self.reloading=False
            self.previous_rows=None
            self.publish()

    async def refresh_devices(self):
        # Process inspection is only needed for local status, never for inference.
        async with self.device_scan:
            if time.monotonic()-self.scanned_at < 1 and self.devices:
                return
            try:
                self.devices=await asyncio.to_thread(hardware.devices,
                    self.pool.config.get('devices',{}),self.managed_rows())
                self.scanned_at=time.monotonic()
            except (OSError,ValueError,RuntimeError):
                self.devices=[]

    async def control(self,req):
        if req.method=='GET':
            await self.refresh_devices()
            return web.json_response(self.snapshot())
        data=await req.json()
        op=data.get('action') if isinstance(data,dict) else None
        if isinstance(op,str) and op.startswith('network-'):
            self.network.require_enabled()
        if not isinstance(data,dict) or data.get('generation')!=self.generation:
            raise Rejected('refresh',409)
        name=data.get('value','')
        if self.reloading:
            raise Rejected('busy',409)
        if op=='policy':
            self.preferences.save(self.rows(),name)
            self.publish()
            return web.json_response(self.snapshot())
        if not isinstance(name,str):
            raise Rejected('bad_value')
        if op=='network-info':
            from .tunnels import inventory
            return web.json_response(await asyncio.to_thread(inventory))
        if op=='network-read':
            if not self.network.runner:
                raise Rejected('network_disabled',403)
            return web.json_response(dict(token=self.network.token()))
        if op in ('network-on','network-add','network-remove','network-off','network-rotate'):
            async def change_network():
                snapshot=await self.network.change(op,name)
                # Activations publish under the lock; removals publish before drain.
                if op=='network-rotate':
                    snapshot=self.publish()
                return snapshot
            snapshot=await asyncio.shield(change_network())
            return web.json_response(snapshot if snapshot is not None else self.snapshot())
        if op=='source-hub':
            if self.pool.omarchy or 'weights' not in self.pool.config:
                raise Rejected('invalid_directory')
            return web.json_response(await self.downloads.search(
                name,self.session,self.library.workdir,self.local_offers.values()))
        if op=='source-list':
            base=self.pool.available()
            offers=await self.sources.listing(base)
            if self.pool.omarchy:
                offers.extend(dict(id=k,model=k,provider='Omarchy',ctx=r['ctx'],fixed=True,
                    added=k not in self.library.disabled,external=False,install=False)
                    for k,r in base.items())
            inventory={}
            if not self.pool.omarchy and 'weights' in self.pool.config:
                inventory,self.library.candidates=await asyncio.to_thread(self.library.scan)
                offers.extend(inventory.pop('offers'))
                await asyncio.to_thread(self.media.scan,self.library.workdir,self.pool.config['weights'])
            for key,row in self.media.rows.items():
                if key not in base:
                    offers.append(dict(id=key,model=key,provider='Reactor',fixed=True,external=False,
                        path=str(next(p for p in row['parts'] if p.suffix!='.json')),size=row['fileBytes'],
                        ctx=row['ctx'],install=False,added=True))
            for offer in offers:
                if not offer['external'] and not offer['install']:
                    key=offer['id']
                    attached=offer.get('attached',offer['added'])
                    offer['attached']=attached and key not in self.library.detached
                    offer['added']=offer['added'] and key not in self.library.disabled
                    offer['downloaded']=bool(offer.get('path') and not offer.get('fixed')
                                             and not offer.get('missing') and self.downloads.owns(offer['path']))
                profile=self.media.rows.get(offer['id'])
                offer['auto']=(self.preferences.get(profile)['enabled'] if profile else
                               self.preferences.saved.get(offer['id'],{}).get('enabled',False))
            self.local_offers={r['id']:r for r in offers if not r['external'] and not r['install']}
            if inventory:
                offers.extend(list(self.downloads.offers(self.library.workdir,offers)))
            return web.json_response(dict(offers=offers,**inventory))
        if op=='explain':
            # Preview the owner's rules. Never call JEV or a model.
            sample=validate(dict(model='auto',messages=[dict(role='user',content=name)]))
            room=Room(self.pool,self.managed_rows(),self.active)
            if room.needed:
                await asyncio.to_thread(room.measure)
            rows=self.preferences.apply(self.rows())
            model,reason,intent,task=self.auto_route(sample,rows,room)
            return web.json_response(dict(model=model,reason=reason,intent=intent,task=task))
        if op=='source-cancel':
            await self.downloads.stop()
        elif op=='source-batch':
            action,ids,erase=parse_batch(name)
            if action=='download':
                if self.pool.omarchy or 'weights' not in self.pool.config:
                    raise Rejected('invalid_directory')
                seen={r['id'] for r in self.downloads.offers(self.library.workdir,self.local_offers.values(),
                    self.downloads.selected(ids)) if r['added']}
                if seen.intersection(ids):
                    raise Rejected('already_present',409)
                self.downloads.start(ids,self.library.workdir,self.session,self.publish)
            elif action in ('cloud-on','cloud-off'):
                await self.sources.toggle_cloud(set(ids),action=='cloud-on',self.pool.available())
                if action=='cloud-off' and self.selected in ids:
                    self.selected='auto'
                elif action=='cloud-on' and self.sources.preferred in ids:
                    self.selected=self.sources.preferred
            else:
                if self.active:
                    raise Rejected('busy',409)
                self.previous_rows={**self.media.rows,**self.pool.available()}
                self.reloading=True
                async def apply_local():
                    try:
                        await local_batch(self,action,ids,erase)
                    finally:
                        self.reloading=False
                        self.previous_rows=None
                        self.publish()
                self.reload_task=asyncio.create_task(apply_local())
                await asyncio.shield(self.reload_task)
                return web.json_response(self.snapshot())
        elif op=='source-folder' and not self.pool.omarchy:
            if self.downloads.status.get('state')=='running':
                raise Rejected('busy',409)
            self.library.folder(name)
        elif op in ('source-link','source-unlink') and not self.pool.omarchy:
            if self.active:
                raise Rejected('busy',409)
            self.previous_rows={**self.media.rows,**self.pool.available()}
            self.reloading=True
            # The owner closing the widget must not abort a pool restart.
            self.reload_task=asyncio.create_task(self.relink(op,name))
            await asyncio.shield(self.reload_task)
            return web.json_response(self.snapshot())
        elif op in ('source-enable','source-disable'):
            enabled=op=='source-enable'
            base=self.pool.available()
            base={**self.media.rows,**base}
            configured=self.pool.omarchy or name in self.media.rows or any(row['id']==name for row in self.pool.config.get('models',[]))
            if not configured or (name not in base and (enabled or self.pool.omarchy)):
                raise Rejected('model_unavailable',409)
            if any(v[0]==name for v in self.active.values()):
                raise Rejected('busy',409)
            self.library.set_enabled(name,enabled)
            if not enabled and self.selected==name:
                self.selected='auto'
                atomic(PRIVATE/'selection','auto\n')
        elif op=='source-pause':
            if not name:
                raise Rejected('invalid_source')
            self.sources.pause(name)
            if self.selected==name:
                self.selected='auto'
        elif op=='source-resume':
            await self.sources.resume(name,self.pool.available())
            if self.sources.preferred in self.sources.cloud:
                self.selected=self.sources.preferred
        elif op in ('source-add','source-remove','source-allow'):
            if op=='source-remove' and any(v[0]==name for v in self.active.values()):
                raise Rejected('busy',409)
            await self.sources.change(op,name,self.pool.available())
            if op=='source-remove' and self.selected==name:
                self.selected='auto'
                atomic(PRIVATE/'selection','auto\n')
        elif op in ('token-add','token-revoke'):
            self.tokens.update(op,name)
        elif op=='jev-retry':
            self.jev.retry()
        elif op=='jev-enabled':
            if name not in ('on','off'):
                raise Rejected('bad_value')
            self.set_jev(name=='on')
        elif op=='select':
            if name in ('auto-local','auto-jev'):
                self.set_jev(name=='auto-jev')
                name='auto'
            if name not in [m['recipe'] for m in self.catalog('api')]:
                raise Rejected('unknown_model')
            self.sources.select(name)
            atomic(PRIVATE/'selection', ('auto' if name=='codex' or name in self.sources.cloud else name)+'\n')
            self.selected=name
        elif op=='connect':
            if self.cloud in ('connected','checking'):
                raise Rejected('already_connected',409)
            self.cloud='checking'
            self.publish()
            try:
                self.profile=await cloud.account_home()
                async with asyncio.timeout(20):
                    async for _ in cloud.answer([],check_only=True):
                        pass
                if self.cloud=='checking':
                    self.cloud='connected'
            except asyncio.CancelledError:
                self.cloud='off'
                self.publish()
                raise
            except (OSError,RuntimeError,TimeoutError,ValueError) as e:
                self.cloud='login' if str(e)=='login' else 'offline'
        elif op=='disconnect':
            if self.selected=='codex' or self.selected in self.sources.cloud:
                self.selected='auto'
            self.sources.pause()
            self.cloud_epoch+=1
            self.cloud='off'
            self.profile=None
        elif op=='cancel':
            if name not in self.active:
                raise Rejected('already_finished',409)
            self.active[name][1].cancel()
        else:
            raise Rejected('invalid_action')
        self.publish()
        return web.json_response(self.snapshot())

    def remember(self,response,scope,name,headers):
        origin=('private' if 'X-Reactor-Local-Only' in headers else
                headers.get('X-Reactor-Origin') or headers.get('X-Reactor-Selector') or headers.get('X-Reactor-Reason'))
        for choice in response.get('choices',[]):
            sample=choice.get('delta') or choice.get('message') or {}
            for call in sample.get('tool_calls') or []:
                self.bindings.add(scope,call.get('id'),name,origin)

    async def forward(self,req,body,row,scope,headers):
        url,auth,hold=await self.pool.target(row)
        if hold:
            # The idle check must not mistake our own pooled HTTP connection
            # for an application still consuming a model.
            auth={**auth,'Connection':'close'}
        try:
            async with self.session.post(url,json=body,headers=auth,allow_redirects=False) as remote:
                if remote.status!=200:
                    raise Rejected('model_refused',remote.status if remote.status>=400 else 502)
                name=row['id']
                notice=media_notice(headers)
                seen=set()
                if not body.get('stream'):
                    result=await remote.json(content_type=None)
                    if notice:
                        mark_brief(result,notice,seen)
                    self.remember(result,scope,name,headers)
                    return responses.reply(req,result,headers)
                stream=responses.Stream(req,headers)
                done=False
                async for line in remote.content:
                    if not line.startswith(b'data:'):
                        continue
                    payload=line[5:].strip()
                    if payload==b'[DONE]':
                        # A client can disconnect immediately after [DONE].
                        # Release Omarchy's shared lock before reporting success.
                        if hold:
                            hold.stdin.close()
                            await hold.wait()
                            hold=None
                        done=True
                    else:
                        event=json.loads(payload)
                        self.remember(event,scope,name,headers)
                        if notice:
                            mark_brief(event,notice,seen)
                        await stream.write(event)
                    if done:
                        break
                if not done:
                    raise Rejected('stream_incomplete',502)
                return await stream.close()
        finally:
            if hold:
                hold.stdin.close()
                await hold.wait()

    async def codex(self,req,body,headers,rid,row=None):
        # Last check at the common boundary of all cloud adapters.
        if 'X-Reactor-Local-Only' in headers or privacy.local_only(body):
            raise Rejected('local_only_required',403)
        if body.get('response_format') or body.get('tools'):
            raise Rejected('codex_text_only',422)
        base=dict(id='chatcmpl-'+rid,model=row['id'] if row else 'codex',created=int(time.time()))
        result=[]
        notice=media_notice(headers)
        stream=None
        def chunk(delta,finish=None):
            return dict(base,object='chat.completion.chunk',choices=[
                dict(index=0,delta=delta,finish_reason=finish)])
        try:
            if row and row['adapter']=='claude':
                response=claude_bridge.answer(row,body['messages'])
            elif row and row['adapter']=='pi':
                response=pi_bridge.answer(row,body['messages'])
            else:
                response=cloud.answer(body['messages'],expected_home=row['home'] if row else self.profile,
                                      model=row['upstream'] if row else None)
            async with aclosing(response) as source:
                async for text in source:
                    if notice and text:
                        text=notice+text
                        notice=''
                    if body.get('stream'):
                        if stream is None:
                            stream=responses.Stream(req,headers)
                            await stream.write(chunk({'role':'assistant'}))
                        await stream.write(chunk({'content':text}))
                    else:
                        result.append(text)
        except cloud.CloudError as exc:
            if not row:
                self.cloud=str(exc)
                if self.selected=='codex':
                    self.selected='auto'
            raise Rejected('cloud_'+str(exc),503)
        if stream is not None:
            await stream.write(chunk({},'stop'))
            return await stream.close()
        return responses.reply(req,dict(base,object='chat.completion',choices=[dict(index=0,
            message=dict(role='assistant',content=''.join(result)),finish_reason='stop')]),headers)

    async def chat(self,req):
        scope=self.authorize(req)
        if not req.content_type=='application/json':
            raise Rejected('json_required',415)
        raw=await req.json()
        body=validate(responses.to_chat(raw) if req.path==responses.PATH else raw)
        if req.path==responses.PATH and isinstance(req,web.Request):
            req[responses.OPTIONS]=raw
        if self.reloading:
            raise Rejected('busy',503)
        recipe=req.match_info.get('recipe')
        if recipe and (recipe!=body['model'] or (recipe!='auto-local' and recipe not in [x['recipe'] for x in self.catalog(scope)])):
            raise Rejected('recipe_mismatch',409)
        if len(self.active)>=16:
            raise Rejected('busy',429)
        pin=self.bindings.lookup(scope,body['messages'])
        origin=self.bindings.origin(scope,body['messages']) if pin else None
        selected=self.selected
        if scope!='api' and (selected=='codex' or selected in self.sources.cloud):
            selected='auto'
        effective=selected if body['model']=='default' else body['model']
        # This boundary precedes *both* external hops, including explicit
        # providers. A prior private turn or tool result protects the full chat.
        local_only=(origin=='private' or 'X-Reactor-Local-Only' in req.headers or privacy.local_only(body))
        if local_only and (effective=='codex' or effective in self.sources.cloud):
            raise Rejected('local_only_required',403)
        use_jev=not local_only and self.jev_enabled and effective in ('auto','auto-jev')
        if effective=='auto-jev' and not local_only and not use_jev:
            raise Rejected('jev_disabled',403)

        automatic=not pin and effective in ('auto','auto-local','auto-jev')
        decision=selector=intent=task=None
        text_fallback=False
        def profiles():
            return self.preferences.apply(self.rows('local' if local_only or effective=='auto-local' else scope))
        if automatic and local_only:
            selector='private'
        if automatic and use_jev:
            cards=cards_for(auto_rows(body,profiles()))
            if not cards:
                raise Rejected('no_compatible_local_model',503)
            decision,selector=await self.jev.pick(self.session,features(body)[1],cards)
            if selector=='private':
                local_only=True
        room=Room(self.pool,self.managed_rows(),self.active)
        if automatic and room.needed:
            await asyncio.to_thread(room.measure)
        if self.reloading or len(self.active)>=16:
            raise Rejected('busy',503)
        rows=profiles()
        if automatic:
            if decision and (not self.jev_enabled or cards!=cards_for(auto_rows(body,rows))):
                decision,selector=None,'rules'
            name,reason,intent,task=self.auto_route(body,rows,room,decision,local_only=local_only)
            text_fallback=(intent=='tools' and not body.get('tools')) or (intent in MEDIA_NOTICES and task=='chat')
        else:
            name,reason=choose(body,rows,selected,scope=='api' and self.cloud=='connected',pin,self.warm)
        role='cloud' if name=='codex' else rows[name]['role']
        if role=='media':
            intent=task=rows[name]['media']
        if local_only and role=='cloud':
            raise Rejected('local_only_required',403)
        body['model']=name
        rid=secrets.token_hex(8)
        headers={'X-Reactor-Model':name,'X-Reactor-Reason':reason,'X-Reactor-Request':rid}
        if local_only:
            headers['X-Reactor-Local-Only']='1'
        if origin:
            headers['X-Reactor-Origin']=origin
        if intent:
            headers['X-Reactor-Intent']=intent
            headers['X-Reactor-Task']=task
        if text_fallback:
            headers['X-Reactor-Tools']='unavailable'
        if media_notice(headers):
            headers['X-Reactor-Media']='storyboard' if intent=='video' else 'prompt'
        if selector:
            headers['X-Reactor-Selector']=selector
        epoch=self.cloud_epoch
        self.active[rid]=(name,asyncio.current_task())
        self.publish()
        started=time.monotonic()
        state='failed'
        try:
            lock=role if role=='cloud' else room.slot(rows[name]) or role
            if role=='media':
                lock=room.slots.get('gpu','gpu')
            async with asyncio.timeout(1800 if role=='media' else 600),self.locks[lock]:
                if role=='media':
                    row=self.rows(scope).get(name)
                    if not row or not row.get('media'):
                        raise Rejected('model_unavailable',503)
                    room=Room(self.pool,self.managed_rows(),self.active)
                    await room.ensure(row,self.warm,self.session)
                    result=await self.media.render(req,body,row,scope,headers)
                elif role=='cloud':
                    if scope!='api' or epoch!=self.cloud_epoch:
                        raise Rejected('cloud_disabled',403)
                    if name=='codex':
                        if self.cloud!='connected':
                            raise Rejected('cloud_disabled',403)
                        result=await self.codex(req,body,headers,rid)
                    else:
                        row=self.sources.cloud.get(name)
                        if (not row or row['upstream']!=rows[name]['upstream'] or
                                not self.agents.connected(row['provider'])):
                            raise Rejected('cloud_disabled',403)
                        result=await self.codex(req,body,headers,rid,row)
                else:
                    row=self.rows(scope).get(name)
                    if not row:
                        raise Rejected('hardware_changed',503)
                    room=Room(self.pool,self.managed_rows(),self.active)
                    await room.ensure(row,self.warm,self.session)
                    try:
                        result=await self.forward(req,body,row,scope,headers)
                    except Rejected as error:
                        if error.status >= 500:
                            self.cooldown[name]=time.monotonic()+60
                        raise
                    self.cooldown.pop(name,None)
                    self.warm={k:v for k,v in self.warm.items() if v[0]!=role}
                    if role!='omarchy':
                        self.warm[name]=(role,time.monotonic()+self.pool.config.get('ttl',180))
                self.count+=1
                state='done'
                return result
        except asyncio.CancelledError:
            state='cancelled'
            raise
        finally:
            self.active.pop(rid,None)
            self.last=dict(model=name,reason=reason,selector=selector,origin=origin,intent=intent,
                           task=task,textFallback=text_fallback,state=state,ms=int(1000*(time.monotonic()-started)))
            self.publish()

    async def serve(self):
        self._stopping=False
        stop=asyncio.Event()
        for sig in (signal.SIGTERM,signal.SIGINT):
            asyncio.get_running_loop().add_signal_handler(sig,stop.set)
        timeout=aiohttp.ClientTimeout(total=550,sock_connect=6)
        async with AsyncExitStack() as shutdown, aiohttp.ClientSession(timeout=timeout,trust_env=False,
                    cookie_jar=aiohttp.DummyCookieJar(),read_bufsize=2**20) as self.session:
            runners=[]
            try:
                self.preferences.load()
                self.tokens.load()
                self.sources.load()
                self.library.load()
                if not self.pool.omarchy and 'weights' in self.pool.config:
                    await asyncio.to_thread(self.media.scan,self.library.workdir,self.pool.config['weights'])
                await self.pool.start(self.session,self.library.saved)
                selected=PRIVATE/'selection'
                if selected.exists():
                    choice=selected.read_text().strip()
                    if choice in self.rows('local'):
                        self.selected=choice
                api=web.Application(middlewares=[errors],client_max_size=2**21)
                ctl=web.Application(middlewares=[errors],client_max_size=16384)
                api.add_routes([web.get('/v1/models',self.models),web.get('/local-ai/models.json',self.models),
                    web.post('/v1/chat/completions',self.chat),web.post(responses.PATH,self.chat),
                    web.get('/v1/media/{filename}',self.artifact),
                    web.post('/local-ai/{recipe}/v1/chat/completions',self.chat)])
                ctl.add_routes([web.get('/status',self.control),web.post('/action',self.control)])
                for app in (api,ctl):
                    runner=web.AppRunner(app,access_log=None,handler_cancellation=True,shutdown_timeout=5)
                    runners.append(runner)
                    await runner.setup()
                    if app is api:
                        await web.TCPSite(runner,'127.0.0.1',self.port).start()
                    else:
                        await web.UnixSite(runner,str(RUN/'control.sock')).start()
                await self.network.load()
                await self.refresh_devices()
                # A surviving listener already published during activation.
                # Without one, the initial status write must succeed.
                self.publish(retry_removal=self.network.runner is not None)
                print('Reactor ready',len(self.pool.rows),'profiles',flush=True)
                while not stop.is_set():
                    try:
                        await asyncio.wait_for(stop.wait(),5)
                    except TimeoutError:
                        if not self.reloading and self.pool.process and self.pool.process.returncode is not None:
                            raise RuntimeError('local manager stopped')
                        stale=[k for k,v in self.warm.items() if v[1]<time.monotonic()]
                        for k in stale:
                            self.warm.pop(k,None)
                        if self._removal_pending or stale or self.active or self.agents.failed:
                            self.publish(retry_removal=True)
            finally:
                self._stopping=True
                await self.downloads.stop()
                for runner in reversed(runners):
                    await runner.cleanup()
                if self.reloading:
                    await asyncio.gather(self.reload_task,return_exceptions=True)
                # Defer restart permission until even the client session closed cleanly.
                async with self.network.lock:
                    await shutdown.enter_async_context(self.network.shutdown())
                self.agents.publish(None)
                await self.pool.stop()
                for filename in ['status.json','control.sock','worker.key']:
                    (RUN/filename).unlink(missing_ok=True)


def main():
    os.umask(0o077)
    RUN.mkdir(parents=True,exist_ok=True,mode=0o700)
    import fcntl
    lock=(RUN/'lock').open('a')
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    asyncio.run(Reactor(json.loads((PRIVATE/'config.json').read_text())).serve())


if __name__=='__main__':
    main()
