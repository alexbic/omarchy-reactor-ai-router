import json
from pathlib import Path
import tempfile
from unittest import IsolatedAsyncioTestCase, mock

from aiohttp import web, ClientSession
from aiohttp.test_utils import TestServer, TestClient

from reactor import app, native


def chunk(delta, finish=None):
    return dict(choices=[dict(index=0,delta=delta,finish_reason=finish)])


class ResponsesTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        with mock.patch.object(app,'PRIVATE',self.root), mock.patch.object(native,'topology',return_value=[]):
            for key,value in [('api','a'),('pair','b')]:
                native.atomic(self.root/(key+'.key'),value*40)
            self.r=app.Reactor({})
        self.r.pool.available=lambda: {'demo':dict(id='demo',role='cpu',description='writer',tools=True,ctx=16384)}
        self.r.pool.can_load=lambda row,warm: True
        self.r.publish=lambda:None
        self.r.jev_enabled=True
        self.r.jev.pick=mock.AsyncMock(return_value=(('chat','demo'),'jev'))
        self.r.session=ClientSession(trust_env=False)
        self.addAsyncCleanup(self.r.session.close)
        self.seen=[]
        self.answer=dict(choices=[dict(index=0,message=dict(role='assistant',content='OK'),finish_reason='stop')],
                         usage=dict(prompt_tokens=9,completion_tokens=1,total_tokens=10))
        self.terminator="data: [DONE]\n\n"
        self.events=[chunk(dict(content='Hel')),chunk(dict(content='lo'),'stop')]
        async def upstream(req):
            self.seen.append(await req.json())
            if self.seen[-1].get('stream'):
                text=''.join('data: '+json.dumps(c)+'\n\n' for c in self.events)+self.terminator
                return web.Response(text=text,content_type='text/event-stream')
            return web.json_response(self.answer)
        server=web.Application()
        server.router.add_post('/completion',upstream)
        worker=TestServer(server)
        await worker.start_server()
        self.addAsyncCleanup(worker.close)
        self.r.pool.target=mock.AsyncMock(return_value=(str(worker.make_url('/completion')),{},None))
        api=web.Application(middlewares=[app.errors])
        api.add_routes(self.r.network.routes)
        self.client=TestClient(TestServer(api))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.r.port=self.client.server.port

    async def post(self, data, headers=None, path='/v1/responses',status=200):
        async with self.client.post(path,json=data,headers=headers) as reply:
            self.assertEqual(reply.status,status,await reply.text())
            self.headers=reply.headers
            if reply.content_type=='text/event-stream':
                return [json.loads(line[6:]) if line!='data: [DONE]' else 'done'
                        for line in (await reply.text()).splitlines() if line.startswith('data: ')]
            return await reply.json()

    async def test_auto(self):
        result=await self.post(dict(model='auto',store=False,instructions='Be brief',max_output_tokens=30,
                                    input=[dict(type='message',role='user',content=[dict(type='input_text',text='Hello')])]))
        self.assertEqual(result['model'],'demo')
        self.assertEqual(result['output'][0]['content'][0]['text'],'OK')
        self.assertEqual(result['usage']['total_tokens'],10)
        self.assertFalse(result['store'])
        self.assertEqual(self.seen[-1]['max_tokens'],30)
        self.assertEqual(self.seen[-1]['messages'][0],dict(role='system',content='Be brief'))
        self.assertEqual(self.headers['X-Reactor-Selector'],'jev')
        self.r.jev.pick.assert_awaited_once()

    async def test_stream(self):
        events=await self.post(dict(model='demo',stream=True,input='hello'))
        self.assertEqual([e['sequence_number'] for e in events],list(range(len(events))))
        self.assertEqual([e['type'] for e in events],['response.'+k for k in (
            'created','in_progress','output_item.added','content_part.added','output_text.delta',
            'output_text.delta','output_text.done','content_part.done','output_item.done','completed')])
        self.assertEqual(events[0]['response']['output'],[])
        self.assertEqual(events[-1]['response']['output'][0]['content'][0]['text'],'Hello')
        self.terminator="data: [DONE]\n\n"
        self.events=[chunk(dict(content='partial'),'length')]
        events=await self.post(dict(model='demo',stream=True,input='hello'))
        self.assertEqual(events[-1]['type'],'response.incomplete')
        self.assertEqual(events[-1]['response']['incomplete_details']['reason'],'max_output_tokens')
        self.r.jev.pick.assert_not_awaited()

    async def test_interrupted_stream(self):
        self.terminator=''
        events=await self.post(dict(model='demo',stream=True,input='hi'))
        self.assertEqual(events[-1]['type'],'response.failed')
        self.assertEqual(events[-1]['response']['error']['message'],'stream_incomplete')
        self.assertNotIn('response.completed',[event['type'] for event in events])

    async def test_tool_stream_and_replay(self):
        self.events=[chunk(dict(tool_calls=[dict(index=0,id='call_demo',type='function',
                      function=dict(name='weather',arguments='{"city":'))])),
                     chunk(dict(tool_calls=[dict(index=0,function=dict(arguments='"Example"}'))]),'tool_calls')]
        prompt=dict(role='user',content='Check the weather')
        tool=dict(type='function',name='weather',parameters=dict(type='object'))
        events=await self.post(dict(model='auto',stream=True,input=[prompt],tools=[tool],tool_choice='required'),
                               {'X-Reactor-Local-Only':'1'})
        call=events[-1]['response']['output'][0]
        self.assertEqual(call['type'],'function_call')
        self.assertEqual(call['call_id'],'call_demo')
        self.assertEqual(call['arguments'],'{"city":"Example"}')
        self.assertEqual(self.seen[-1]['tools'][0]['function']['name'],'weather')
        reply=await self.post(dict(model='auto',tools=[tool],input=[
            prompt,call,dict(type='function_call_output',call_id=call['call_id'],output='Sunny')]))
        self.assertEqual(reply['status'],'completed')
        self.assertEqual(self.seen[-1]['messages'][-1]['tool_call_id'],'call_demo')
        self.assertEqual(self.headers['X-Reactor-Local-Only'],'1')
        self.r.jev.pick.assert_not_awaited()

    async def test_forbidden_and_private(self):
        query=dict(model='auto',input='Hi')
        for headers in [{'Origin':'https://example.org'},{'Authorization':'Bearer bad'}]:
            await self.post(query,headers,status=401)
        for extra in [dict(store=True),dict(previous_response_id='demo'),dict(tools=[dict(type='web_search')]),
                      dict(input=[dict(role='user',content=[dict(type='input_image')])])]:
            await self.post({**query,**extra},status=422)
        await self.post(dict(model='auto',input='hello',instructions='Локально: тест'))
        self.assertEqual(self.headers['X-Reactor-Local-Only'],'1')
        self.assertEqual(len(self.seen),1)
        self.r.jev.pick.assert_not_awaited()

    async def test_chat_unchanged(self):
        result=await self.post(dict(model='demo',messages=[dict(role='user',content='hi')],stream=True),
                               path='/v1/chat/completions')
        self.assertEqual(result,[*self.events,'done'])

    async def test_cloud_boundary(self):
        self.r.cloud='connected'
        headers={'Authorization':'Bearer '+'a'*40}
        async def answer(*args,**kwargs):
            yield 'hello'
        with mock.patch.object(app.cloud,'answer',side_effect=answer) as provider:
            await self.post(dict(model='codex',input='Локально: тест'),headers,status=403)
            await self.post(dict(model='codex',input='demo'),status=403)
            provider.assert_not_called()
            for stream in [False,True]:
                result=await self.post(dict(model='codex',input='hi',stream=stream),headers)
                if stream:
                    result=result[-1]['response']
                self.assertEqual(result['output'][0]['content'][0]['text'],'hello')
