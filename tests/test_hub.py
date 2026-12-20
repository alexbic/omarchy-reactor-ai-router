import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, mock

from reactor import hub, weights
from reactor.routing import Rejected
from test_management import Stream
from test_storage import gguf


class HubTests(IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.downloads = weights.Downloads(self.folder/'registry.json')
        self.raw = gguf()
        self.repo = 'Blackfrost-AI/Model-ABLITERATED-GGUF'
        self.info = dict(id=self.repo, tags=['reasoning','code','abliterated'], likes=34, downloads=555)
        self.file = dict(rfilename='Q4/demo-Q4_K_M.gguf',size=len(self.raw),
                         lfs=dict(size=len(self.raw),sha256=hashlib.sha256(self.raw).hexdigest()))
        self.doc = dict(self.info,sha='a'*40,siblings=[self.file])
        self.session = mock.Mock()

    def reply(self, *docs):
        self.session.get.side_effect = [Stream(json.dumps(d).encode()) for d in docs]

    async def search(self, **fields):
        return await self.downloads.search(json.dumps(fields),self.session,self.folder,[])

    async def test_search_and_download_pins_remote_path(self):
        self.reply([self.info,dict(id='other/unrelated')],self.doc)
        result = await self.search(query='Blackfrost abliterated',task='code',capability='reasoning',sort='likes')
        params = self.session.get.call_args_list[0].kwargs['params']
        self.assertEqual([v for k,v in params if k=='filter'],['gguf','code','reasoning'])
        self.assertIn(('sort','likes'),params)
        self.assertIn(('search','blackfrost'),params)
        row, = result['offers']
        self.assertEqual(row['stats']['downloads'],555)
        self.assertEqual(row['stats']['likes'],34)
        self.assertEqual(row['model'],'demo-Q4_K_M')
        self.assertEqual(len(list(self.folder.iterdir())),0)
        self.assertNotIn(row['id'],self.downloads.catalog)
        self.session.get.side_effect = [Stream(self.raw)]
        self.downloads.start([row['id']],str(self.folder),self.session,lambda: None)
        await self.downloads.task
        self.assertEqual(self.session.get.call_args.args[0],
            f"https://huggingface.co/{self.repo}/resolve/{'a'*40}/Q4/demo-Q4_K_M.gguf")
        dest = self.folder/'demo-Q4_K_M.gguf'
        self.assertEqual(dest.read_bytes(),self.raw)
        self.assertTrue(self.downloads.owns(str(dest)))
        self.downloads.erase(str(dest))
        self.assertFalse(dest.exists())

    async def test_direct_and_unsafe_files(self):
        files = [dict(self.file,rfilename=name) for name in (
            '../escape.gguf','hidden/../../escape.gguf','model-00001-of-00002.gguf',
            'mmproj-Q8_0.gguf','dflash-model.gguf','test.bin','https://other/x.gguf','<a>.gguf')]
        files += [dict(self.file,lfs={}),dict(self.file,size=-1),self.file]
        self.reply(dict(self.doc,siblings=files))
        result = await self.search(query='https://huggingface.co/'+self.repo+'/')
        self.assertEqual(self.session.get.call_count,1)
        self.assertEqual(len(result['offers']),1)
        self.assertFalse(result['more'])
        self.assertFalse(self.session.get.call_args.kwargs['allow_redirects'])
        with self.assertRaisesRegex(Rejected,'unknown_source'):
            self.downloads.selected(['hf-'+'0'*32])

    async def test_creation_day_for_all_variants(self):
        doc = dict(self.doc, createdAt='2024-02-29T00:05:00.000Z', lastModified='2026-01-10T12:00:00Z',
                   siblings=[self.file,dict(self.file,rfilename='demo-Q3_K_M.gguf')])
        self.reply([self.info],doc)
        result = await self.search(sort='lastModified')
        self.assertEqual([r['createdOn'] for r in result['offers']],['2024-02-29']*2)
        self.assertEqual(self.session.get.call_count,2)
        for value in (None, [], '2023-02-29T00:00:00Z', '<img>', '2025-01-01T25:00:00Z'):
            self.reply(dict(doc,createdAt=value))
            result = await self.search(query=self.repo)
            self.assertIsNone(result['offers'][0]['createdOn'])

    def test_offline_weights_have_creation_dates(self):
        rows = list(self.downloads.offers(self.folder, []))
        self.assertTrue(rows)
        for row in rows:
            day = row['createdOn']
            self.assertTrue(day)
            self.assertEqual(hub.creation_day(day+'T00:00:00Z'), day)

    async def test_query_rejected_before_network(self):
        for args in [dict(query='https://other.net/user/model'),dict(query='../dir'),
                     dict(query='test/repo?token=123'),dict(sort='random'),dict(task='other'),
                     dict(page=-1),dict(page=True),dict(query='x'*221),dict(capability='other')]:
            self.assertEqual(await self.search(**args),dict(error='hub_query'))
        self.session.get.assert_not_called()

    async def test_network_and_gated(self):
        stream = Stream(b'')
        stream.status = 429
        self.session.get.side_effect = [stream,TimeoutError(),Stream(b'bad'),Stream(b'x'*(4*1024*1024+1))]
        for expected in ['hub_limit','hub_error','hub_error','hub_error']:
            self.assertEqual(await self.search(),dict(error=expected))
        self.reply(dict(self.doc,gated='auto'))
        self.assertEqual(await self.search(query=self.repo),dict(error='hub_private'))
        self.assertFalse(self.downloads.remote)

    async def test_pages_partial_failure_and_name_collision(self):
        repos = [dict(id=f'user/m{i}') for i in range(7)]
        async def response(session,suffix,params):
            if not suffix:
                return repos
            if suffix.endswith('0'):
                raise TimeoutError()
            return dict(self.doc,id=suffix[1:])
        with mock.patch.object(hub,'get',response):
            first = await self.search()
            second = await self.search(page=1)
        self.assertTrue(first['more'])
        self.assertEqual(first['skipped'],1)
        self.assertFalse(second['more'])
        self.assertEqual(second['offers'][0]['repo'],'user/m6')
        with self.assertRaisesRegex(Rejected,'name_in_use'):
            self.downloads.start([r['id'] for r in first['offers']],str(self.folder),self.session,lambda: None)
        self.assertIsNone(self.downloads.task)

    async def test_quant_in_filename_and_split_author(self):
        self.reply([self.info],dict(self.doc,siblings=[self.file,dict(self.file,rfilename='demo-Q3_K_M.gguf')]))
        result=await self.search(query='Q4_K_M BlackFrost abliterated')
        self.assertEqual([r['model'] for r in result['offers']],['demo-Q4_K_M'])
        self.assertIn(('search','blackfrost'),self.session.get.call_args_list[0].kwargs['params'])
        self.reply([], [self.info],self.doc)
        self.assertEqual(len((await self.search(query='black frost'))['offers']),1)
        self.assertIn(('search','blackfrost'),self.session.get.call_args_list[-2].kwargs['params'])
