"""Apply a confirmed set of changes to the local library in one pool restart."""
import json

from .native import atomic, omarchy_rows, valid_id
from .routing import Rejected


def parse_batch(value):
    spec=json.loads(value)
    if not isinstance(spec,dict) or spec.get('op') not in (
            'enable','disable','delete','cloud-on','cloud-off','download'):
        raise Rejected('invalid_action')
    ids=spec.get('ids')
    erase=spec.get('erase',[])
    if (not isinstance(ids,list) or not 1<=len(ids)<=64 or not isinstance(erase,list)
            or not all(valid_id(k) for k in ids+erase) or len(ids)!=len(set(ids))
            or not set(erase).issubset(ids) or (erase and spec['op']!='delete')):
        raise Rejected('invalid_source')
    return spec['op'],ids,set(erase)


async def local_batch(router,op,names,erase):
    lib=router.library
    sources=router.sources
    base=router.previous_rows
    linked=dict(lib.saved)
    local=set(sources.local)
    disabled=set(lib.disabled)
    detached=set(lib.detached)
    staged=[]
    released=[]
    files=[]
    offers=router.local_offers
    fixed={r['id'] for r in router.pool.config.get('models',[])} | set(router.media.rows)
    omarchy=omarchy_rows()
    for name in names:
        row=offers.get(name)
        if not row or (op!='delete' and row['added']==(op=='enable')):
            raise Rejected('refresh_sources',409)
        if op=='delete':
            # Deletion always means an explicitly confirmed Reactor download.
            # Validate the whole selection before changing any profiles or files.
            if (name not in erase or name in fixed or name in local or router.pool.omarchy
                    or not row.get('downloaded') or row.get('missing')
                    or not router.downloads.owns(row['path'])):
                raise Rejected('changed_weights',409)
            files.append(row['path'])
        if op=='disable':
            disabled.add(name)
            continue
        disabled.discard(name)
        if op=='enable':
            if row.get('missing'):
                raise Rejected('model_unavailable',409)
            if name in fixed or name in lib.saved or router.pool.omarchy:
                detached.discard(name)
                if name not in base:
                    raise Rejected('model_unavailable',409)
            elif name in lib.candidates:
                linked[name]=dict(lib.candidates[name])
                staged.append(linked[name])
            elif name in omarchy and name not in base:
                local.add(name)
            else:
                raise Rejected('refresh_sources',409)
        elif name in linked:
            released.append(linked.pop(name))
    if op=='enable' and len(base)+len(staged)+len(local)+len(sources.cloud)>64:
        raise Rejected('catalog_full')
    rebuild=bool(staged or released or (detached!=lib.detached and not router.pool.omarchy))
    previous_aliases=dict(lib.config.get('aliases',{}))
    previous_detached=lib.detached
    previous_local=sources.local
    stopped=False
    try:
        for model in staged:
            lib.stage(model)
        lib.detached=detached
        if rebuild:
            router.warm.clear()
            await router.pool.stop()
            stopped=True
            if detached!=previous_detached:
                lib.prepare()
            await router.pool.start(router.session,linked)
            if any(m['id'] not in router.pool.available() for m in staged):
                raise Rejected('model_unavailable',409)
        if local!=previous_local:
            atomic(sources.path,json.dumps(sorted(local))+'\n')
        lib.save(lib.workdir,linked,disabled)
        sources.local=local
    except BaseException:
        lib.detached=previous_detached
        lib.config['aliases']=previous_aliases
        if stopped:
            await router.pool.stop()
            await router.pool.start(router.session,lib.saved)
        for model in staged:
            lib.release(model)
        if local!=previous_local:
            atomic(sources.path,json.dumps(sorted(previous_local))+'\n')
        raise
    if op!='enable' and router.selected in names:
        router.selected='auto'
        atomic(lib.path.parent/'selection','auto\n')
    if detached!=previous_detached and not router.pool.omarchy:
        lib.release_aliases(previous_aliases)
    for model in released:
        lib.release(model)
    for file in files:
        router.downloads.erase(file)
    router.local_offers={}
