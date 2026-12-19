"""Text-only adapter for the selected Omarchy Codex account. No OAuth copies."""
import asyncio
import json
import os
from pathlib import Path
import re
import tempfile
import tomllib

from .native import run


class CloudError(RuntimeError):
    pass


def classify(err):
    value = str(err).lower()
    if '429' in value or 'quota' in value or 'usage limit' in value:
        return 'limit'
    if '401' in value or 'login' in value or 'auth' in value:
        return 'login'
    return 'provider'


async def account_home():
    code, raw = await run('omarchy-agent-account-home','codex')
    if code:
        raise CloudError('login')
    return Path(raw.strip() or Path.home()/'.codex').resolve()


async def answer(messages, *, check_only=False, expected_home=None, model=None):
    home = await account_home()
    if expected_home is not None and home!=expected_home:
        raise CloudError('profile')
    cfg = home/'config.toml'
    settings = tomllib.loads(cfg.read_text()) if cfg.exists() else {}
    if settings.get('hooks'):
        raise CloudError('hooks')
    args = ['omarchy-agent-account-exec','codex','app-server','--stdio']
    for flag in ['apps','plugins','shell_tool','multi_agent','in_app_browser','remote_plugin']:
        args.extend(['--disable',flag])
    for field in ['project_doc_max_bytes=0','web_search="disabled"','model_provider="openai"',
                  'history.persistence="none"','features.hooks=false','features.memories=false']:
        args.extend(['-c',field])
    for server in settings.get('mcp_servers',{}):
        if not re.fullmatch(r'[\w-]+',server):
            raise CloudError('config')
        args.extend(['-c','mcp_servers.'+server+'.enabled=false'])
    env = {k:v for k,v in os.environ.items() if k in
           ('HOME','USER','PATH','LANG','XDG_RUNTIME_DIR','XDG_STATE_HOME','DBUS_SESSION_BUS_ADDRESS')}
    env['CODEX_HOME'] = str(home)
    with tempfile.TemporaryDirectory(prefix='reactor-chat-',dir='/tmp') as cwd:
        proc = await asyncio.create_subprocess_exec(*args,stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL,limit=8*1024*1024,
            cwd=cwd,env=env)
        async def send(obj):
            proc.stdin.write(json.dumps(obj).encode()+b'\n')
            await proc.stdin.drain()

        async def receive():
            raw = await proc.stdout.readline()
            if not raw:
                raise CloudError('offline')
            event = json.loads(raw)
            if 'id' in event and 'method' in event:
                await send(dict(id=event['id'],error=dict(code=-32601,message='Unavailable')))
                raise CloudError('unsupported')
            if 'error' in event:
                raise CloudError(classify(event['error']))
            return event

        async def rpc(i, method, params):
            await send(dict(id=i,method=method,params=params))
            while True:
                event = await receive()
                if event.get('id')==i:
                    return event['result']

        try:
            await rpc(1,'initialize',dict(clientInfo=dict(name='reactor',version='0.1.0'),
                                         capabilities=dict(experimentalApi=True)))
            await send(dict(method='initialized'))
            identity = await rpc(2,'account/read',dict(refreshToken=False))
            if (identity.get('account') or {}).get('type')!='chatgpt':
                raise CloudError('login')
            if check_only:
                yield 'connected'
                return
            info = await rpc(3,'thread/start',dict(cwd=cwd,ephemeral=True,approvalPolicy='never',
                **({'model':model} if model else {}),modelProvider='openai',sandbox='read-only',environments=[],dynamicTools=[],
                selectedCapabilityRoots=[],useSearchMcp=False,
                baseInstructions='Answer the chat messages in the supplied JSON array. Return only the assistant reply. No tools, files, web or actions are available.'))
            if model and info.get('model')!=model:
                raise CloudError('profile')
            thread = info['thread']['id']
            prompt = messages[0]['content'] if len(messages)==1 and messages[0]['role']=='user' else json.dumps(messages,ensure_ascii=False)
            await rpc(4,'turn/start',dict(threadId=thread,environments=[],
                input=[dict(type='text',text=prompt,text_elements=[])]))
            sent = False
            while True:
                event = await receive()
                params = event.get('params') or {}
                method = event.get('method')
                if params.get('threadId')!=thread:
                    continue
                if method=='item/agentMessage/delta' and params.get('delta'):
                    sent = True
                    yield params['delta']
                elif method=='turn/completed':
                    if params['turn']['status']!='completed' or not sent:
                        raise CloudError(classify(params['turn'].get('error')))
                    return
        finally:
            proc.stdin.close()
            if proc.returncode is None:
                try:
                    await asyncio.wait_for(proc.wait(),2)
                except TimeoutError:
                    proc.kill()
                    await proc.wait()
