import asyncio
import json
import tempfile
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, TestCase, mock

from reactor import app, native, routing


def message(name='auto',text='hello',**extra):
    return routing.validate(dict(model=name,messages=[dict(role='user',content=text)],**extra))


ROWS={
    'small':dict(id='small',description='Summaries',role='igpu',ctx=8192,rank=55),
    'large':dict(id='large',description='Code',role='gpu',ctx=32768,rank=90,tools=True),
    'test-only':dict(id='test-only',description='Manual',role='cpu',ctx=32768,rank=500,manual=True)
}


class RouterTests(TestCase):
    def test_auto(self):
        self.assertEqual(routing.choose(message(),ROWS,'codex',True),('large','rank'))
        self.assertEqual(routing.choose(message(text='python code'),ROWS,'auto',False)[0],'large')

    def test_privacy(self):
        for requested,enabled in [('auto-local',True),('auto',False)]:
            payload=message(requested,'исследуй архитектуру')
            self.assertEqual(routing.choose(payload,ROWS,'codex',enabled)[0],'large')
            with self.assertRaises(routing.Rejected):
                routing.choose(payload,{},'codex',enabled)
        self.assertEqual(routing.choose(message('auto','исследуй архитектуру'),ROWS,'auto',True)[0],'large')

    def test_explicit(self):
        self.assertEqual(routing.choose(message('test-only'),ROWS,'auto',False)[0],'test-only')
        with self.assertRaises(routing.Rejected):
            routing.choose(message('missing'),ROWS,'auto',True)
        with self.assertRaises(routing.Rejected):
            routing.choose(message('codex'),ROWS,'auto',False)

    def test_tools_local(self):
        b=message('auto','research',tools=[dict(type='function')])
        self.assertEqual(routing.choose(b,ROWS,'auto',True)[0],'large')
        with self.assertRaises(routing.Rejected):
            routing.choose(b,{},'auto',True)

    def test_context(self):
        self.assertEqual(routing.choose(message(max_tokens=8500),ROWS,'auto',False)[0],'large')
        with self.assertRaises(routing.Rejected):
            routing.choose(message('small',max_tokens=8500),ROWS,'auto',False)

    def test_binding(self):
        b=routing.Bindings()
        b.add('api','a','large')
        t=[dict(role='tool',tool_call_id='a',content='done')]
        self.assertEqual(b.lookup('api',t),'large')
        with self.assertRaises(routing.Rejected):
            b.lookup('pair',t)
        with self.assertRaises(routing.Rejected):
            routing.choose(message('small'),ROWS,'auto',True,'large')
        b.entries['api','a']=(0,'large')
        with self.assertRaises(routing.Rejected):
            b.lookup('api',t)

    def test_untrusted(self):
        for bad in [dict(model='bad/id'),dict(max_tokens=-1),dict(stream='true'),dict(proxy='whatever'),
                    dict(messages=[dict(role='user',content=[dict(type='image_url')])])]:
            with self.assertRaises(routing.Rejected):
                routing.validate({**message(),**bad})


class NativeTests(TestCase):
    def test_reversed_and_missing_gpu(self):
        rules={'gpu':dict(chip='123',match=['9700'],backend='Vulkan')}
        card=dict(chip='123')
        listing='  Vulkan0: AMD 890M\n  Vulkan1: AMD R9700\n  ROCm0: AMD R9700\n'
        self.assertEqual(native.device_map(listing,[card],rules),dict(cpu='none',gpu='Vulkan1'))
        self.assertEqual(native.device_map(listing,[],rules),dict(cpu='none'))
        self.assertEqual(native.device_map(listing,[card,card],rules),dict(cpu='none'))

    def test_topology_change(self):
        pool=native.Pool({})
        pool.process=mock.Mock(returncode=None)
        pool.rows=dict(ROWS)
        pool.initial=['different']
        self.assertEqual(set(pool.available()),{'test-only'})

    def test_documented_cpu_profile(self):
        config=Path(__file__).resolve().parents[1]/'examples/config.cpu.json'
        cfg=json.loads(config.read_text())
        with tempfile.TemporaryDirectory() as tmp:
            cfg.update(server='/usr/bin/true',weights=tmp)
            (Path(tmp)/'example.gguf').touch()
            mapping=native.device_map('',[],cfg['devices'])
            rows,skipped,doc=native.build(cfg,mapping,'dummy')
            self.assertFalse(skipped)
            self.assertIn('--device none',doc['models']['demo-cpu']['cmd'])
            self.assertEqual(routing.choose(message(),rows,'auto',False)[0],'demo-cpu')

    def test_compiler(self):
        with tempfile.TemporaryDirectory() as d:
            file=Path(d)/'test.gguf'
            file.touch()
            cfg=dict(server='/usr/bin/true',weights=d,models=[dict(id='safe',file=file.name,
                role='cpu',ctx=4096,cmd='not-an-executable')])
            rows,skip,doc=native.build(cfg,dict(cpu='none'),'dummy')
            self.assertEqual(set(rows),{'safe'})
            self.assertNotIn('not-an-executable',str(doc))
            self.assertNotIn('peers',doc)
            self.assertIn('--offline',doc['models']['safe']['cmd'])
            cfg['models'][0]['file']='../outside.gguf'
            with self.assertRaises(ValueError):
                native.build(cfg,dict(cpu='none'),'dummy')


class ApiTests(IsolatedAsyncioTestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        fixture=Path(temp.name)
        for name,letter in (('api','a'),('pair','b')):
            native.atomic(fixture/(name+'.key'),letter*40)
        with mock.patch.object(app,'PRIVATE',fixture), mock.patch.object(native,"topology",return_value=[]):
            self.r=app.Reactor({})
        self.r.pool.available=lambda:ROWS
        self.r.pool.can_load=lambda row,warm:True
        self.r.publish=lambda:None

    def test_keys(self):
        req=mock.Mock(path='/v1/models',headers={'Authorization':'Bearer '+'b'*40})
        with self.assertRaises(routing.Rejected):
            self.r.authorize(req)
        req.path='/local-ai/models.json'
        self.assertEqual(self.r.authorize(req),'pair')
        self.r.cloud='connected'
        self.assertNotIn('codex',[r['recipe'] for r in self.r.catalog('pair')])

    def test_catalog(self):
        for scope in ('api','pair','client'):
            self.assertEqual([r['recipe'] for r in self.r.catalog(scope)],['auto',*ROWS])
        self.r.cloud='connected'
        self.assertEqual([r['recipe'] for r in self.r.catalog('api')],['auto',*ROWS,'codex'])
        self.r.pool.available=lambda:{f'm{i}':dict(ROWS['small'],id=f'm{i}') for i in range(64)}
        self.assertEqual(len(self.r.catalog('pair')),65)

    async def test_request_mismatch(self):
        req=mock.Mock(path='/local-ai/auto-local/v1/chat/completions',content_type='application/json',
             headers={'Authorization':'Bearer '+'b'*40},match_info={'recipe':'auto-local'},
             json=mock.AsyncMock(return_value=message('codex')))
        with self.assertRaises(routing.Rejected) as err:
            await self.r.chat(req)
        self.assertEqual(err.exception.status,409)

    async def test_stale_action(self):
        req=mock.Mock(method='POST',json=mock.AsyncMock(return_value=dict(generation='wrong',action='connect')))
        with self.assertRaises(routing.Rejected):
            await self.r.control(req)
        self.assertEqual(self.r.cloud,'off')

    async def test_cloud_stream_contract(self):
        async def source(*args,**kwargs):
            yield 'one'
            yield 'two'
        with mock.patch.object(app.cloud,'answer',source):
            response=await self.r.codex(None,message('codex'),{},'mock')
            self.assertEqual(json.loads(response.text)['choices'][0]['message']['content'],'onetwo')

    async def test_final_guard_all_cloud_adapters(self):
        for row in (None,dict(adapter='pi'),dict(adapter='claude')):
            with self.assertRaisesRegex(routing.Rejected,'local_only_required'):
                await self.r.codex(None,message('codex','password=synthetic'),{},'mock',row)
            with self.assertRaisesRegex(routing.Rejected,'local_only_required'):
                await self.r.codex(None,message('codex'),{'X-Reactor-Local-Only':'1'},'mock',row)

    async def test_local_only(self):
        self.r.cloud='connected'
        self.r.forward=mock.AsyncMock(return_value='local')
        self.r.codex=mock.AsyncMock()
        req=mock.Mock(path='/local-ai/auto/v1/chat/completions',content_type='application/json',
             headers={'Authorization':'Bearer '+'b'*40},match_info={'recipe':'auto'},
             json=mock.AsyncMock(return_value=message('auto','research')))
        self.assertEqual(await self.r.chat(req),'local')
        self.r.codex.assert_not_called()
        self.assertEqual(self.r.last['model'],'large')


class PreferenceTests(TestCase):
    def setUp(self):
        from reactor.preferences import Preferences
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.p=Preferences(Path(self.temp.name)/'auto.json')

    def change(self,name,**args):
        policy=self.p.get(ROWS[name])
        rev=policy.pop('revision')
        self.p.save(ROWS,dict(id=name,revision=rev,policy={**policy,**args}))

    def test_disable_and_explicit(self):
        self.change('small',enabled=False)
        self.assertEqual(routing.choose(message(),self.p.apply(ROWS),'auto',False)[0],'large')
        self.assertEqual(routing.choose(message('small'),self.p.apply(ROWS),'auto',False)[0],'small')

    def test_tasks_and_priority(self):
        self.change('small',priority=99,tasks=['code'])
        self.assertEqual(routing.choose(message(text='Python'),self.p.apply(ROWS),'auto',False)[0],'small')
        self.assertEqual(routing.choose(message(),self.p.apply(ROWS),'auto',False)[0],'large')

    def test_keyword_reload_and_reset(self):
        self.change('large',description='Пример',keywords='МАЯК, beacon')
        loaded=type(self.p)(self.p.path)
        loaded.load()
        self.assertEqual(loaded.get(ROWS['large'])['description'],'Пример')
        self.assertEqual(routing.choose(message(text='маяк'),loaded.apply(ROWS),'auto',False),('large','keyword'))
        loaded.save(ROWS,dict(id='large',revision=loaded.get(ROWS['large'])['revision'],reset=True))
        self.assertEqual(routing.choose(message(text='маяк'),loaded.apply(ROWS),'auto',False),('large','rank'))

    def test_validation(self):
        for change in [dict(description='  '),dict(priority=101),dict(priority=True),dict(tasks=[]),dict(tasks=['tools']),dict(keywords='x'*161),dict(description='a\nb')]:
            with self.assertRaises(routing.Rejected):
                self.change('small',**change)
        self.assertFalse(self.p.path.exists())

    def test_description_limit_counts_unicode_characters(self):
        text='я'*319+'🚀'
        self.change('small',description=text)
        with self.assertRaises(routing.Rejected):
            self.change('small',description=text+'!')
        self.assertEqual(self.p.get(ROWS['small'])['description'],text)

    def test_stale_save(self):
        revision=self.p.get(ROWS['large'])['revision']
        self.change('large',priority=47)
        with self.assertRaises(routing.Rejected):
            self.p.save(ROWS,dict(id='large',revision=revision,reset=True))
        self.assertEqual(self.p.get(ROWS['large'])['priority'],47)


    def test_no_implicit_description_or_auto(self):
        self.assertFalse(self.p.get(dict(id='unknown'))['enabled'])
        self.assertEqual(self.p.get(dict(id='unknown'))['description'],'')
        self.assertFalse(self.p.get(ROWS['test-only'])['enabled'])
        self.change('test-only',priority=90,enabled=True)
        self.assertTrue(self.p.get(ROWS['test-only'])['enabled'])

    def test_legacy_descriptions(self):
        from ops.import_descriptions import merge
        rows=[dict(id='a',manual=True),dict(id='b',description='keep'),dict(id='c'),dict(id='d')]
        legacy={k:dict(description='original',cmd='ignored') for k in 'abc'}
        self.assertEqual(merge(rows,legacy,{'c':{}}),['a'])
        self.assertEqual(rows[0],dict(id='a',manual=True,description='original'))
        self.assertEqual(merge(rows,legacy,{'c':{}}),[])
        self.assertFalse(self.p.get(rows[0])['enabled'])
