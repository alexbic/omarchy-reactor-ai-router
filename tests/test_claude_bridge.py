import json
from unittest import IsolatedAsyncioTestCase, mock

from reactor import claude_bridge as bridge
from reactor.cloud import CloudError


class ClaudeBridgeTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.model='claude-sonnet-5-5'
        self.info=dict(account=dict(email='private@example.test',subscriptionType='Claude Pro',
                                    apiProvider='firstParty'),models=[
            dict(value='default',resolvedModel=self.model),
            dict(value='sonnet',resolvedModel=self.model,contextWindow=65536),
            dict(value='fake',resolvedModel='--other'),dict(value='missing')])
        self.profile=bridge.catalog(self.info)[0]
        self.row=dict(profile=self.profile,upstream=self.model)
        self.proc=mock.Mock(returncode=0)
        self.proc.stdin.drain=mock.AsyncMock()
        self.events=[dict(type='control_response',response=dict(
            subtype='success',request_id='catalog',response=self.info))]
        async def read():
            return json.dumps(self.events.pop(0)).encode()+b'\n' if self.events else b''
        self.proc.stdout.readline=read
        patch=mock.patch.object(bridge.asyncio,'create_subprocess_exec',return_value=self.proc)
        self.spawn=patch.start()
        self.addCleanup(patch.stop)

    async def test_metadata_only_and_isolation(self):
        profile,models=await bridge.listing()
        self.assertEqual(models,{self.model:65536})
        self.assertNotIn('private',profile)
        self.proc.stdin.write.assert_called_once()
        self.assertEqual(json.loads(self.proc.stdin.write.call_args.args[0])['type'],'control_request')
        args,kw=self.spawn.call_args
        self.assertEqual(args[:2],('omarchy-agent-account-exec','claude'))
        for flag in ('--safe-mode','--strict-mcp-config','--no-session-persistence'):
            self.assertIn(flag,args)
        self.assertEqual(args[args.index('--tools')+1],'')
        self.assertNotIn('ANTHROPIC_API_KEY',kw['env'])

    async def test_switched_account_does_not_get_prompt(self):
        self.info['account']['email']='changed@example.test'
        with self.assertRaisesRegex(CloudError,'profile'):
            await anext(bridge.answer(self.row,[dict(role='user',content='private prompt')]))
        self.proc.stdin.write.assert_called_once()

    async def test_signed_out(self):
        self.info['account']={}
        self.assertEqual(await bridge.listing(),(None,{}))

    async def test_text_only_and_no_duplicate_result(self):
        self.events.extend([dict(type='system',subtype='init',model=self.model),
            dict(type='stream_event',event=dict(delta=dict(type='thinking_delta',thinking='internal'))),
            dict(type='stream_event',event=dict(delta=dict(type='text_delta',text='OK'))),
            dict(type='result',subtype='success',result='OK')])
        reply=[s async for s in bridge.answer(self.row,[dict(role='user',content='hello')])]
        self.assertEqual(reply,['OK'])
        self.assertEqual(self.proc.stdin.write.call_count,2)
