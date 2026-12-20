"""Discover installed Omarchy models and signed-in providers on demand."""
import asyncio
import hashlib
import json
import re

from . import claude_bridge, cloud, pi_bridge
from .agents import AgentLine
from .native import OM_STATE, RESERVED, atomic, omarchy_rows, valid_id
from .routing import Rejected


def identifier(provider,upstream):
    raw=provider+'-'+upstream
    if valid_id(raw):
        return raw
    stem=re.sub('[^a-z0-9]+','-',raw.lower())[:65].strip('-')
    return stem+'-'+hashlib.sha256(raw.encode()).hexdigest()[:10]


def remote(provider,model,ctx,adapter,**extra):
    if not all(isinstance(s,str) and re.fullmatch(r'[a-zA-Z0-9~][a-zA-Z0-9._:/~+-]{0,191}',s)
               for s in (provider,model)) or provider.lower() in ('reactor','omarchy-local'):
        return None
    if type(ctx)!=int or ctx<512:
        return None
    return dict(id=identifier(provider,model),provider=provider,upstream=model,
                ctx=min(ctx,1048576),role='cloud',adapter=adapter,tools=False,manual=True,**extra)


def local_offers():
    rows=omarchy_rows()
    for row in rows.values():
        row.update(provider='Omarchy',upstream=row['id'],manual=True)
    for recipe in pi_bridge.read_json(OM_STATE/'list.json',[]):
        if not isinstance(recipe,dict) or recipe.get('kind')!='text' or not recipe.get('available'):
            continue
        name=recipe.get('id')
        if not valid_id(name) or name in RESERVED:
            continue
        if name not in rows and not recipe.get('installed'):
            rows[name]=dict(id=name,role='omarchy',provider='Omarchy',upstream=name,
                            ctx=recipe.get('context') or 0,install=True)
    return rows


async def codex_offers():
    try:
        home=await cloud.account_home()
    except (cloud.CloudError,OSError,TimeoutError):
        return []
    rows=[]
    for m in pi_bridge.read_json(home/'models_cache.json',{}).get('models',[]):
        if not isinstance(m,dict) or m.get('visibility')!='list':
            continue
        row=remote('codex',m.get('slug'),m.get('context_window'),'codex',home=home)
        if row:
            rows.append(row)
    return rows


async def claude_offers():
    profile,models=await claude_bridge.listing()
    rows=[]
    for model,window in models.items():
        row=remote('claude',model,window,'claude',profile=profile)
        if row:
            # Claude Code already returns stable, provider-prefixed model IDs.
            row['id']=model
            rows.append(row)
    return rows


async def pi_offers(bridges=None):
    rows=[]
    profiles={}
    for key in (bridges or {}).values():
        profiles[key]=pi_bridge.identity(await asyncio.to_thread(pi_bridge.credential,key))
    for m in await pi_bridge.listing(tuple(bridges.values()) if bridges else ()):
        if not isinstance(m,dict) or m.get('type') not in (None,'chat'):
            continue
        if 'text' not in (m.get('input') or []) or m.get('output') not in (None,['text'],'text'):
            continue
        provider=m.get('provider')
        if not isinstance(provider,str) or provider in ('codex','claude'):
            continue
        integration=bridges.get(provider) if bridges else None
        if bridges and not profiles.get(integration):
            continue
        if not bridges and any(provider==p for p,_ in pi_bridge.BRIDGES.values()):
            continue  # Omarchy credentials take precedence over independent Pi accounts.
        row=remote(provider,m.get('id'),m.get('contextWindow'),'pi',integration=integration,profile=profiles.get(integration))
        if row:
            rows.append(row)
    return rows


async def discover(agents):
    offers=local_offers()
    calls=[]
    for provider,load in [('codex',codex_offers),('claude',claude_offers)]:
        if agents.connected(provider):
            calls.append(load())
    bridges={provider:key for key,(provider,_) in pi_bridge.BRIDGES.items() if agents.connected(provider)}
    if bridges:
        calls.append(pi_offers(bridges))
    calls.append(pi_offers())
    # Recheck after asynchronous discovery, including providers returned by Pi.
    connected={}
    for rows in await asyncio.gather(*calls):
        for row in rows:
            provider=row['provider']
            if provider not in connected:
                connected[provider]=agents.connected(provider)
            if connected[provider]:
                offers.setdefault(row['id'],row)
    return offers


def cloud_choice(row):
    # Persist the choice, never a live adapter, credentials or an account path.
    identity=[row['adapter'],str(row.get('home','')),row.get('profile'),row.get('integration')]
    digest=hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    return dict(provider=row['provider'],upstream=row['upstream'],identity=digest)


class Sources:
    def __init__(self,path,agents=None):
        self.agents=agents or AgentLine()
        self.path=path
        self.local=set()
        self.cloud={}  # Live grants exist only in this process.
        self.cloud_path=path.with_name('cloud-models.json')
        self.saved_cloud={}
        self.preferred=None
        self.revision=0
        self.offers={}

    def load(self):
        if self.path.exists():
            names=json.loads(self.path.read_text())
            if not isinstance(names,list) or not all(valid_id(k) and k not in RESERVED for k in names):
                raise ValueError('Invalid local sources')
            self.local=set(names)

        if self.cloud_path.exists():
            doc=json.loads(self.cloud_path.read_text())
            choices=doc['models']
            if not isinstance(choices,dict) or len(choices)>64:
                raise ValueError('Invalid cloud choices')
            for name,item in choices.items():
                if (not valid_id(name) or name in RESERVED or not isinstance(item,dict) or
                        not remote(item.get('provider'),item.get('upstream'),512,'saved') or
                        not re.fullmatch('[0-9a-f]{64}',item.get('identity',''))):
                    raise ValueError('Invalid cloud choice')
            self.saved_cloud=choices
            self.preferred=doc.get('preferred') if doc.get('preferred') in choices else None

    def save_cloud(self,choices,preferred):
        doc=dict(models=choices,preferred=preferred)
        atomic(self.cloud_path,json.dumps(doc)+'\n')
        self.saved_cloud=choices
        self.preferred=preferred
        self.revision+=1

    def select(self,name):
        preferred=name if name in self.cloud else None
        if preferred!=self.preferred:
            self.save_cloud(self.saved_cloud,preferred)

    def pause(self,name=''):
        if name:
            if name not in self.cloud:
                raise Rejected('refresh_sources',409)
            del self.cloud[name]
        else:
            self.cloud.clear()
        self.revision+=1

    async def resume(self,name,base):
        # Resolve every saved ID again through Omarchy Agents. One unavailable
        # account must not prevent the other providers from resuming.
        pending=self.saved_cloud.keys()-self.cloud.keys()
        if name:
            pending.intersection_update([name])
        if not pending:
            raise Rejected('refresh_sources',409)
        revision=self.revision
        fresh=await discover(self.agents)
        if revision!=self.revision:
            raise Rejected('refresh_sources',409)
        ready={k:r for k,r in fresh.items() if k in pending and k not in base and
               r['role']=='cloud' and cloud_choice(r)==self.saved_cloud[k]}
        if not ready:
            raise Rejected('profile_changed',409)
        if len(base)+len(self.local)+len(self.cloud)+len(ready)>64:
            raise Rejected('catalog_full')
        self.cloud.update(ready)
        self.revision+=1

    def rows(self,base,owner):
        rows=dict(base)
        if self.local:
            for name,row in omarchy_rows().items():
                if name in self.local:
                    rows.setdefault(name,dict(row,manual=True))
        if owner:
            providers={r['provider'] for r in self.cloud.values()}
            connected={p for p in providers if self.agents.connected(p)}
            for name,row in self.cloud.items():
                if row['provider'] in connected:
                    rows.setdefault(name,row)
        return rows

    async def listing(self,base):
        offers=await discover(self.agents)
        for name in self.local:
            offers.setdefault(name,dict(id=name,provider='Omarchy',upstream=name,role='omarchy',ctx=0))
        self.offers={k:v for k,v in offers.items() if k not in base}
        result=[]
        for k,r in self.offers.items():
            saved=self.saved_cloud.get(k)
            result.append(dict(id=k,provider=r['provider'],model=r['upstream'],ctx=r['ctx'],
                external=r['role']=='cloud',install=r.get('install',False),
                added=k in self.local or k in self.cloud,
                paused=bool(saved) and k not in self.cloud,
                changed=bool(saved) and saved!=cloud_choice(r)))
        for k,saved in self.saved_cloud.items():
            if k not in self.offers and k not in base:
                result.append(dict(id=k,provider=saved['provider'],model=saved['upstream'],ctx=0,
                    external=True,install=False,added=k in self.cloud,paused=k not in self.cloud,
                    unavailable=True))
        return result

    async def toggle_cloud(self,names,enable,base):
        if not enable:
            if not names.issubset(self.cloud):
                raise Rejected('refresh_sources',409)
            for name in names:
                self.pause(name)
            return
        revision=self.revision
        if names.intersection(self.cloud) or names.intersection(base):
            raise Rejected('refresh_sources',409)
        listed={name:self.offers.get(name) for name in names}
        current=await discover(self.agents)
        if revision!=self.revision:
            raise Rejected('refresh_sources',409)
        ready={}
        for name,old in listed.items():
            row=current.get(name)
            if not old or not row or row['role']!='cloud' or cloud_choice(old)!=cloud_choice(row):
                raise Rejected('profile_changed',409)
            ready[name]=row
        choices={**self.saved_cloud,**{k:cloud_choice(r) for k,r in ready.items()}}
        if len(choices)>64 or len(base)+len(self.local)+len(self.cloud)+len(ready)>64:
            raise Rejected('catalog_full')
        self.save_cloud(choices,self.preferred)
        self.cloud.update(ready)

    async def change(self,action,name,base):
        revision=self.revision
        if not valid_id(name) or name in RESERVED or name in base:
            raise Rejected('invalid_source')
        if action=='source-remove':
            if name in self.saved_cloud:
                choices=dict(self.saved_cloud)
                del choices[name]
                self.save_cloud(choices,None if name==self.preferred else self.preferred)
                self.cloud.pop(name,None)
                return
            if name not in self.local:
                raise Rejected('unknown_source')
            new=self.local-{name}
        else:
            row=self.offers.get(name)
            if not row or row.get('install') or name in self.cloud or name in self.local:
                raise Rejected('refresh_sources',409)
            if len(base)+len(self.cloud)+len(self.local)>=64:
                raise Rejected('catalog_full')
            if row['role']=='cloud':
                if action!='source-allow':
                    raise Rejected('permission_required',403)
                if row['adapter']=='codex' and row['home']!=await cloud.account_home():
                    raise Rejected('profile_changed',409)
                if row.get('integration'):
                    value=await asyncio.to_thread(pi_bridge.credential,row['integration'])
                    if not row.get('profile') or pi_bridge.identity(value)!=row['profile']:
                        raise Rejected('profile_changed',409)
                if row['adapter']=='claude':
                    profile,models=await claude_bridge.listing()
                    if profile!=row['profile'] or row['upstream'] not in models:
                        raise Rejected('profile_changed',409)
                if not self.agents.connected(row['provider']):
                    raise Rejected('profile_changed',409)
                if revision!=self.revision:
                    raise Rejected('refresh_sources',409)
                if name not in self.saved_cloud and len(self.saved_cloud)>=64:
                    raise Rejected('catalog_full')
                self.save_cloud({**self.saved_cloud,name:cloud_choice(row)},self.preferred)
                self.cloud[name]=row
                return
            if action!='source-add' or name not in omarchy_rows():
                raise Rejected('local_unavailable')
            new=self.local|{name}
        atomic(self.path,json.dumps(sorted(new))+'\n')
        self.local=new
