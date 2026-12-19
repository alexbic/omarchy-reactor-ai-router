import json
import os
import runpy
import select
import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest import TestCase, mock, skipUnless


class PiLaunchTests(TestCase):
    def setUp(self):
        launch=runpy.run_path(str(Path(__file__).resolve().parents[1]/'reactorctl'))
        self.launch=launch['launch_pi']
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.runtime=Path(tmp.name)
        self.state=dict(port=19991,mode='auto',cloud='off',jevEnabled=False,models=[
            dict(id='small',tools=False,ctx=8192,policy=dict(enabled=False,description='',tasks=['chat'])),
            dict(id='code',tools=True,ctx=16384,policy=dict(enabled=True,description='code',tasks=['tools']))])

    def invoke(self,mode,agent=None):
        self.state['mode']=mode
        with mock.patch.dict(self.launch.__globals__,control=lambda:self.state,runtime=self.runtime), \
                mock.patch('os.chdir'),mock.patch('os.execvp') as run:
            self.launch(agent=agent)
        run.assert_called_once()
        exe,argv=run.call_args.args
        self.assertEqual(exe,'pi')
        self.assertEqual(argv[argv.index('--provider')+1],'reactor')
        self.assertEqual(argv[argv.index('--model')+1],mode)
        self.assertEqual(argv[argv.index('--models')+1],'reactor/*')
        overlay=Path(argv[argv.index('--extension')+1])
        self.assertEqual(overlay.stat().st_mode & 0o777,0o600)
        script=overlay.read_text()
        provider=json.JSONDecoder().raw_decode(script.split('registerProvider("reactor", ',1)[1])[0]
        self.assertEqual(provider['baseUrl'],'http://127.0.0.1:19991/v1')
        self.assertTrue(provider['apiKey'].startswith('!cat -- '))
        self.assertIn('--offline',argv)
        self.assertIn('pi.on("model_select"',script)
        return argv,provider['models'],json.JSONDecoder().raw_decode(script.split('new Set(')[1])[0]

    def test_all_profiles_selectable_from_any_start(self):
        for mode in ('auto','code','small'):
            argv,entries,tools=self.invoke(mode)
            self.assertNotIn('--no-tools',argv)
            self.assertEqual([m['id'] for m in entries],['auto','small','code'])
            self.assertEqual([m['contextWindow'] for m in entries],[16384,8192,16384])
            self.assertEqual(tools,['auto','code'])

    def test_cloud_opt_in_keeps_auto_context_local(self):
        self.state['models'].append(dict(id='codex-test',role='cloud',tools=False,ctx=500000,
                                         policy=dict(enabled=True,description='review',tasks=['code'])))
        _,entries,_=self.invoke('auto')
        self.assertEqual(entries[0]['contextWindow'],16384)
        self.assertEqual(entries[-1]['contextWindow'],500000)

    def test_chat_and_cloud(self):
        self.state['cloud']='connected'
        argv,entries,tools=self.invoke('codex',agent=False)
        self.assertIn('--no-tools',argv)
        self.assertEqual(tools,[])
        self.assertEqual(entries[-1]['id'],'codex')
        self.assertEqual(entries[-1]['name'],'codex')
        self.assertEqual(entries[-1]['label'],'(codex)')
        self.state['models'][1]['policy']['enabled']=False
        self.assertEqual(self.invoke('auto')[2],['code'])

    def test_route_names_use_provider_not_id_prefix(self):
        models=self.state['models']
        models.append(dict(models[0],id='codex-local',role='omarchy',provider='Omarchy'))
        for provider in ('openrouter','anthropic','openai-codex','codex','other'):
            models.append(dict(models[0],id='opaque-'+provider,role='cloud',provider=provider))
        _,entries,_=self.invoke('opaque-openrouter')
        self.assertEqual([m['id'] for m in entries],['auto',*[m['id'] for m in models]])
        targets=['auto','local','local','local','openrouter','claude','codex','codex','other']
        self.assertEqual([m['name'] for m in entries],[m['id'] for m in entries])
        self.assertEqual([m['label'] for m in entries],[f'({s})' for s in targets])

    @skipUnless(shutil.which('pi'), 'Pi not installed')
    def test_pi_session_switching(self):
        # Isolate session settings. No prompts or network access are needed.
        argv,_,_=self.invoke('small')
        with subprocess.Popen(argv+['--mode','rpc','--no-session'],cwd=self.runtime,
                              env=dict(os.environ,PI_CODING_AGENT_DIR=str(self.runtime)),
                              stdin=subprocess.PIPE,stdout=subprocess.PIPE,bufsize=0) as pi:
            def rpc(action,**args):
                pi.stdin.write((json.dumps(dict(type=action,**args))+'\n').encode())
                while select.select([pi.stdout],[],[],10)[0]:
                    result=json.loads(pi.stdout.readline())
                    if result.get('command')==action:
                        self.assertTrue(result['success'])
                        return result['data']
                self.fail('Pi RPC timed out')
            try:
                self.assertEqual(rpc('get_state')['model']['id'],'small')
                models=rpc('get_available_models')['models']
                self.assertEqual({m['id']:(m['name'],m['label']) for m in models if m['provider']=='reactor'},
                                 {'auto':('auto','(auto)'),'code':('code','(local)'),'small':('small','(local)')})
                for name in ('auto','code','small'):
                    rpc('set_model',provider='reactor',modelId=name)
                    self.assertEqual(rpc('get_state')['model']['id'],name)
            finally:
                pi.terminate()

    def test_missing(self):
        with self.assertRaisesRegex(ValueError,'model unavailable'):
            self.invoke('missing')
