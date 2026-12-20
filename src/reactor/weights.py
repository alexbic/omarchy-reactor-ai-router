"""Pinned GGUF downloads. Only files created here can be erased by Reactor."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import time

import aiohttp

from . import hub
from .native import atomic
from .routing import Rejected
from .storage import directory, metadata, read


def catalog():
    rows = json.loads(Path(__file__).with_name('open_weights.json').read_bytes())
    return {'weight-'+r['sha256'][:16]: r for r in rows}


def stamp(path):
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or path.parent.resolve() != path.parent:
        return None
    return [st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns]


class Downloads:
    def __init__(self, registry):
        self.registry = registry
        self.files = read(registry)
        self.catalog = catalog()
        self.remote = {}
        self.searching = False
        self.task = None
        self.status = {}

    def owns(self, file):
        saved = self.files.get(file)
        if not saved:
            return False
        try:
            return stamp(Path(file)) == saved
        except (OSError, RuntimeError):
            return False

    def erase(self, file):
        if not self.owns(file):
            raise Rejected('changed_weights',409)
        Path(file).unlink()
        del self.files[file]
        atomic(self.registry,json.dumps(self.files))

    async def search(self, value, session, folder, models):
        if self.searching:
            return dict(error='hub_busy')
        self.searching = True
        try:
            items, stats, more, skipped = await hub.search(session,value)
        except Rejected as exc:
            return dict(error=exc.code)
        except (ValueError, RecursionError, OSError, aiohttp.ClientError, TimeoutError):
            return dict(error='hub_error')
        finally:
            self.searching = False
        # Only immutable server-side descriptors can be selected for a download.
        for key, row in items.items():
            self.remote.pop(key,None)
            self.remote[key] = row
        # Keep every variant across all pages of one search.
        while len(self.remote) > hub.MAX_REPOS * hub.MAX_FILES:
            del self.remote[next(iter(self.remote))]
        rows = list(self.offers(folder,models,items))
        for row in rows:
            row['stats'] = stats[row['repo'].lower()]
        return dict(offers=rows,more=more,skipped=skipped)

    def selected(self, ids):
        items = {}
        for key in ids:
            row = self.catalog.get(key) or self.remote.get(key)
            if not row:
                raise Rejected('unknown_source')
            items[key] = row
        return items

    def offers(self, folder, models, items=None):
        existing = {(Path(r['path']).name.lower(),r['size']) for r in models if r.get('path') and not r.get('missing')}
        for key,item in (self.catalog if items is None else items).items():
            path = Path(folder)/item['file']
            present = (path.name.lower(),item['size']) in existing
            yield dict(id=key,provider=item['family'],model=path.stem,repo=item['repo'],
                       external=False,weight=True,added=present,install=False,ctx=0,
                       createdOn=item.get('createdOn'),size=item['size'],unavailable=not present and os.path.lexists(path))

    def start(self, ids, folder, session, publish):
        if self.task and not self.task.done():
            raise Rejected('busy',409)
        if directory(folder)!=Path(folder) or not os.access(folder,os.W_OK):
            raise Rejected('invalid_directory')
        items = list(self.selected(ids).values())
        if len({row['file'] for row in items}) != len(items):
            raise Rejected('name_in_use',409)
        if any(os.path.lexists(Path(folder)/r['file']) for r in items):
            raise Rejected('name_in_use',409)
        total = sum(r['size'] for r in items)
        if shutil.disk_usage(folder).free < total:
            raise Rejected('no_space',409)
        self.status = dict(state='running',total=total,received=0,count=len(items),done=0,file=items[0]['file'])
        self.task = asyncio.create_task(self.run(items,Path(folder),session,publish))

    async def stop(self):
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task,return_exceptions=True)
            self.status['state']='cancelled'

    async def run(self, items, folder, session, publish):
        try:
            for row in items:
                self.status['file']=row['file']
                publish()
                await self.fetch(row,folder,session,publish)
                self.status['done']+=1
            self.status['state']='done'
        except asyncio.CancelledError:
            self.status['state']='cancelled'
            raise
        except (OSError, ValueError, aiohttp.ClientError, TimeoutError, Rejected) as exc:
            self.status.update(state='failed',error=exc.code if isinstance(exc,Rejected) else 'transfer')
        finally:
            publish()

    async def fetch(self, row, folder, session, publish):
        name = row['file']
        remote = row.get('remote',name)
        if (not hub.valid_file(remote) or Path(remote).name != name or not hub.REPO.fullmatch(row['repo'])
                or not re.fullmatch('[a-f0-9]{40}',row['revision']) or directory(str(folder))!=folder):
            raise Rejected('invalid_download')
        url = f"https://huggingface.co/{row['repo']}/resolve/{row['revision']}/{remote}"
        timeout = aiohttp.ClientTimeout(total=None,sock_connect=20,sock_read=100)
        dest = folder/name
        digest = hashlib.sha256()
        received = 0
        last = time.monotonic()
        with tempfile.NamedTemporaryFile(dir=folder,prefix='.reactor-',suffix='.part') as tmp:
            async with session.get(url,timeout=timeout) as response:
                if response.status!=200 or response.url.scheme!='https':
                    raise Rejected('transfer')
                async for chunk in response.content.iter_chunked(1024*1024):
                    received+=len(chunk)
                    if received>row['size']:
                        raise Rejected('checksum')
                    digest.update(chunk)
                    tmp.write(chunk)
                    self.status['received']+=len(chunk)
                    if time.monotonic()-last>=0.7:
                        last=time.monotonic()
                        publish()
            tmp.flush()
            if received!=row['size'] or digest.hexdigest()!=row['sha256'] or not metadata(Path(tmp.name)):
                raise Rejected('checksum')
            # Publish only a validated, complete file. An existing path always wins.
            os.link(tmp.name,dest)
        self.files[str(dest)]=stamp(dest)
        atomic(self.registry,json.dumps(self.files))
