"""Only in a fresh network namespace with lo up and 192.0.2.1/32 on lo.

Tests the authenticated reverse-proxy backend, not a TLS terminator or VPN peer.
"""
import subprocess
import asyncio
import json
import tempfile
from pathlib import Path
from unittest.mock import patch, AsyncMock

from aiohttp import web, ClientSession
from reactor import access, app, native, network
from reactor.routing import Rejected


async def closed(ip):
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(ip, 19482), 2)
    except ConnectionRefusedError:
        return
    writer.close()
    await writer.wait_closed()
    raise AssertionError('unexpected network listener')


async def main():
    links = json.loads(subprocess.check_output(['ip', '-j', 'addr']))
    if (not __debug__ or len(links) != 1 or links[0]['ifname'] != 'lo'
            or 'LOOPBACK' not in links[0]['flags'] or 'UP' not in links[0]['flags']
            or ('192.0.2.1', 32) not in {(a['local'], a['prefixlen']) for a in links[0]['addr_info']}):
        raise SystemExit('Requires a fresh loopback-only test network namespace')
    assert network.interfaces() == []
    with tempfile.TemporaryDirectory() as tmp, patch.object(app, 'gpus', return_value=[]):
        private=Path(tmp)
        access.write_profile(private, 'network')
        for name,char in [('api','a'),('pair','b')]:
            native.atomic(private/(name+'.key'),char*40)
        with patch.object(app,'PRIVATE',private), patch.object(native, 'topology', return_value=[]):
            r=app.Reactor({})
        r.pool.available=lambda:{'example':dict(id='example',role='cpu',ctx=8192,description='local',rank=1)}
        r.pool.can_load=lambda *a:True
        r.publish=lambda:None
        r.cloud='connected'
        r.jev_enabled=True
        r.forward=AsyncMock(side_effect=lambda *args:web.json_response(dict(model=args[1]['model']),headers=args[-1]))
        r.jev.pick=AsyncMock(return_value=(('short','example'),'jev'))
        local=web.Application(middlewares=[app.errors])
        local.add_routes([web.get('/v1/models',r.models),web.get('/local-ai/models.json',r.models),
                          web.post('/v1/chat/completions',r.chat)])
        runner=web.AppRunner(local)
        await runner.setup()
        await web.TCPSite(runner,'127.0.0.1',19480).start()
        try:
            async with ClientSession(trust_env=False) as session:
                def headers(token):
                    return {'Authorization':'Bearer '+token}
                net=r.network
                base='http://127.0.0.1:19482'
                url=base+'/v1/models'
                home='http://127.0.0.1:19480'
                body=dict(model='auto',messages=[dict(role='user',content='test')])
                async def check_local():
                    async with session.get(home+'/v1/models') as res:
                        assert res.status==200,res.status
                        assert [m['id'] for m in (await res.json())['data']]==['auto','example']
                    async with session.post(home+'/v1/chat/completions',json=body) as res:
                        assert res.status==200,res.status
                        assert (await res.json())['model']=='example'
                        assert res.headers['X-Reactor-Selector']=='jev'
                        assert res.headers['X-Reactor-Task']=='short'
                        assert r.jev.pick.await_args.args[-1]=={'example':'local'}
                    async with session.get(home+'/local-ai/models.json') as res:
                        assert res.status==401
                    for blocked in [headers('wrong'),{'Host':'example.org'},{'Origin':'https://example.org'},
                                    {'X-Forwarded-For':'192.0.2.1'}]:
                        async with session.get(home+'/v1/models',headers=blocked) as res:
                            assert res.status==401,res.status
                await check_local()
                for value in ('0.0.0.0', '192.0.2.1', 'vpn:lo:192.0.2.1', 'proxy:http://api.example/v1'):
                    try:
                        await net.change('network-on', value)
                    except Rejected:
                        assert not net.status()['active']
                    else:
                        raise AssertionError('unsafe target accepted')
                await closed('192.0.2.1')
                await closed('127.0.0.1')
                for endpoint in ('https://api.example/v1', 'https://[2001:db8::1]:9443/v1'):
                    await net.change('network-on', 'proxy:' + endpoint)
                    assert net.status()['active'] and net.status()['bind'] == '127.0.0.1'
                    assert net.status()['mode'] == 'proxy' and net.status()['url'] == endpoint
                    await closed('192.0.2.1')
                    await check_local()
                    for extra in ({}, {'Host': 'localhost:19480'}, {'X-Forwarded-For': '127.0.0.1'}):
                        async with session.get(url, headers=extra) as res:
                            assert res.status == 401, res.status
                    calls=r.jev.pick.await_count
                    async with session.post(base+'/v1/chat/completions',json=body) as res:
                        assert res.status==401
                    assert r.jev.pick.await_count==calls
                    secret=net.token()
                    assert secret not in json.dumps(r.snapshot())
                    for key in ('','a'*40,'b'*40,'rct_wrong'):
                        async with session.get(url,headers=headers(key)) as res:
                            assert res.status==401,res.status
                    async with session.get(url,headers=headers(secret)) as res:
                        assert res.status==200,res.status
                        assert [m['id'] for m in (await res.json())['data']]==['auto','example']
                    for path in ['/action','/status','/local-ai/models.json']:
                        async with session.get(base+path,headers=headers(secret)) as res:
                            assert res.status==404
                    async with session.post(base+'/v1/chat/completions',headers=headers(secret),json=body) as res:
                        assert res.status==200,res.status
                        assert (await res.json())['model']=='example'
                        assert res.headers['X-Reactor-Selector']=='jev'
                        assert res.headers['X-Reactor-Task']=='short'
                        assert r.jev.pick.await_args.args[-1]=={'example':'local'}
                    calls=r.jev.pick.await_count
                    for target in ('codex','auto-local','example'):
                        async with session.post(base+'/v1/chat/completions',headers=headers(secret),
                                                json=dict(body,model=target)) as res:
                            assert res.status==(403 if target=='codex' else 200),res.status
                            assert 'X-Reactor-Selector' not in res.headers
                    assert r.jev.pick.await_count==calls
                    await net.change('network-rotate','')
                    async with session.get(url,headers=headers(secret)) as res:
                        assert res.status==401
                    async with session.get('http://127.0.0.1:19480/v1/models',headers=headers('a'*40)) as res:
                        assert res.status==200
                await net.change('network-off','')
                await check_local()
                await closed('127.0.0.1')
                await closed('192.0.2.1')
        finally:
            await r.network.stop()
            await runner.cleanup()
    print('Isolated API: loopback, reverse-proxy backend, unsafe target rejection, authentication, shared AUTO selector, local executors, rotation and close OK')

if __name__=='__main__':
    asyncio.run(main())
