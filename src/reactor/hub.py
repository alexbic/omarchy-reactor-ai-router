"""Explicit public Hugging Face searches. No credentials, prompts or local paths."""
import asyncio
from datetime import datetime
import hashlib
import json
import re

import aiohttp

from .routing import Rejected

API = 'https://huggingface.co/api/models'
REPO = re.compile(r'[A-Za-z0-9][\w.-]{0,63}/[A-Za-z0-9][\w.+-]{0,111}', re.ASCII)
PART = re.compile(r'[A-Za-z0-9][\w.+-]{0,190}', re.ASCII)
PAGE = 6
MAX_REPOS = 100
MAX_FILES = 256
SORTS = ('downloads', 'likes', 'trendingScore', 'lastModified')
TASKS = ('', 'text-generation', 'conversational', 'code', 'math', 'translation')
CAPABILITIES = ('', 'image-text-to-text', 'reasoning', 'tool-calling', 'multimodal', 'abliterated')


def valid_file(path):
    parts = path.split('/')
    return (len(parts) <= 6 and len(path) <= 480 and all(PART.fullmatch(p) for p in parts)
            and parts[-1].endswith('.gguf') and len(parts[-1]) > 5
            and not re.search(r'mmproj|imatrix|(?:^|[-_.])(?:clip|lora|adapter|mtp|dflash|draft)(?:[-_.]|$)|-\d+-of-\d+', path, re.I))


async def get(session, suffix, params):
    timeout = aiohttp.ClientTimeout(total=7, sock_connect=5)
    async with session.get(API + suffix, params=params, timeout=timeout, allow_redirects=False) as res:
        if res.status == 429:
            raise Rejected('hub_limit')
        if res.status in (401,403,404):
            raise Rejected('hub_private')
        if res.status != 200:
            raise Rejected('hub_error')
        body = bytearray()
        async for chunk in res.content.iter_chunked(65536):
            body.extend(chunk)
            if len(body) > 4*1024*1024:
                raise Rejected('hub_error')
        return json.loads(body)


def repository(row):
    if not isinstance(row,dict) or row.get('private') or row.get('gated'):
        return None
    name = row.get('id')
    if not isinstance(name,str) or not REPO.fullmatch(name):
        return None
    def count(key):
        n = row.get(key)
        return n if type(n) is int and 0 <= n < 2**53 else 0
    tags = row.get('tags')
    tags = {t.lower() for t in tags[:512] if isinstance(t,str)} if isinstance(tags,list) else set()
    return dict(repo=name, downloads=count('downloads'), likes=count('likes'),
                tags=[t for t in TASKS + CAPABILITIES if t and t in tags])


def creation_day(value):
    """Keep the Hub repository's UTC calendar day, independent of the client's time zone."""
    if not isinstance(value, str) or not re.fullmatch(
            r'20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z', value):
        return None
    try:
        return datetime.fromisoformat(value).date().isoformat()
    except ValueError:
        return None


def files(doc, repo):
    if not repository(doc) or doc['id'].lower() != repo.lower():
        raise Rejected('hub_private')
    repo = doc['id']
    created = creation_day(doc.get('createdAt'))
    revision = doc.get('sha')
    if not isinstance(revision,str) or not re.fullmatch('[a-f0-9]{40}',revision):
        raise Rejected('hub_error')
    rows = {}
    siblings = doc.get('siblings')
    if not isinstance(siblings,list):
        raise Rejected('hub_error')
    for f in siblings:
        if not isinstance(f,dict):
            continue
        path, size, lfs = f.get('rfilename'), f.get('size'), f.get('lfs')
        if (not isinstance(path,str) or not valid_file(path) or not isinstance(lfs,dict)
                or type(size) is not int or not 0 < size <= 2**42 or lfs.get('size') != size):
            continue
        sha = lfs.get('sha256')
        if not isinstance(sha,str) or not re.fullmatch('[a-f0-9]{64}',sha):
            continue
        key = 'hf-' + hashlib.sha256(f'{repo}/{revision}/{path}/{sha}'.encode()).hexdigest()[:32]
        rows[key] = dict(repo=repo, family=repo, createdOn=created, revision=revision, remote=path,
                         file=path.split('/')[-1], size=size, sha256=sha)
        if len(rows) == MAX_FILES:
            break
    return dict(sorted(rows.items(),key=lambda item:item[1]['size']))


QUANT = re.compile(r'(?:(?:u?iq|tq|q)\d(?:[_-][a-z0-9]+)*|bf16|f16|f32|mxfp4|nvfp4)', re.I)


def compact(text):
    return re.sub(r'[-_.+ ]','',text.lower())


def parameters(value):
    spec = json.loads(value)
    if not isinstance(spec,dict):
        raise Rejected('hub_query')
    query, task = spec.get('query',''), spec.get('task','')
    capability = spec.get('capability','')
    sort, page = spec.get('sort','downloads'), spec.get('page',0)
    if (task not in TASKS or capability not in CAPABILITIES or sort not in SORTS or type(page) is not int or not 0 <= page * PAGE < MAX_REPOS
            or not isinstance(query,str) or len(query) > 220 or (query and not query.isprintable())):
        raise Rejected('hub_query')
    q = query.strip().removeprefix('https://huggingface.co/').rstrip('/')
    if '/' in q or query.strip().startswith('https://huggingface.co/'):
        if not REPO.fullmatch(q) or page:
            raise Rejected('hub_query')
        return q, [], [], 0
    if not re.fullmatch(r'[\w .+-]*',q):
        raise Rejected('hub_query')
    words = q.lower().split()
    # A quantization is usually present only in the GGUF filename.
    words.sort(key=lambda word: bool(QUANT.fullmatch(word)))
    args = [('filter','gguf'), ('limit',str(MAX_REPOS)), ('sort',sort), ('direction','-1')]
    for tag in (task,capability):
        if tag:
            args.append(('filter',tag))
    if words and not QUANT.fullmatch(words[0]):
        args.append(('search',words.pop(0)))
    return '', args, words, page


async def search(session, value):
    direct, args, words, page = parameters(value)
    if direct:
        repos = [dict(repo=direct)]
    else:
        data = await get(session,'',args)
        if not isinstance(data,list):
            raise Rejected('hub_error')
        terms = [compact(w) for w in words if not QUANT.fullmatch(w)]
        def matches(rows):
            for row in rows[:MAX_REPOS]:
                info = repository(row)
                if not info:
                    continue
                name = compact(info['repo']+' '+' '.join(info['tags']))
                if all(w in name for w in terms):
                    yield info
        repos = list(matches(data))
        # A split name may fall outside the top 100 for the first word alone.
        if not repos and terms and args[-1][0]=='search':
            together=compact(args[-1][1])+terms[0]
            if together:
                joined=await get(session,'',args[:-1]+[('search',together)])
                if not isinstance(joined,list):
                    raise Rejected('hub_error')
                repos=list(matches(joined))
    quant = [compact(w) for w in words if QUANT.fullmatch(w)]
    start = page * PAGE
    targets = repos[start:start+PAGE]
    async def detail(info):
        doc = await get(session,'/'+info['repo'],{'blobs':'true'})
        return repository(doc), files(doc,info['repo'])
    results = await asyncio.gather(*(detail(r) for r in targets),return_exceptions=True)
    items, stats, errors = {}, {}, []
    for result in results:
        if isinstance(result,Exception):
            errors.append(result)
            continue
        info, variants = result
        stats[info['repo'].lower()] = info
        items.update((k,v) for k,v in variants.items()
                     if all(q in compact(v['file']) for q in quant))
    if errors and len(errors)==len(targets):
        raise errors[0]
    return items, stats, start+PAGE<len(repos), len(errors)
