"""Local acceptance test. No provider requests, no changes to user preferences."""
from pathlib import Path
import asyncio, json, os, sys, subprocess
import aiohttp
ROOT=Path(__file__).resolve().parents[1]
URL='http://127.0.0.1:19480'
CHAT='/v1/chat/completions'


def auth(key):
    return {'Authorization':'Bearer '+(ROOT/('private/'+key+'.key')).read_text().strip()}


def mem():
    return [int(p.read_text())//1048576 for p in sorted(Path('/sys/class/drm').glob('card[0-9]/device/mem_info_vram_used'))]


async def test():
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=360)) as s:
        async with s.get(URL+'/v1/models') as r:
            assert r.status==200
            assert (await r.json())['data'][0]['id']=='auto'
        async with s.get(URL+'/v1/models',headers=auth('api')) as r:
            ids=[m['id'] for m in (await r.json())['data']]
            state=json.loads(subprocess.check_output([ROOT/'reactorctl','status']))
            assert state['cloud']=='off' and all(m['role']!='cloud' for m in state['models'])
            assert ids==['auto',*[m['id'] for m in state['models']]]
            print('OpenAI catalog',len(ids),'entries',flush=True)
        async with s.get(URL+'/local-ai/models.json',headers=auth('pair')) as r:
            doc=await r.json()
            assert r.status==200 and 'codex' not in {x['recipe'] for x in doc['models']}
            sys.path.insert(0,'/usr/share/omarchy-local-ai')
            import agent_local as oa
            listing=oa.clean_listing(doc,'reactor.localhost')
            print('Omarchy recipes',len(listing['models']),flush=True)
            assert [r['recipe'] for r in listing['models']]==ids
        async def ask(model,stream,prompt,expected,tools=None,pair=False,messages=None):
            body=dict(model=model,messages=messages or [dict(role='user',content=prompt)],max_tokens=180,stream=stream)
            if tools:
                body.update(tools=tools,tool_choice='required')
            path=('/local-ai/'+model if pair else '')+CHAT
            headers=auth('pair' if pair else 'api')
            headers['X-Reactor-Local-Only']='1'
            async with s.post(URL+path,headers=headers,json=body) as r:
                if r.status!=200:
                    raise ValueError(f'{model}: {r.status} '+(await r.text())[:150])
                assert r.headers.get('X-Reactor-Local-Only')=='1'
                actual=r.headers['X-Reactor-Model']
                print('selected',actual,'reason',r.headers['X-Reactor-Reason'],'memory MiB',mem(),flush=True)
                assert actual==expected
                if not stream:
                    msg=(await r.json())['choices'][0]['message']
                    assert msg.get('tool_calls') or msg.get('content')
                    return msg
                done=False
                chunks=[]
                async for line in r.content:
                    if line.strip()==b'data: [DONE]':
                        done=True
                        break
                    if line.startswith(b'data:'):
                        for choice in json.loads(line[5:])['choices']:
                            delta=choice.get('delta',{})
                            if delta.get('content'):
                                chunks.append(delta['content'])
                assert done and chunks
                print('SSE',len(chunks),'text deltas + DONE',flush=True)
        print('before',mem(),flush=True)
        await ask('auto',True,'Write the numbers 1 to 5 in words.','llama-3.2-3b-igpu',pair=True)
        await ask('auto',True,'Write a simple Python function for adding two integers.','mistral-small-3.2-24b',pair=True)
        await ask('llama-3.2-3b-cpu',False,'Reply with one word.','llama-3.2-3b-cpu')
        await ask('gemma-4-4b',True,'Say hello.','gemma-4-4b')
        fn=[dict(type='function',function=dict(name='get_weather',description='Get city weather',
             parameters=dict(type='object',properties={'city':dict(type='string')},required=['city'])))]
        q='Use get_weather for Quito.'
        msg=await ask('auto',False,q,'mistral-small-3.2-24b',tools=fn,pair=True)
        call=msg['tool_calls'][0]
        assert call['function']['name']=='get_weather'
        print('tool request received',flush=True)
        turns=[dict(role='user',content=q),msg,dict(role='tool',tool_call_id=call['id'],content='Sunny 22 C')]
        await ask('auto',True,None,'mistral-small-3.2-24b',messages=turns,pair=True)
        print('live checks passed',flush=True)

asyncio.run(test())
