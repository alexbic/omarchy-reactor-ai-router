import asyncio
import hashlib
import json
import os
from pathlib import Path
import tempfile
from unittest import IsolatedAsyncioTestCase, mock

from reactor import app, native, routing, sources, weights
from test_storage import gguf


class Stream:
    def __init__(self, data):
        self.data=data
        self.status=200
        self.url=mock.Mock(scheme='https')
        self.content=self

    async def iter_chunked(self, size):
        yield self.data

    async def __aenter__(self):
        return self

    async def __aexit__(self,*args):
        pass


class ManagementTests(IsolatedAsyncioTestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name)
        async def in_process(fn,*args):
            return fn(*args)
        for patch in (mock.patch('asyncio.to_thread',in_process),
                      mock.patch('pathlib.Path.home',return_value=self.home),
                      mock.patch.dict(os.environ,{'HOME':str(self.home)},clear=True),
                      mock.patch.object(app,'PRIVATE',self.home),
                      mock.patch.object(native,'OM_STATE',self.home/'omarchy'),
                      mock.patch.object(sources,'OM_STATE',self.home/'omarchy'),
                      mock.patch.object(sources,'discover',return_value={})):
            patch.start()
            self.addCleanup(patch.stop)
        for name in ('api','pair'):
            (self.home/(name+'.key')).write_text(name[0]*40)
        self.base=self.home/'studio'
        self.base.mkdir()
        self.cfg=dict(weights=str(self.base),models=[],server='/bin/true')
        self.r=app.Reactor(self.cfg)
        self.r.publish=mock.Mock()
        self.r.session=mock.Mock()
        self.r.library.load()
        self.pool=self.r.pool
        self.pool.available=lambda:self.pool.rows
        self.pool.stop=mock.AsyncMock()
        async def start(session,linked):
            self.pool.rows=native.build(self.cfg,dict(cpu='none'),'secret',linked)[0]
        self.pool.start=mock.AsyncMock(side_effect=start)

    async def control(self,action,value=''):
        req=mock.Mock(method='POST',json=mock.AsyncMock(return_value=dict(
            generation=self.r.generation,action=action,value=value)))
        return json.loads((await self.r.control(req)).text)

    async def scan(self):
        return {r['id']:r for r in (await self.control('source-list'))['offers'] if not r.get('weight')}

    async def batch(self,op,ids,erase=()):
        return await self.control('source-batch',json.dumps(dict(op=op,ids=list(ids),erase=list(erase))))

    async def test_installed_renderer_toggle_and_auto(self):
        engine=self.home/'runtime/bin/sd-cli'
        engine.parent.mkdir(parents=True)
        engine.touch()
        engine.chmod(0o700)
        weight=self.base/'sd_xl_base_1.0.safetensors'
        weight.write_bytes(b'fake')
        key='sdxl-base-1.0'
        with mock.patch.object(app.media,'ROOT',self.home):
            row=(await self.scan())[key]
            self.assertTrue(row['added'])
            self.assertTrue(row['fixed'])
            self.assertTrue(row['auto'])
            card=self.r.profiles(self.r.rows())[0]
            self.assertEqual(card['capabilities'],['image'])
            self.assertTrue(card['policy']['enabled'])
            await self.batch('disable',[key])
            self.assertNotIn(key,self.r.rows())
            self.assertFalse((await self.scan())[key]['added'])
            await self.batch('enable',[key])
            self.assertEqual(card,self.r.profiles(self.r.rows())[0])
            self.assertTrue(weight.exists())
            self.pool.start.assert_not_awaited()

    async def test_link_disable_restore_no_duplicate_or_detach(self):
        for name in ('one','two'):
            (self.base/(name+'.gguf')).write_bytes(gguf())
        ids=list(await self.scan())
        self.assertEqual(len(ids),2)
        await self.batch('enable',ids)
        self.assertEqual(self.pool.start.await_count,1)
        self.assertEqual(set(self.r.rows()),set(ids))
        self.assertEqual({p['displayName']:p['fileBytes'] for p in self.r.profiles(self.r.rows())},
                         {'one':len(gguf()),'two':len(gguf())})
        await self.scan()
        await self.control('select',ids[0])
        await self.batch('disable',ids)
        self.assertEqual(self.r.rows(),{})
        self.assertEqual(self.r.selected,'auto')
        self.assertEqual(self.pool.start.await_count,1)
        self.assertTrue(all(Path(m['alias']).is_symlink() for m in self.r.library.saved.values()))
        self.assertTrue(all(not r['added'] and r['attached'] for r in (await self.scan()).values()))
        await self.batch('enable',ids)
        self.assertEqual(self.pool.start.await_count,1)
        for _ in range(2):
            rows=(await self.control('source-list'))['offers']
            self.assertCountEqual([r['id'] for r in rows if not r.get('weight')],ids)
            await self.batch('disable',ids)
            await self.scan()
            await self.batch('enable',ids)
        await self.scan()
        for erase in [[],ids]:
            with self.assertRaisesRegex(routing.Rejected,'changed_weights'):
                await self.batch('delete',ids,erase)
        self.assertEqual(len(list(self.base.iterdir())),2)
        self.assertEqual(len(list(self.r.library.root.iterdir())),2)
        self.assertEqual(set(self.r.rows()),set(ids))

    async def test_shared_profiles_keep_link_and_restore_legacy_detached(self):
        file=self.base/'shared.gguf'
        file.write_bytes(gguf())
        self.cfg['models']=[dict(id=name,role='cpu',file=file.name,ctx=8192) for name in ('cpu','igpu')]
        self.r.library.disabled={'cpu'}
        self.r.library.detached={'cpu'}
        self.r.library.prepare()
        await self.pool.start(None,{})
        await self.scan()
        with self.assertRaisesRegex(routing.Rejected,'changed_weights'):
            await self.batch('delete',['igpu'])
        self.assertEqual(list(self.r.rows()),['igpu'])
        self.assertTrue((self.r.library.root/'igpu.gguf').is_symlink())
        await self.batch('enable',['cpu'])
        self.assertTrue((self.r.library.root/'cpu.gguf').is_symlink())
        self.assertEqual(set(await self.scan()),{'cpu','igpu'})
        await self.batch('disable',['igpu'])
        self.assertEqual(list(self.r.rows()),['cpu'])
        self.assertEqual(file.read_bytes(),gguf())

    async def test_homonymous_files_keep_two_ids_across_toggle(self):
        folder=self.base/('a'*40)
        folder.mkdir()
        for path in [self.base,folder]:
            (path/'demo.gguf').write_bytes(gguf())
        self.cfg['models']=[dict(id='studio',role='cpu',file='demo.gguf',ctx=8192)]
        self.r.library.prepare()
        await self.pool.start(None,{})
        rows=await self.scan()
        self.assertEqual(len(rows),2)
        other,=set(rows)-{'studio'}
        for op in ('enable','disable','enable'):
            await self.batch(op,[other])
            offers=[r for r in (await self.control('source-list'))['offers'] if not r.get('weight')]
            self.assertCountEqual([r['id'] for r in offers],list(rows))
            self.assertEqual(len({r['path'] for r in offers}),2)
        self.assertEqual(len(list(self.r.library.root.iterdir())),2)

    async def test_mixed_deletion_rejected_before_changes(self):
        file=await self.download()
        other=self.r.library.root/'user.gguf'
        other.write_bytes(gguf())
        rows=await self.scan()
        owned,=[r['id'] for r in rows.values() if r['downloaded']]
        for erase in ([owned],rows,[]):
            with self.assertRaisesRegex(routing.Rejected,'changed_weights'):
                await self.batch('delete',rows,erase)
            self.assertTrue(file.exists() and other.exists())
        self.pool.stop.assert_not_awaited()
        await self.batch('delete',[owned],[owned])
        self.assertFalse(file.exists())
        self.assertTrue(other.exists())

    async def test_busy_and_invalid_batch(self):
        (self.base/'one.gguf').write_bytes(gguf())
        ids=list(await self.scan())
        for invalid in ([],ids+ids,ids+['../invalid'],ids+['bogus']):
            with self.assertRaises(routing.Rejected):
                await self.batch('enable',invalid)
        self.r.active['request']=('one',None)
        with self.assertRaisesRegex(routing.Rejected,'busy'):
            await self.batch('enable',ids)
        self.pool.stop.assert_not_awaited()

    async def download(self, data=None):
        raw=gguf()
        downloads=self.r.downloads
        downloads.catalog={'test-gguf':dict(file='demo.gguf',repo='test/fixture',family='fixture',
            revision='0'*40,size=len(raw),sha256=hashlib.sha256(raw).hexdigest())}
        self.r.session.get.return_value=Stream(data or raw)
        await self.batch('download',['test-gguf'])
        await downloads.task
        return self.r.library.root/'demo.gguf'

    async def test_verified_file_then_delete(self):
        file=await self.download()
        self.assertEqual(file.read_bytes(),gguf())
        self.assertTrue(weights.Downloads(self.r.downloads.registry).owns(str(file)))
        rows=await self.scan()
        self.assertTrue(next(iter(rows.values()))['downloaded'])
        self.assertEqual(self.r.rows(),{})
        with self.assertRaisesRegex(routing.Rejected,'already_present'):
            await self.batch('download',['test-gguf'])
        enabled=await self.batch('enable',rows)
        profile,=enabled['models']
        self.assertEqual((profile['id'],profile['displayName'],profile['fileBytes']),
                         (next(iter(rows)),'demo',len(gguf())))
        self.assertFalse(profile['policy']['enabled'])
        await self.scan()
        await self.batch('delete',rows,rows)
        self.assertFalse(file.exists())
        self.assertFalse(self.r.rows())

    async def test_checksum_and_no_clobber(self):
        file=await self.download(gguf()[:-1]+b'x')
        self.assertEqual(self.r.downloads.status['error'],'checksum')
        self.assertEqual(list(file.parent.iterdir()),[])
        file.write_bytes(b'original')
        with self.assertRaisesRegex(routing.Rejected,'name_in_use'):
            await self.download()
        self.assertEqual(file.read_bytes(),b'original')

    async def test_cancel_cleans_partial_file(self):
        first=asyncio.Event()
        async def chunks(size):
            yield b'GGUF'
            first.set()
            await asyncio.Event().wait()
        stream=Stream(b'')
        stream.iter_chunked=chunks
        self.r.session.get.return_value=stream
        key=min(self.r.downloads.catalog,key=lambda k:self.r.downloads.catalog[k]['size'])
        await self.batch('download',[key])
        await asyncio.wait_for(first.wait(),1)
        await self.control('source-cancel')
        self.assertEqual(self.r.downloads.status['state'],'cancelled')
        self.assertEqual(list(self.r.library.root.iterdir()),[])

    async def test_group_rollback_if_engine_rejects_model(self):
        for name in ('one','two'):
            (self.base/(name+'.gguf')).write_bytes(gguf())
        ids=list(await self.scan())
        self.pool.start.side_effect=[RuntimeError('engine failed'),None]
        with self.assertRaisesRegex(RuntimeError,'engine failed'):
            await self.batch('enable',ids)
        self.assertFalse(self.r.library.saved)
        self.assertFalse(self.r.reloading)
        self.assertEqual(list(self.r.library.root.iterdir()),[])
        self.assertEqual(len(list(self.base.iterdir())),2)

    async def test_replacement_and_external_files_protected(self):
        file=await self.download()
        rows=await self.scan()
        original=self.base/'original.gguf'
        original.write_bytes(gguf())
        file.unlink()
        file.symlink_to(original)
        with self.assertRaisesRegex(routing.Rejected,'changed_weights'):
            await self.batch('delete',rows,rows)
        self.assertEqual(original.read_bytes(),gguf())
        self.assertTrue(file.is_symlink())
        rows=await self.scan()
        with self.assertRaisesRegex(routing.Rejected,'changed_weights'):
            await self.batch('delete',rows,rows)
