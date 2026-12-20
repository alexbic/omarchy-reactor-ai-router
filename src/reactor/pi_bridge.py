"""Use Pi's signed-in text providers without enabling an agent or its tools."""
import asyncio
from contextlib import asynccontextmanager, closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile

from .cloud import CloudError

# Providers offered by Omarchy through OpenCode. Values are Pi's provider
# and environment names, never executable commands or user-provided URLs.
BRIDGES = {
    'fireworks-ai': ('fireworks','FIREWORKS_API_KEY'),
    'deepseek': ('deepseek','DEEPSEEK_API_KEY'),
    'openrouter': ('openrouter','OPENROUTER_API_KEY'),
    'minimax': ('minimax','MINIMAX_API_KEY'),
    'zai': ('zai','ZAI_API_KEY'),
    'synthetic': ('synthetic','SYNTHETIC_API_KEY'),
}


def read_json(path, fallback):
    try:
        obj=json.loads(path.read_text())
        if isinstance(obj,type(fallback)):
            return obj
    except (OSError,ValueError,RecursionError):
        pass
    return fallback


def credential(integration):
    """Resolve only a configured inference key, never an OAuth or management token."""
    provider,variable=BRIDGES[integration]
    data=Path(os.getenv('XDG_DATA_HOME') or Path.home()/'.local/share')/'opencode'
    config=Path(os.getenv('XDG_CONFIG_HOME') or Path.home()/'.config')/'omarchy/agents'
    db=data/'opencode.db'
    if db.is_file():
        try:
            with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True,timeout=.2)) as conn:
                result=conn.execute('SELECT value FROM credential WHERE integration_id=? AND active=1 '
                                    'ORDER BY time_updated DESC LIMIT 1',(integration,)).fetchone()
            value=json.loads(result[0]) if result else {}
            if isinstance(value,dict) and value.get('type')=='key' and value.get('key'):
                return value['key']
        except (sqlite3.Error,ValueError,TypeError):
            pass
    old=read_json(data/'auth.json',{}).get(integration,{})
    if isinstance(old,dict) and old.get('type') in ('key','api') and old.get('key'):
        return old['key']
    settings=read_json(config/(provider+'.json'),{})
    return os.getenv(variable) or settings.get('apiKey') or settings.get('api_key')


def identity(value):
    # A different key must never silently inherit the previous grant.
    if not isinstance(value,str) or not value or value.startswith(('!', '$')):
        return None
    return hashlib.sha256(value.encode()).hexdigest()


def isolated_env(directory, integrations, model=None):
    env={k:os.environ[k] for k in ('PATH','LANG','XDG_RUNTIME_DIR') if k in os.environ}
    env.update(HOME=str(directory),PI_CODING_AGENT_DIR=str(directory))
    for integration in integrations:
        value=credential(integration)
        profile=identity(value)
        if model and (not profile or model.get('profile')!=profile):
            raise CloudError('profile')
        if not profile:
            continue
        provider,variable=BRIDGES[integration]
        if provider=='synthetic':
            # Pi has no built-in Synthetic catalog. Reuse only the cached IDs.
            cache=Path(os.getenv('XDG_CACHE_HOME') or Path.home()/'.cache')/'opencode/models.json'
            entries=read_json(cache,{}).get('synthetic',{}).get('models',{})
            models=[dict(id=k,contextWindow=m.get('limit',{}).get('context',8192))
                    for k,m in entries.items() if 'text' in m.get('modalities',{}).get('output',[])]
            if models:
                spec=dict(baseUrl='https://api.synthetic.new/openai/v1',api='openai-completions',
                          apiKey=variable,models=models)
                (directory/'models.json').write_text(json.dumps(dict(providers={provider:spec})))
        env[variable]=value
    return env


@asynccontextmanager
async def session(integrations=(), model=None):
    with tempfile.TemporaryDirectory(prefix='reactor-provider-') as directory:
        args=['pi','--offline','--mode','rpc','--no-session','--no-tools','--no-extensions',
              '--no-approve','--no-skills','--no-context-files','--no-mcp','--no-prompt-templates',
              '--system-prompt','Answer the chat in the supplied JSON array. No tools or file access.']
        env=await asyncio.to_thread(isolated_env,Path(directory),integrations,model) if integrations else None
        if model:
            args+=['--provider',model['provider'],'--model',model['upstream']]
        proc=await asyncio.create_subprocess_exec(*args,env=env,cwd=directory,
            stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL,
            limit=16*1024*1024)
        try:
            yield proc
        finally:
            proc.stdin.close()
            if proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(),2)
                except TimeoutError:
                    proc.kill()
                    await proc.wait()


async def receive(proc):
    line=await proc.stdout.readline()
    if not line:
        raise CloudError('offline')
    return json.loads(line)


async def rpc(proc,command,**params):
    proc.stdin.write(json.dumps(dict(type=command,**params)).encode()+b'\n')
    await proc.stdin.drain()
    while True:
        event=await receive(proc)
        if event.get('command')==command:
            if not event.get('success'):
                raise CloudError('provider')
            return event.get('data',{})


async def listing(integrations=()):
    try:
        async with asyncio.timeout(9),session(integrations) as proc:
            return (await rpc(proc,'get_available_models'))['models']
    except (CloudError,OSError,ValueError,TimeoutError,KeyError):
        return []


async def answer(row,messages):
    integration=row.get('integration')
    async with session([integration] if integration else (),row) as proc:
        actual=(await rpc(proc,'get_state')).get('model') or {}
        if actual.get('provider')!=row['provider'] or actual.get('id')!=row['upstream']:
            raise CloudError('profile')
        await rpc(proc,'prompt',message=json.dumps(messages,ensure_ascii=False))
        sent=False
        while True:
            event=await receive(proc)
            delta=event.get('assistantMessageEvent',{})
            if event.get('type')=='message_update' and delta.get('type')=='text_delta':
                sent=True
                yield delta['delta']
            if event.get('type')=='message_end' and event.get('message',{}).get('role')=='assistant':
                msg=event['message']
                if msg.get('stopReason') not in ('stop','length'):
                    raise CloudError('provider')
                if not sent:
                    text=''.join(c['text'] for c in msg.get('content',[]) if c.get('type')=='text')
                    if not text:
                        raise CloudError('provider')
                    yield text
                return
