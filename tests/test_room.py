import fcntl
import json
from pathlib import Path
import tempfile
from unittest import mock, IsolatedAsyncioTestCase
from reactor import native, room, routing


async def directly(fn,*args):
    return fn(*args)


class RoomTests(IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name)
        (self.home/'holds').mkdir()
        (self.home/'holds/ink').touch()
        (self.home/'models').mkdir()
        profile=dict(family='red',render_node='/dev/dri/renderD128',pdev='01:00.0')
        (self.home/'models/ink.json').write_text(json.dumps(dict(recipe_id='ink',gpu='red',
            variant=dict(peak_gpu_gib=28),profile=dict(gpus=[profile]))))
        self.gpu=dict(node='renderD128',pci='01:00.0',chip='red',total=32000,used=24000)
        self.data=dict(slot='01:00.0',total=32000,used=24000,models=[
            dict(name='ink',used=23000,estimated=False),dict(name='other',used=700,estimated=False)])
        for patch in [mock.patch.object(native,'OM_STATE',self.home),
                      mock.patch.object(native,'gpus',return_value=[self.gpu]),
                      mock.patch.object(room.hardware,'devices',return_value=[self.data]),
                      mock.patch.object(room.asyncio,'to_thread',side_effect=directly),
                      mock.patch.object(room.asyncio,'sleep',return_value=None)]:
            patch.start()
            self.addCleanup(patch.stop)
        self.pool=native.Pool(dict(devices={'gpu':dict(chip='red')}))
        self.big=dict(role='gpu',id='big',size=16000,ctx=8192)
        self.pool.rows={'big':self.big}
        self.ink=dict(id='ink',role='omarchy',active=True,port=0)
        self.active={}
        self.room=room.Room(self.pool,dict(ink=self.ink,big=self.big),self.active)

    async def test_stop_only_if_needed(self):
        self.room.measure()
        self.assertFalse(self.room.fits(self.big,{}))
        self.assertTrue(self.room.possible(self.big,{}))
        async def release(*args,**kwargs):
            self.assertEqual(args[-3:],('stop','--unless-used','ink'))
            self.gpu['used']=1024
            return 0,''
        with mock.patch.object(native,'run',side_effect=release) as run:
            await self.room.ensure(self.big,{},None)
            await self.room.ensure(self.big,{},None)
            run.assert_awaited_once()

    async def test_never_stop_held_or_active(self):
        with mock.patch.object(native,'run') as run:
            with (self.home/'holds/ink').open() as fp:
                fcntl.flock(fp,fcntl.LOCK_SH)
                self.room.measure()
                self.assertFalse(self.room.possible(self.big,{}))
                with self.assertRaises(routing.Rejected):
                    await self.room.ensure(self.big,{},None)
            self.active['req']=('ink',None)
            self.room.measure()
            self.assertFalse(self.room.possible(self.big,{}))
            run.assert_not_called()

    async def test_refused_stop_rechecks_status(self):
        with mock.patch.object(native,'run',return_value=(0,'kept')), \
             mock.patch.object(native,'omarchy_rows',return_value={'ink':self.ink}):
            with self.assertRaisesRegex(routing.Rejected,'memory_pressure'):
                await self.room.ensure(self.big,{},None)

    async def test_wrong_gpu_and_insufficient_credit(self):
        self.data['slot']='02:00.0'
        self.room.measure()
        self.assertFalse(self.room.possible(self.big,{}))
        self.data['slot']='01:00.0'
        self.data['models'][0]['used']=256
        self.room.measure()
        self.assertFalse(self.room.possible(self.big,{}))

    async def test_media_waits_for_idle_native_model(self):
        render=dict(id='art',role='media',media='image',fileBytes=12*1024**3)
        models=dict(big=self.big,art=render)
        self.data['models']=[dict(name='big',used=22000,estimated=False)]
        self.active['req']=('big',None)
        check=room.Room(self.pool,models,self.active)
        warm={'big':('gpu',1)}
        session=mock.Mock()
        with self.assertRaisesRegex(routing.Rejected,'memory_pressure'):
            await check.ensure(render,warm,session)
        session.post.assert_not_called()
        self.active.clear()
        def release(*args,**kwargs):
            self.data.update(models=[],used=2000)
            context=mock.MagicMock()
            context.__aenter__.return_value=mock.Mock(status=200)
            return context
        session.post.side_effect=release
        await check.ensure(render,warm,session)
        session.post.assert_called_once()
        self.assertFalse(warm)

    async def test_reverse_swap(self):
        self.ink['active']=False
        self.data['models']=[dict(name='big',used=22000,estimated=False)]
        warm={'big':('gpu',1)}
        session=mock.Mock()
        def unload(url,**kwargs):
            self.assertTrue(url.endswith('/api/models/unload/big'))
            self.data.update(models=[],used=2000)
            mgr=mock.MagicMock()
            mgr.__aenter__.return_value=mock.Mock(status=200)
            return mgr
        session.post.side_effect=unload
        await self.room.ensure(self.ink,warm,session)
        session.post.assert_called_once()
        self.assertFalse(warm)
