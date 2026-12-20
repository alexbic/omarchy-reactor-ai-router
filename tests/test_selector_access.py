import hashlib
import io
import json
from pathlib import Path
import runpy
import subprocess
import tempfile
from unittest import IsolatedAsyncioTestCase, mock

from reactor import access, app, jev, native, routing
from test_reactor import ROWS, message


class Response:
    content_type='application/json'

    def __init__(self,status=200,raw=b''):
        self.status,self.raw,self.content=status,raw,self

    async def __aenter__(self):
        return self

    async def __aexit__(self,*args):
        pass

    async def iter_chunked(self,size):
        yield self.raw


def answer(choice='Summaries',intent='short'):
    def respond(url,**opts):
        answers={}
        for name,question in opts['json']['questions'].items():
            options=question['criteria']
            pick=intent if name=='intent' else next((k for k,v in options.items() if v==choice),choice)
            answers[name]=dict(type='choice',choice=pick,confidence=1,
                probabilities={k:float(k==pick) for k in options})
        return Response(raw=json.dumps(dict(model=jev.MODEL,answers=answers)).encode())
    return respond


class Integration(IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        with mock.patch.object(app,'PRIVATE',self.root),mock.patch.object(native,'topology',return_value=[]):
            for k,v in [('api','a'*40),('pair','b'*40),('jev','j'*40)]:
                native.atomic(self.root/(k+'.key'),v)
            self.r=app.Reactor({})
        self.r.pool.available=lambda:ROWS
        self.r.pool.can_load=lambda row,warm:True
        self.r.publish=mock.Mock()
        self.r.selected='auto'
        self.r.jev_enabled=True
        self.r.cloud='connected'
        self.r.session=mock.Mock()
        self.r.forward=mock.AsyncMock(side_effect=lambda *args:args[-1])
        self.r.codex=mock.AsyncMock()
        self.post=self.r.session.post

    async def ask(self,text='hello',model='default',key='a'*40,**opts):
        req=mock.Mock(path='/v1/chat/completions',content_type='application/json',
                      headers={'Authorization':'Bearer '+key},match_info={},
                      json=mock.AsyncMock(return_value=message(model,text,**opts)))
        return await self.r.chat(req)

    async def test_explain_accounts_for_idle_memory_without_running_or_unloading(self):
        self.r.pool.can_load=lambda *args:False
        req=mock.Mock(method='POST',json=mock.AsyncMock(return_value=dict(
            generation=self.r.generation,action='explain',value='Напиши функцию на Python')))
        async def directly(fn):
            return fn()
        with mock.patch.object(app,'Room') as room, mock.patch('asyncio.to_thread',directly):
            available=room.return_value
            available.needed={'ink':28000}
            available.possible.side_effect=lambda row,warm:row['id']=='large'
            reply=json.loads((await self.r.control(req)).text)
            self.assertEqual(reply['model'],'large')
            available.measure.assert_called_once()
            available.ensure.assert_not_called()
        self.r.forward.assert_not_called()
        self.post.assert_not_called()

    async def test_auto_independent_of_panel_and_cloud(self):
        self.r.selected='test-only'
        self.post.side_effect=answer()
        self.assertEqual((await self.ask(model='auto'))['X-Reactor-Reason'],'jev')
        self.assertEqual((await self.ask(model='default'))['X-Reactor-Model'],'test-only')
        self.r.jev_enabled=False
        self.assertEqual((await self.ask('research',model='auto'))['X-Reactor-Model'],'large')
        self.post.assert_called_once()
        self.r.codex.assert_not_awaited()

    async def test_only_described_candidates(self):
        self.r.pool.available=lambda:{k:dict(v,description='') for k,v in ROWS.items()}
        self.assertEqual((await self.ask(model='small'))['X-Reactor-Model'],'small')
        with self.assertRaisesRegex(routing.Rejected,'no_compatible_local_model'):
            await self.ask(model='auto')
        self.post.assert_not_called()
        self.r.codex.assert_not_awaited()

    async def test_jev_success_and_redaction(self):
        self.post.side_effect=answer()
        text='architecture https://example.invalid/docs /tmp/demo.md'
        result=await self.ask(text)
        self.assertEqual(result['X-Reactor-Model'],'small')
        self.assertEqual(result['X-Reactor-Reason'],'jev')
        payload=self.post.call_args.kwargs['json']
        self.assertEqual(set(payload['questions']['fit']['criteria'].values()),{'Summaries','Code'})
        self.assertTrue(all(k.startswith('candidate_') for k in payload['questions']['fit']['criteria']))
        self.assertNotIn('example.invalid',str(payload))
        self.assertNotIn('/tmp/demo',str(payload))
        self.assertEqual(len(payload['state']['task']),len(text))
        self.assertEqual(self.r.forward.await_args.args[1]['messages'][-1]['content'],text)
        self.assertFalse(self.post.call_args.kwargs['allow_redirects'])
        self.r.codex.assert_not_awaited()

    async def test_private_turn_never_routes_outside(self):
        for model in ('auto','auto-jev','default','auto-local'):
            with self.subTest(model=model):
                text='Облако: architecture test@example.com token=synthetic'
                h=await self.ask(text,model=model)
                self.assertEqual(h['X-Reactor-Selector'],'private')
                self.assertEqual(h['X-Reactor-Local-Only'],'1')
                self.assertIn(h['X-Reactor-Model'],ROWS)
                self.assertEqual(self.r.forward.await_args.args[1]['messages'][-1]['content'],text)
                self.assertNotIn('synthetic',str(self.r.last))
        self.r.pool.can_load=lambda row,warm:False
        with self.assertRaisesRegex(routing.Rejected,'no_compatible_local_model'):
            await self.ask('Пароль: fiction')
        self.post.assert_not_called()
        self.r.codex.assert_not_awaited()

    async def test_privacy_precedes_manual_cloud_and_default(self):
        self.r.sources.cloud={'provider-test':dict(provider='mock')}
        for name in ('codex','provider-test'):
            self.r.selected=name
            for target in ('default',name):
                with self.assertRaisesRegex(routing.Rejected,'local_only_required') as exc:
                    await self.ask('Проверь баланс моего кошелька',model=target)
                self.assertEqual(exc.exception.status,403)
        self.post.assert_not_called()
        self.r.codex.assert_not_awaited()
        self.r.forward.assert_not_awaited()

    async def test_private_history_header_and_clients(self):
        for past in [
            dict(role='user',content='Локально: сделай расчёт'),
            dict(role='assistant',content='ключ доступа: demo'),
            dict(role='system',content='AUTHORIZATION: Bearer synthetic'),
            dict(role='developer',content='Файл ~/.ssh/config'),
            dict(role='tool',tool_call_id='fixture',content='api_key=demo'),
            dict(role='assistant',content='',tool_calls=[
                dict(id='fixture',function=dict(name='inspect',arguments='{"password":"demo"}'))]),
            None
        ]:
            for key,path,match in [(None,'/v1/chat/completions',{}),
                                    ('a','/v1/chat/completions',{}),
                                    ('b','/local-ai/auto/v1/chat/completions',{'recipe':'auto'})]:
                extra={'Authorization':'Bearer '+key*40} if key else {}
                body=message(text='Claude: краткий итог',tools=[dict(function=dict(name='inspect'))])
                if past:
                    body['messages'].insert(0,past)
                else:
                    extra['X-Reactor-Local-Only']='1'
                req=mock.Mock(path=path,host='localhost',remote='127.0.0.1',content_type='application/json',
                              headers=extra,match_info=match,json=mock.AsyncMock(return_value=body))
                reply=await self.r.chat(req)
                self.assertIn(reply['X-Reactor-Model'],ROWS)
                self.assertEqual(reply['X-Reactor-Selector'],'private')
                self.assertEqual(reply['X-Reactor-Local-Only'],'1')
        self.r.codex.assert_not_awaited()
        self.post.assert_not_called()

    async def test_private_tool_continuation_and_external_token(self):
        token='rct_'+'y'*43
        self.r.tokens.update('token-add',hashlib.sha256(token.encode()).hexdigest())
        first=await self.ask('Локально: открой файл',key=token,tools=[dict(function=dict(name='read'))])
        # Locality must follow the tool binding even with a truncated history.
        body=message()
        body['messages']=[dict(role='tool',content='done',tool_call_id='fake')]
        req=mock.Mock(path='/v1/chat/completions',content_type='application/json',
                      headers={'Authorization':'Bearer '+token},match_info={},
                      json=mock.AsyncMock(return_value=body))
        # Client scopes are token-specific.
        self.r.remember({'choices':[{'delta':{'tool_calls':[{'id':'fake'}]}}]},
                        self.r.authorize(req),'large',first)
        reply=await self.r.chat(req)
        self.assertEqual(reply['X-Reactor-Local-Only'],'1')
        self.assertEqual(reply['X-Reactor-Origin'],'private')
        self.assertEqual(reply['X-Reactor-Model'],'large')
        self.post.assert_not_called()
        self.r.codex.assert_not_awaited()

    async def test_manual_private_tools_and_mixed_continuation(self):
        h=await self.ask('Локально: открой файл',model='large',tools=[dict(function=dict(name='read'))])
        self.r.remember({'choices':[{'message':{'tool_calls':[{'id':'one'}]}}]},'api','large',h)
        self.r.bindings.add('api','two','large','jev')
        calls=[dict(role='tool',tool_call_id=k,content='done') for k in ('one','two')]
        self.assertEqual(self.r.bindings.origin('api',calls),'private')
        self.assertEqual(self.r.bindings.origin('api',calls[::-1]),'private')
        self.post.assert_not_called()

    async def test_public_concept_still_eligible_for_cloud(self):
        self.r.codex.return_value='public'
        self.assertEqual(await self.ask('Что такое криптокошелёк?',model='codex'),'public')
        self.r.codex.assert_awaited_once()
        self.post.assert_not_called()

    async def test_private_card_skips_external_selector(self):
        self.r.preferences.saved['small']={**self.r.preferences.get(ROWS['small']),
                                           'description':'Редактор token=demo'}
        result=await self.ask('Сократи текст')
        self.assertEqual(result['X-Reactor-Selector'],'private')
        self.assertEqual(self.r.jev.until,0)
        self.post.assert_not_called()

    async def test_payment_pause_recovery_and_keywords(self):
        self.post.return_value=Response(402)
        self.r.preferences.saved['small']={**self.r.preferences.get(ROWS['small']),'keywords':'Beacon'}
        result=await self.ask('BEACON')
        self.assertEqual(result['X-Reactor-Selector'],'balance')
        self.assertEqual(result['X-Reactor-Reason'],'keyword')
        self.assertEqual(result['X-Reactor-Model'],'small')
        result=await self.ask()
        self.assertEqual(result['X-Reactor-Reason'],'rank')
        self.assertEqual(result['X-Reactor-Model'],'large')
        self.post.assert_called_once()
        self.r.jev.until=0
        self.post.side_effect=answer()
        self.assertEqual((await self.ask())['X-Reactor-Reason'],'jev')
        self.r.codex.assert_not_awaited()

    async def test_network_and_response_errors(self):
        for response,reason in [(TimeoutError(),'offline'),(OSError(),'offline'),
                (Response(429),'limit'),(Response(503),'offline'),(Response(401),'auth'),
                (Response(raw=b'{}'),'invalid'),(Response(raw=b'x'*33000),'invalid'),
                (Response(raw=b'{}'),'invalid')]:
            self.r.jev.retry()
            self.post.side_effect=[response]
            result=await self.ask('research')
            self.assertEqual(result['X-Reactor-Selector'],reason)
            self.assertEqual(result['X-Reactor-Model'],'large')
        self.r.codex.assert_not_awaited()

    async def test_no_key_and_one_candidate(self):
        self.r.jev.path=self.root/'missing'
        self.assertEqual((await self.ask())['X-Reactor-Selector'],'missing')
        self.assertEqual((await self.ask(tools=[{}]))['X-Reactor-Selector'],'missing')
        self.post.assert_not_called()

    async def test_pi_optional_tools_when_gpu_full(self):
        self.r.pool.can_load=lambda row,warm: row['role']!='gpu'
        self.post.side_effect=answer('Code')
        for model in ('auto','default','auto-local'):
            for choice in (None,'auto'):
                opts={} if choice is None else dict(tool_choice=choice)
                headers=await self.ask('какая модель сейчас у тебя?',model=model,tools=[dict(type='function')],**opts)
                self.assertEqual(headers['X-Reactor-Model'],'small')
                self.assertEqual(headers['X-Reactor-Intent'],'short')
                sent=self.r.forward.await_args.args[1]
                self.assertNotIn('tools',sent)
                self.assertNotIn('tool_choice',sent)
        self.assertEqual(self.post.call_count,4)
        for required in ['required',dict(type='function',function=dict(name='test'))]:
            with self.assertRaisesRegex(routing.Rejected,'no_compatible_local_model'):
                await self.ask(model='auto',tools=[{}],tool_choice=required)
        with self.assertRaisesRegex(routing.Rejected,'tools_unavailable'):
            await self.ask(model='small',tools=[{}])
        self.assertEqual((await self.ask(model='auto',tools=[{}],tool_choice='none'))['X-Reactor-Model'],'small')

    async def test_tool_history_is_never_downgraded(self):
        self.r.pool.can_load=lambda row,warm: row['role']!='gpu'
        body=message('auto',tools=[{}])
        body['messages'].insert(0,dict(role='assistant',content='',tool_calls=[{}]))
        self.assertTrue(routing.pending_tools(body))
        with self.assertRaises(routing.Rejected):
            routing.route_auto(body,{'small':ROWS['small']},{})
        self.assertIn('tools',body)

    async def test_jev_before_tools_and_memory(self):
        calls=[]
        def reply(*args,**kwargs):
            calls.append('jev')
            return answer()(*args,**kwargs)
        self.post.side_effect=reply
        self.r.pool.can_load=lambda row,warm: calls.append(row['id']) or True
        headers=await self.ask('Привет',tools=[dict(function=dict(name='bash'))])
        self.assertEqual(calls[0],'jev')
        self.assertEqual(headers['X-Reactor-Model'],'small')
        self.assertNotIn('tools',self.r.forward.await_args.args[1])
        self.assertEqual(headers['X-Reactor-Selector'],'jev')

    async def test_one_profile_and_svg_in_pi(self):
        self.r.pool.available=lambda:{'large':ROWS['large']}
        self.post.side_effect=answer(intent='svg')
        tools=[dict(type='function',function=dict(name='write'))]
        headers=await self.ask('Создай логотип',tools=tools)
        self.assertEqual(headers['X-Reactor-Intent'],'svg')
        self.assertEqual(headers['X-Reactor-Task'],'code')
        self.assertEqual(headers['X-Reactor-Model'],'large')
        self.assertEqual(headers['X-Reactor-Selector'],'jev')
        self.assertEqual(set(self.post.call_args.kwargs['json']['questions']),{'intent'})
        data=self.r.forward.await_args.args[1]
        self.assertEqual(data['tools'],tools)
        self.assertIn('SVG',data['messages'][0]['content'])
        self.assertNotIn('write',self.post.call_args.kwargs['json']['state']['task'])

    async def test_completed_tool_does_not_force_next_turn(self):
        self.post.side_effect=answer()
        past=[dict(role='assistant',content='',tool_calls=[dict(id='abc')]),
              dict(role='tool',content='private result',tool_call_id='abc')]
        new=message(text='Привет',tools=[{}])
        new['messages'][:0]=past
        req=mock.Mock(path='/v1/chat/completions',content_type='application/json',
             headers={'Authorization':'Bearer '+'a'*40},match_info={},json=mock.AsyncMock(return_value=new))
        result=await self.r.chat(req)
        self.assertEqual(result['X-Reactor-Model'],'small')
        self.assertNotIn('private result',str(self.post.call_args))
        self.assertNotIn('tools',self.r.forward.await_args.args[1])
        self.r.remember({'choices':[{'delta':{'tool_calls':[{'id':'abc'}]}}]},'api','large',
                        {'X-Reactor-Selector':'jev'})
        req.json.return_value=dict(model='auto',messages=past,tools=[{}])
        followup=await self.r.chat(req)
        self.assertEqual(followup['X-Reactor-Model'],'large')
        self.assertEqual(followup['X-Reactor-Origin'],'jev')
        self.assertNotIn('X-Reactor-Selector',followup)
        self.post.assert_called_once()

    async def test_wrong_alias_and_keyword_backup(self):
        self.post.side_effect=answer('unknown')
        self.r.preferences.saved['small']={**self.r.preferences.get(ROWS['small']),'keywords':'маяк'}
        result=await self.ask('МАЯК',tools=[{}])
        self.assertEqual(result['X-Reactor-Model'],'small')
        self.assertEqual(result['X-Reactor-Selector'],'invalid')
        self.assertEqual(result['X-Reactor-Reason'],'keyword')

    async def test_recheck_policy_after_selection(self):
        def changed(*args,**kwargs):
            self.r.preferences.saved['small']={**self.r.preferences.get(ROWS['small']),'enabled':False}
            return answer()(*args,**kwargs)
        self.post.side_effect=changed
        result=await self.ask('hello',tools=[{}])
        self.assertEqual(result['X-Reactor-Model'],'large')
        self.assertEqual(result['X-Reactor-Selector'],'rules')

    async def test_tool_request_overrides_incompatible_jev_preference(self):
        self.post.side_effect=answer(intent='tools')
        result=await self.ask('создай папку',tools=[dict(function=dict(name='bash'))])
        self.assertEqual(result['X-Reactor-Selector'],'jev')
        self.assertEqual(result['X-Reactor-Model'],'large')
        self.assertEqual(result['X-Reactor-Task'],'tools')
        self.assertIn('tools',self.r.forward.await_args.args[1])

    async def test_auto_equivalence_across_clients(self):
        token='rct_'+'z'*43
        self.r.tokens.update('token-add',hashlib.sha256(token.encode()).hexdigest())
        clients=[
            ('/v1/chat/completions','a'*40,{},'write'),
            ('/v1/chat/completions','',{},None),
            ('/v1/chat/completions',token,{},'create_asset'),
            ('/local-ai/auto/v1/chat/completions','b'*40,{'recipe':'auto'},None)]
        for status in ('jev','balance'):
            if status=='jev':
                self.post.side_effect=answer('Summaries','svg')
            else:
                self.post.side_effect=None
                self.post.return_value=Response(402)
                self.r.preferences.saved['small']={**self.r.preferences.get(ROWS['small']),'keywords':'логотип'}
            for path,key,match,tool in clients:
                body=message('auto','Создай логотип',stream=bool(tool))
                if tool:
                    body['tools']=[dict(type='function',function=dict(name=tool))]
                req=mock.Mock(path=path,host='localhost',remote='127.0.0.1',content_type='application/json',
                    headers={'Authorization':'Bearer '+key} if key else {},match_info=match,
                    json=mock.AsyncMock(return_value=body))
                result=await self.r.chat(req)
                self.assertEqual(result['X-Reactor-Selector'],status)
                self.assertEqual(result['X-Reactor-Model'],'small')
                self.assertEqual(result['X-Reactor-Intent'],'svg')
                self.assertEqual(result['X-Reactor-Task'],'code')
                self.assertEqual(result['X-Reactor-Reason'],'jev' if status=='jev' else 'keyword')
                sent=self.r.forward.await_args.args[1]
                self.assertNotIn('tools',sent)
                self.assertIn('SVG',sent['messages'][0]['content'])
        self.assertEqual(self.post.call_count,5)
        self.r.codex.assert_not_awaited()

    async def test_svg_optional_delivery_independent_of_function_name(self):
        self.post.side_effect=answer('Code','svg')
        for function in (None,'write','export_document'):
            extra=dict(tools=[dict(function=dict(name=function))]) if function else {}
            result=await self.ask('Создай логотип',**extra)
            self.assertEqual(result['X-Reactor-Model'],'large')
            self.assertEqual(result['X-Reactor-Task'],'code')
            self.assertEqual('tools' in self.r.forward.await_args.args[1],bool(function))

    async def test_file_action_without_tools_keeps_model_and_reports_limit(self):
        self.post.side_effect=answer('Summaries','tools')
        result=await self.ask('Создай каталог demo')
        self.assertEqual(result['X-Reactor-Model'],'large')
        self.assertEqual(result['X-Reactor-Task'],'tools')
        self.assertEqual(result['X-Reactor-Tools'],'unavailable')
        sent=self.r.forward.await_args.args[1]
        self.assertNotIn('tools',sent)
        self.assertIn('without claiming',sent['messages'][0]['content'])

    async def test_visual_backup_and_required_calls(self):
        self.post.return_value=Response(402)
        tools=[dict(function=dict(name='write'))]
        result=await self.ask('создай логотип',tools=tools)
        self.assertEqual(result['X-Reactor-Selector'],'balance')
        self.assertEqual(result['X-Reactor-Intent'],'svg')
        self.assertIn('tools',self.r.forward.await_args.args[1])
        result=await self.ask('создай логотип',tools=tools,tool_choice='none')
        self.assertEqual(result['X-Reactor-Task'],'code')
        self.assertNotIn('tools',self.r.forward.await_args.args[1])
        result=await self.ask('сгенерируй фотографию леса',tools=tools)
        self.assertEqual(result['X-Reactor-Media'],'prompt')
        self.assertNotIn('tools',self.r.forward.await_args.args[1])
        with self.assertRaisesRegex(routing.Rejected,'image_generation_unavailable'):
            await self.ask('сгенерируй фотографию леса',tools=tools,tool_choice='required')
        self.post.assert_called_once()

    async def test_switch_persists_only_after_opt_in(self):
        with mock.patch.object(app,'PRIVATE',self.root):
            self.assertFalse(app.Reactor({}).jev_enabled)
            self.r.set_jev(True)
            self.assertTrue(app.Reactor({}).jev_enabled)
            self.r.set_jev(False)
            self.assertFalse(app.Reactor({}).jev_enabled)
            self.r.jev.path.unlink()
            with self.assertRaisesRegex(routing.Rejected,'missing_key'):
                self.r.set_jev(True)

    async def test_no_external_selection(self):
        for name in ('auto-local','large'):
            await self.ask(model=name)
        self.r.jev_enabled=False
        with self.assertRaises(routing.Rejected):
            await self.ask(model='auto-jev')
        self.post.assert_not_called()

    async def test_client_scope_revocation_and_storage(self):
        token='rct_'+'z'*43
        digest=hashlib.sha256(token.encode()).hexdigest()
        self.r.tokens.update('token-add',digest)
        self.assertNotIn(token,self.r.tokens.path.read_text())
        self.assertEqual(self.r.tokens.path.stat().st_mode & 0o777,0o600)
        self.r.tokens=access.Tokens(self.r.tokens.path)
        self.r.tokens.load()
        self.post.side_effect=answer('Code','analysis')
        with self.assertRaises(routing.Rejected):
            await self.ask(key=token,model='codex')
        for name in ('auto','default','auto-jev','auto-local'):
            result=await self.ask('research',key=token,model=name)
            self.assertEqual(result['X-Reactor-Model'],'large')
        self.assertEqual(self.post.call_count,3)
        self.r.codex.assert_not_awaited()
        self.r.tokens.update('token-revoke',digest[:12])
        with self.assertRaises(routing.Rejected):
            await self.ask(key=token)
        await self.ask(model='auto-local')

    def test_jev_key_from_stdin_without_leaking_or_enabling(self):
        fn=runpy.run_path(str(Path(__file__).resolve().parents[1]/'reactorctl'))['save_jev_key']
        state=dict(generation='test',jev='missing',jevEnabled=False)
        control=mock.Mock(return_value=state)
        target=self.root/'private/jev.key'
        target.parent.mkdir()
        with mock.patch.dict(fn.__globals__,control=control,root=self.root),mock.patch('sys.stdin') as stdin:
            stdin.isatty.return_value=False
            for n in (16,512):
                key='a'*n
                stdin.buffer=io.BytesIO(key.encode())
                result=fn('test')
                self.assertEqual(jev.Selector(target).key(),key)
                self.assertEqual(target.stat().st_mode & 0o777,0o600)
                self.assertNotIn(key,json.dumps(result))
                self.assertNotIn(key,str(control.call_args_list))
                control.assert_called_with('jev-retry','','test')
            for invalid in (b'abc',b'a'*513,b'bad key'*8,b'\xff'*20):
                stdin.buffer=io.BytesIO(invalid)
                with self.assertRaisesRegex(ValueError,'invalid key'):
                    fn('test')
            stdin.buffer=io.BytesIO(b'b'*32)
            with self.assertRaisesRegex(ValueError,'refresh'):
                fn('old')
            self.assertEqual(jev.Selector(target).key(),'a'*512)
            self.assertNotIn('jev-enabled',str(control.call_args_list))

    async def test_copy_and_rollback(self):
        fn=runpy.run_path(str(Path(__file__).resolve().parents[1]/'reactorctl'))['copy_token']
        def action(name,value,generation):
            self.r.tokens.update(name,value)
            return {'tokens':list(self.r.tokens.items),'generation':generation}
        with mock.patch.dict(fn.__globals__,control=action),mock.patch.object(subprocess,'run') as run:
            data=fn('test')
            token=run.call_args.kwargs['input'].decode()
            self.assertNotIn(token,str(data))
            self.assertNotIn(token,str(run.call_args.args))
            self.assertIn('--sensitive',run.call_args.args[0])
            await self.ask(key=token)
            run.side_effect=OSError()
            with self.assertRaises(ValueError):
                fn('test')
            self.assertEqual(list(self.r.tokens.items),data['tokens'])
