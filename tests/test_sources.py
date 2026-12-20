import asyncio
import hashlib
import json
import tempfile
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, mock

from reactor import app, claude_bridge, cloud, native, pi_bridge, routing, sources
from test_reactor import ROWS, message


class SourcesTests(IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name)
        for name,key in [('api','a'),('pair','p')]:
            native.atomic(self.home/(name+'.key'),key*40)
        self.state=self.home/'agent-local'
        self.state.mkdir()
        self.usage=self.home/'agents/usage'
        self.usage.mkdir(parents=True)
        (self.usage/'other.json').write_text('{"ready":true}')
        for module in (native,sources):
            patch=mock.patch.object(module,'OM_STATE',self.state)
            patch.start()
            self.addCleanup(patch.stop)
        patch=mock.patch.object(app,'PRIVATE',self.home)
        patch.start()
        self.addCleanup(patch.stop)
        self.r=app.Reactor({})
        self.r.agents.path=self.usage/"reactor.json"
        self.r.pool.available=lambda:ROWS
        self.r.pool.can_load=lambda *args:True
        self.r.publish=mock.Mock()
        self.r.forward=mock.AsyncMock(side_effect=lambda *args:args[-1])
        self.local=dict(recipe='inkling',kind='text',unit='inactive',ctx=32768,port=11435,fits=True)
        (self.state/'status.json').write_text(json.dumps(dict(models={'inkling':self.local})))
        (self.state/'list.json').write_text(json.dumps([
            dict(id='image',kind='image',available=True),dict(id='too-big',kind='text',available=False),
            dict(id='download',kind='text',available=True,context=8192)]))
        (self.usage/'codex.json').write_text('{"ready":true}')
        (self.home/'models_cache.json').write_text(json.dumps(dict(models=[
            dict(slug='gpt-visible',context_window=100000,visibility='list',description='not exported'),
            dict(slug='gpt-hidden',context_window=100000,visibility='hide')])))
        for patch in [mock.patch.object(cloud,'account_home',return_value=self.home),
                      mock.patch.object(pi_bridge,'listing',return_value=[
                          dict(provider='other',id='Org/Foo:1',contextWindow=32768,input=['text']),
                          dict(provider='reactor',id='loop',contextWindow=4096,input=['text'])])]:
            patch.start()
            self.addCleanup(patch.stop)

    async def action(self,op,value=''):
        req=mock.Mock(method='POST',json=mock.AsyncMock(return_value=dict(
            generation=self.r.generation,action=op,value=value)))
        return json.loads((await self.r.control(req)).text)

    async def ask(self,name,key='a'*40,text='hello'):
        req=mock.Mock(path='/v1/chat/completions',content_type='application/json',
                      headers={'Authorization':'Bearer '+key},match_info={},
                      json=mock.AsyncMock(return_value=message(name,text)))
        return await self.r.chat(req)

    def test_tool_support_requires_verified_omarchy_recipe_and_runtime(self):
        name='inkling-2-mini-llamacpp'
        for recipe,runtime,expected in ((name,'llamacpp-inkling2',True),(name,'other',False),
                                        ('other','llamacpp-inkling2',False),(name,None,False)):
            row=dict(self.local,recipe=recipe,runtime=runtime)
            (self.state/'status.json').write_text(json.dumps(dict(models={recipe:row})))
            model=native.omarchy_rows()[recipe]
            self.assertIs(model['tools'],expected)
            self.assertFalse(self.r.preferences.get(model)['enabled'])

    def test_omarchy_weight_size_only_counts_main_file(self):
        manifest=self.state/'models'/'inkling.json'
        manifest.parent.mkdir()
        doc=dict(recipe_id='inkling',roles=dict(model='weights.gguf'),
                 files=[dict(dest='draft.gguf',size=20),dict(dest='weights.gguf',size=639446688)])
        manifest.write_text(json.dumps(doc))
        self.assertEqual(native.omarchy_rows()['inkling']['fileBytes'],639446688)
        for bad in (dict(doc,recipe_id='other'),dict(doc,files=[]),dict(doc,roles=None)):
            manifest.write_text(json.dumps(bad))
            self.assertIsNone(native.omarchy_rows()['inkling']['fileBytes'])

    async def test_discovery_and_local_persistence(self):
        result=await self.action('source-list')
        offers={m['id']:m for m in result['offers']}
        self.assertEqual(set(offers),{'inkling','download','codex-gpt-visible',sources.identifier('other','Org/Foo:1')})
        self.assertTrue(offers['download']['install'])
        self.assertNotIn('not exported',str(offers))
        self.assertNotIn(str(self.home),str(offers))
        with self.assertRaises(routing.Rejected):
            await self.action('source-add','download')
        snapshot=await self.action('source-add','inkling')
        self.assertFalse(snapshot['models'][-1]['policy']['enabled'])
        self.assertEqual((await self.ask('inkling'))['X-Reactor-Model'],'inkling')
        fresh=sources.Sources(self.r.sources.path)
        fresh.load()
        self.assertIn('inkling',fresh.rows({},False))
        await self.action('select','inkling')
        self.assertEqual((await self.action('source-remove','inkling'))['mode'],'auto')
        self.assertNotIn('inkling',self.r.rows())
        self.assertIn('inkling',native.omarchy_rows())

    async def test_native_profile_visibility_and_restore(self):
        self.r.pool.config['models']=list(ROWS.values())
        await self.action('select','small')
        self.r.active['test']=('small',None)
        with self.assertRaisesRegex(routing.Rejected,'busy'):
            await self.action('source-disable','small')
        self.r.active.clear()
        state=await self.action('source-disable','small')
        self.assertEqual(state['mode'],'auto')
        self.assertEqual((self.home/'selection').read_text().strip(),'auto')
        self.assertIn('small',self.r.managed_rows())
        self.assertNotIn('small',[r['id'] for r in state['models']])
        for scope in ['api','local','pair','client-net']:
            self.assertNotIn('small',[r['recipe'] for r in self.r.catalog(scope)])
        with self.assertRaises(routing.Rejected):
            await self.ask('small')
        self.assertNotEqual((await self.ask('auto'))['X-Reactor-Model'],'small')
        with self.assertRaises(routing.Rejected):
            await self.action('source-disable','invalid')
        await self.action('source-enable','small')
        self.assertEqual((await self.ask('small'))['X-Reactor-Model'],'small')
        self.assertTrue(self.r.preferences.get(self.r.rows()['small'])['enabled'])

    async def test_omarchy_base_can_be_removed_and_restored(self):
        self.r.pool.omarchy=True
        self.r.pool.available=native.omarchy_rows
        self.assertIn('inkling',self.r.rows())
        await self.action('source-disable','inkling')
        row=next(m for m in (await self.action('source-list'))['offers'] if m['id']=='inkling')
        self.assertTrue(row['fixed'])
        self.assertFalse(row['added'])
        self.assertNotIn('inkling',self.r.rows())
        await self.action('source-enable','inkling')
        self.assertIn('inkling',self.r.rows())

    async def test_codex_model_and_boundaries(self):
        name='codex-gpt-visible'
        await self.action('source-list')
        with self.assertRaisesRegex(routing.Rejected,'permission_required'):
            await self.action('source-add',name)
        await self.action('source-allow',name)
        self.assertFalse(self.r.sources.path.exists())
        self.assertIn(name,[m['recipe'] for m in self.r.catalog('api')])
        for scope in ('pair','client'):
            self.assertNotIn(name,[m['recipe'] for m in self.r.catalog(scope)])
        token='rct_'+'x'*43
        self.r.tokens.update('token-add',hashlib.sha256(token.encode()).hexdigest())
        with self.assertRaises(routing.Rejected):
            await self.ask(name,token)
        await self.action('select',name)
        self.assertEqual((self.home/'selection').read_text().strip(),'auto')
        self.assertNotEqual((await self.ask('default',token))['X-Reactor-Model'],name)
        self.assertNotEqual((await self.ask('auto'))['X-Reactor-Model'],name)
        async def answer(messages, **kwargs):
            self.assertEqual(kwargs,dict(model='gpt-visible',expected_home=self.home))
            yield 'cloud test'
        with mock.patch.object(cloud,'answer',answer):
            self.assertEqual(json.loads((await self.ask(name)).text)['model'],name)
            pref=self.r.preferences.get(self.r.rows()[name])
            revision=pref.pop('revision')
            pref.update(enabled=True,description='Only if requested',keywords='hello')
            await self.action('policy',dict(id=name,revision=revision,policy=pref))
            self.assertNotEqual((await self.ask('auto'))['X-Reactor-Model'],name)
            for text in ['Используй облако: hello','Codex: hello']:
                self.assertEqual(json.loads((await self.ask('auto',text=text)).text)['model'],name)
                with self.assertRaisesRegex(routing.Rejected,'cloud_auto_unavailable'):
                    await self.ask('auto',token,text)
            self.assertNotEqual((await self.ask('auto'))['X-Reactor-Model'],name)
            self.assertNotEqual((await self.ask('auto-local'))['X-Reactor-Model'],name)
            self.assertNotEqual((await self.ask('auto',token))['X-Reactor-Model'],name)
        self.assertEqual((await self.action('disconnect'))['mode'],'auto')
        self.assertNotIn(name,self.r.rows())

    async def test_pause_restore_and_restart(self):
        name='codex-gpt-visible'
        other=sources.identifier('other','Org/Foo:1')
        await self.action('source-list')
        for key in (name,other):
            await self.action('source-allow',key)
        await self.action('select',name)
        pref=self.r.preferences.get(self.r.rows()[name])
        rev=pref.pop('revision')
        pref.update(enabled=True,priority=77,description='Code reviewer',keywords='review')
        await self.action('policy',dict(id=name,revision=rev,policy=pref))
        state=await self.action('disconnect')
        self.assertEqual(state['mode'],'auto')
        for scope in ('api','local','pair','client-net'):
            self.assertFalse({name,other} & {row['recipe'] for row in self.r.catalog(scope)})
        self.assertNotEqual((await self.ask('auto'))['X-Reactor-Model'],name)
        with self.assertRaisesRegex(routing.Rejected,'model_unavailable'):
            await self.ask(name)
        offers=(await self.action('source-list'))['offers']
        self.assertEqual({r['id'] for r in offers if r.get('paused')},{name,other})
        stored=self.r.sources.cloud_path
        self.assertEqual(stored.stat().st_mode & 0o777,0o600)
        self.assertNotIn(str(self.home),stored.read_text())
        self.r.sources=sources.Sources(self.r.sources.path,self.r.agents)
        self.r.sources.load()
        self.r.preferences.load()
        self.assertNotIn(name,self.r.rows())
        state=await self.action('source-resume')
        self.assertEqual(state['mode'],name)
        self.assertEqual(set(self.r.sources.cloud),{name,other})
        saved=self.r.preferences.get(self.r.rows()[name])
        saved.pop('revision')
        self.assertEqual(saved,pref)
        self.assertNotIn(name,self.r.rows('local'))
        self.assertEqual((await self.action('source-pause',name))['mode'],'auto')
        self.assertIn(other,self.r.rows())
        await self.action('select','small')
        self.assertEqual((await self.action('source-resume',name))['mode'],'small')
        await self.action('disconnect')
        await self.action('source-remove',name)
        await self.action('source-resume')
        self.assertEqual(set(self.r.sources.cloud),{other})
        self.assertNotIn(name,json.loads(stored.read_text())['models'])
        self.assertEqual(self.r.preferences.saved[name],pref)

    async def test_resume_skips_missing_or_switched_account(self):
        name='codex-gpt-visible'
        other=sources.identifier('other','Org/Foo:1')
        await self.action('source-list')
        for key in (name,other):
            await self.action('source-allow',key)
        await self.action('disconnect')
        (self.usage/'codex.json').write_text('{"ready":false}')
        await self.action('source-resume')
        self.assertEqual(set(self.r.sources.cloud),{other})
        offers=(await self.action('source-list'))['offers']
        offline=next(r for r in offers if r['id']==name)
        self.assertTrue(offline['unavailable'] and offline['paused'])
        (self.usage/'codex.json').write_text('{"ready":true}')
        second=self.home/'new'
        second.mkdir()
        (second/'models_cache.json').write_text((self.home/'models_cache.json').read_text())
        with mock.patch.object(cloud,'account_home',return_value=second):
            with self.assertRaisesRegex(routing.Rejected,'profile_changed'):
                await self.action('source-resume',name)
            offers=(await self.action('source-list'))['offers']
            self.assertTrue(next(r for r in offers if r['id']==name)['changed'])
            self.assertNotIn(name,self.r.rows())
            await self.action('source-allow',name)
            self.assertEqual(self.r.sources.cloud[name]['home'],second)

    async def test_disconnect_cancels_pending_resume(self):
        await self.action('source-list')
        name='codex-gpt-visible'
        await self.action('source-allow',name)
        await self.action('disconnect')
        started=asyncio.Event()
        finish=asyncio.Event()
        async def lookup(agents):
            started.set()
            await finish.wait()
            return self.r.sources.offers
        with mock.patch.object(sources,'discover',lookup):
            pending=asyncio.create_task(self.action('source-resume'))
            await asyncio.wait_for(started.wait(),1)
            await self.action('disconnect')
            finish.set()
            with self.assertRaisesRegex(routing.Rejected,'refresh_sources'):
                await pending
        self.assertNotIn(name,self.r.rows())

    async def test_cloud_group_controls(self):
        names=['codex-gpt-visible',sources.identifier('other','Org/Foo:1')]
        await self.action('source-list')
        enable=json.dumps(dict(op='cloud-on',ids=names))
        disable=json.dumps(dict(op='cloud-off',ids=names))
        with mock.patch.object(cloud,'account_home',return_value=self.home/'different'):
            with self.assertRaisesRegex(routing.Rejected,'profile_changed'):
                await self.action('source-batch',enable)
        self.assertFalse(self.r.sources.cloud)
        await self.action('source-batch',enable)
        self.assertEqual(set(self.r.sources.cloud),set(names))
        self.assertFalse(set(names).intersection(self.r.rows('client-net')))
        await self.action('select',names[0])
        await self.action('source-batch',disable)
        self.assertFalse(self.r.sources.cloud)
        self.assertEqual(set(self.r.sources.saved_cloud),set(names))
        self.assertEqual(self.r.selected,'auto')
        await self.action('source-batch',enable)
        self.assertEqual(self.r.selected,names[0])

    async def test_model_names_and_visibility(self):
        await self.action('source-list')
        await self.action('source-allow','codex-gpt-visible')
        opaque=sources.identifier('other','Org/Foo:1')
        state=await self.action('source-allow',opaque)
        self.assertEqual(next(m['provider'] for m in state['models'] if m['id']==opaque),'other')
        req=mock.Mock(path='/v1/models',headers={'Authorization':'Bearer '+'a'*40})
        data=json.loads((await self.r.models(req)).text)['data']
        labels={m['id']:m['name'] for m in data}
        self.assertEqual(labels['auto'],'auto (reactor -> auto)')
        for name in ROWS:
            self.assertEqual(labels[name],name+' (reactor -> local)')
        self.assertEqual(labels['codex-gpt-visible'],'codex-gpt-visible (reactor -> codex)')
        self.assertEqual(labels[opaque],opaque+' (reactor -> other)')
        req.headers={}
        req.host=req.remote='127.0.0.1'
        public=json.loads((await self.r.models(req)).text)['data']
        self.assertEqual([m['id'] for m in public],['auto',*ROWS])
        self.assertEqual([m['name'] for m in public],[m['name'] for m in self.r.catalog('pair')])

    async def test_pi_provider_requires_agents_at_discovery_grant_and_use(self):
        state=self.usage/'other.json'
        name=sources.identifier('other','Org/Foo:1')
        state.unlink()
        self.assertNotIn(name,[r['id'] for r in (await self.action('source-list'))['offers']])
        state.write_text('{"ready":true}')
        await self.action('source-list')
        state.write_text('{"ready":true,"usageStatusText":"Waiting for auth"}')
        with self.assertRaisesRegex(routing.Rejected,'profile_changed'):
            await self.action('source-allow',name)
        state.write_text('{"ready":true}')
        await self.action('source-allow',name)
        state.write_text('{"ready":false}')
        self.assertNotIn(name,self.r.rows())
        with self.assertRaisesRegex(routing.Rejected,'model_unavailable'):
            await self.ask(name)
        await self.action('source-remove',name)

    async def test_claude_discovery_and_dispatch(self):
        name='claude-sonnet-5-5'
        status=self.usage/'claude.json'
        with mock.patch.object(claude_bridge,'listing',return_value=('profile-a',{name:32768})) as listing:
            await self.action('source-list')
            listing.assert_not_awaited()
            status.write_text('{"id":"claude","ready":true}')
            result=await self.action('source-list')
            self.assertNotIn('profile-a',str(result))
            offer=next(r for r in result['offers'] if r['id']==name)
            self.assertEqual((offer['provider'],offer['model'],offer['added']),('claude',name,False))
            self.assertNotIn(name,self.r.rows())
            listing.return_value=('profile-b',{name:32768})
            with self.assertRaisesRegex(routing.Rejected,'profile_changed'):
                await self.action('source-allow',name)
            await self.action('source-list')
            state=await self.action('source-allow',name)
            row=next(m for m in state['models'] if m['id']==name)
            self.assertFalse(row['policy']['enabled'])
            self.assertNotIn(name,self.r.rows('local'))
            self.assertNotIn(name,self.r.rows('client-net'))
            async def answer(row,messages):
                self.assertEqual(row['profile'],'profile-b')
                yield 'hello'
            with mock.patch.object(claude_bridge,'answer',answer):
                reply=await self.ask(name)
                self.assertEqual(json.loads(reply.text)['choices'][0]['message']['content'],'hello')
            await self.action('source-remove',name)
            self.assertNotIn(name,self.r.rows())

    async def test_agents_key_provider_requires_fresh_grant_after_change(self):
        (self.usage/'openrouter.json').write_text('{"ready":true}')
        entry=dict(provider='openrouter',id='example/sample',input=['text'],contextWindow=8192)
        with mock.patch.object(pi_bridge,'listing',return_value=[entry]), \
             mock.patch.object(pi_bridge,'credential',return_value='test-key-one') as key:
            offers=(await self.action('source-list'))['offers']
            name=next(r['id'] for r in offers if r['provider']=='openrouter')
            self.assertNotIn(name,self.r.rows())
            self.assertNotIn('test-key-one',json.dumps(offers))
            key.return_value='test-key-two'
            with self.assertRaisesRegex(routing.Rejected,'profile_changed'):
                await self.action('source-allow',name)
            await self.action('source-list')
            await self.action('source-allow',name)
            row=self.r.sources.cloud[name]
            self.assertNotIn('test-key-two',self.r.sources.cloud_path.read_text())
            self.assertNotIn(name,self.r.rows('local'))
            key.return_value='test-key-three'
            with self.assertRaises(cloud.CloudError):
                pi_bridge.isolated_env(self.home,['openrouter'],row)
            self.r.sources.pause(name)
            with self.assertRaisesRegex(routing.Rejected,'profile_changed'):
                await self.r.sources.resume(name,ROWS)
            key.return_value=None
            self.assertNotIn(name,await sources.discover(self.r.agents))

    async def test_provider_dispatch(self):
        await self.action('source-list')
        name=sources.identifier('other','Org/Foo:1')
        await self.action('source-allow',name)
        async def answer(row,messages):
            self.assertEqual((row['provider'],row['upstream']),('other','Org/Foo:1'))
            yield 'ok'
        with mock.patch.object(pi_bridge,'answer',answer):
            self.assertEqual(json.loads((await self.ask(name)).text)['model'],name)
        await self.action('source-remove',name)
        with self.assertRaisesRegex(routing.Rejected,'model_unavailable'):
            await self.ask(name)

    async def test_account_switch_refuses_add(self):
        await self.action('source-list')
        with mock.patch.object(cloud,'account_home',return_value=self.home/'new'):
            with self.assertRaisesRegex(routing.Rejected,'profile_changed'):
                await self.action('source-allow','codex-gpt-visible')

    async def test_memory_estimate_does_not_hide_installed_models(self):
        self.local['fits']=False
        (self.state/'status.json').write_text(json.dumps(dict(models={'inkling':self.local})))
        row=dict(native.omarchy_rows()['inkling'],description='Model')
        with self.assertRaisesRegex(routing.Rejected,'no_compatible_local_model'):
            routing.choose(message(),{'inkling':row},'auto',False)
        self.assertEqual(routing.choose(message('inkling'),{'inkling':row},'auto',False)[0],'inkling')
