"""Discover and run the owner's installed Claude Code CLI via Omarchy."""
import asyncio
from contextlib import asynccontextmanager
import hashlib
import json
import os
import tempfile

from .cloud import CloudError, classify
from .native import valid_id


def catalog(info):
    account=info.get('account') or {}
    if (not isinstance(account,dict) or account.get('apiProvider')!='firstParty'
            or not account.get('email') or not account.get('subscriptionType')):
        raise CloudError('login')
    # A switch of the selected subscription must not redirect an old grant.
    identity=[account['email'],info.get('stored_login_organization_uuid') or account.get('organization')]
    profile=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
    models={}
    for entry in info.get('models') or []:
        if not isinstance(entry,dict):
            continue
        model=entry.get('resolvedModel')
        if not valid_id(model) or not model.startswith('claude-'):
            continue
        window=entry.get('contextWindow')
        # Older CLIs omit context size. Advertise a conservative router limit.
        models[model]=window if type(window)==int and window>=512 else 32768
    return profile,models


async def send(proc,event):
    proc.stdin.write(json.dumps(event,ensure_ascii=False).encode()+b'\n')
    await proc.stdin.drain()


async def receive(proc):
    line=await proc.stdout.readline()
    if not line:
        raise CloudError('offline')
    event=json.loads(line)
    if not isinstance(event,dict) or event.get('type')=='control_request':
        raise CloudError('unsupported')
    return event


@asynccontextmanager
async def session(model=None):
    env={k:os.environ[k] for k in ('HOME','USER','PATH','LANG','XDG_RUNTIME_DIR',
         'XDG_STATE_HOME','DBUS_SESSION_BUS_ADDRESS') if k in os.environ}
    env.update(CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1',CLAUDE_CODE_DISABLE_AUTO_MEMORY='1')
    args=['omarchy-agent-account-exec','claude','-p','--safe-mode','--setting-sources','',
          '--settings','{"disableAllHooks":true,"autoMemoryEnabled":false}',
          '--strict-mcp-config','--tools','','--disable-slash-commands','--no-chrome',
          '--permission-mode','dontAsk','--max-turns','1','--no-session-persistence',
          '--input-format','stream-json','--output-format','stream-json','--verbose',
          '--include-partial-messages','--system-prompt-snapshot','off',
          '--system-prompt','Answer the supplied chat. Return only the assistant reply. No tools, files or actions.']
    if model:
        args+=['--model',model]
    with tempfile.TemporaryDirectory(prefix='reactor-claude-',dir='/tmp') as cwd:
        proc=await asyncio.create_subprocess_exec(*args,cwd=cwd,env=env,limit=8*1024*1024,
            stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
        try:
            async with asyncio.timeout(9):
                await send(proc,dict(type='control_request',request_id='catalog',request=dict(subtype='initialize')))
                while True:
                    event=await receive(proc)
                    if event.get('type')!='control_response':
                        continue
                    response=event.get('response') or {}
                    if response.get('request_id')!='catalog' or response.get('subtype')!='success':
                        raise CloudError('provider')
                    profile,models=catalog(response['response'])
                    break
            yield proc,profile,models
        finally:
            proc.stdin.close()
            if proc.returncode is None:
                try:
                    await asyncio.wait_for(proc.wait(),1)
                except TimeoutError:
                    proc.kill()
                    await proc.wait()


async def listing():
    try:
        async with session() as (_,profile,models):
            return profile,models
    except (CloudError,OSError,TimeoutError,ValueError,KeyError,TypeError,AttributeError):
        return None,{}


async def answer(row,messages):
    model=row['upstream']
    async with session(model) as (proc,profile,models):
        if profile!=row['profile'] or model not in models:
            raise CloudError('profile')
        prompt=(messages[0]['content'] if len(messages)==1 and messages[0]['role']=='user'
                else json.dumps(messages,ensure_ascii=False))
        await send(proc,dict(type='user',message=dict(role='user',content=prompt)))
        sent=False
        while True:
            event=await receive(proc)
            kind=event.get('type')
            if kind=='system' and event.get('subtype')=='init' and event.get('model')!=model:
                raise CloudError('profile')
            if kind=='stream_event':
                delta=event['event'].get('delta') or {}
                if delta.get('type')=='text_delta' and delta.get('text'):
                    sent=True
                    yield delta['text']
            if kind=='result':
                if event.get('is_error') or event.get('subtype')!='success':
                    raise CloudError(classify(event.get('result') or event.get('errors')))
                if not sent:
                    if not event.get('result'):
                        raise CloudError('provider')
                    yield event['result']
                return
