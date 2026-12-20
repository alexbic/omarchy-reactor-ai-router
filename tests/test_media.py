import json
from pathlib import Path
import sys
import tempfile
from unittest import IsolatedAsyncioTestCase, mock

from reactor import app, media, native, routing, preferences, jev
from test_reactor import message


class MediaTests(IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.engine=self.root/'bin/sd-cli'
        self.engine.parent.mkdir()
        self.engine.write_text(f'''#!{sys.executable}
import sys
from pathlib import Path
args=sys.argv
assert '--prompt-file' in args
assert Path(args[args.index('--prompt-file')+1]).read_text()
assert 'demo text' not in args
Path(args[args.index('-o')+1]).write_bytes(b'\\x89PNG\\r\\n\\x1a\\n'+b'x'*60)
''')
        self.engine.chmod(0o700)
        for filename in ['sd_xl_base_1.0.safetensors','sd_xl_turbo_1.0_fp16.safetensors',
                         'flux1-schnell/flux1-schnell-Q4_K_S.gguf','flux1-schnell/clip_l.safetensors',
                         'flux1-schnell/t5xxl_fp16.safetensors','flux1-schnell/ae.safetensors']:
            path=self.root/filename
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b'fake')
        with mock.patch.object(app,'PRIVATE',self.root),mock.patch.object(native,'topology',return_value=[]):
            for key,value in [('api','a'),('pair','b')]:
                native.atomic(self.root/(key+'.key'),value*40)
            self.r=app.Reactor({})
        self.r.media.root=self.root/'outputs'
        self.r.media.rows=media.discover([self.root],self.root)
        self.r.pool.available=lambda:{}
        self.r.publish=mock.Mock()
        self.r.jev_enabled=True
        self.r.jev.pick=mock.AsyncMock(return_value=(('image','sdxl-base-1.0'),'jev'))
        self.r.session=mock.Mock()
        self.rows=self.r.preferences.apply(self.r.rows())

    def test_eligibility(self):
        self.assertEqual(len(self.rows),3)
        jev.payload('Draw a cat',routing.cards_for(self.rows))
        for key in self.rows:
            row=self.rows[key]
            self.assertEqual(row['tasks'],['image'])
            self.assertIn(key,[entry['recipe'] for entry in self.r.catalog('local')])
            pref=self.r.preferences.get(row)
            pref.pop('revision')
            preferences.checked(pref)
        (self.root/'flux1-schnell/ae.safetensors').unlink()
        self.assertNotIn('flux.1-schnell',media.discover([self.root],self.root))

    def test_routing(self):
        for text,expected in [('Нарисуй быстрый эскиз','sdxl-turbo'),('Нарисуй портрет','sdxl-base-1.0'),
                              ('Создай постер','flux.1-schnell'),('Сделай эскиз','sdxl-turbo'),
                              ('Generate a portrait','sdxl-base-1.0'),('Create a poster','flux.1-schnell')]:
            self.assertEqual(routing.route_auto(message(text=text),self.rows,{})[0],expected)
        self.rows['sdxl-turbo']['manual']=True
        self.assertNotEqual(routing.route_auto(message(text='Нарисуй эскиз'),self.rows,{})[0],'sdxl-turbo')
        self.assertEqual(routing.choose(message('sdxl-turbo'),self.rows,'auto',False)[0],'sdxl-turbo')
        for text in ['Напиши промпт для картинки','Напиши текст','Создай логотип в SVG','Объясни картинку']:
            with self.assertRaisesRegex(routing.Rejected,'no_compatible'):
                routing.route_auto(message(text=text),self.rows,{})

    def test_video_needs_frame(self):
        for key,(kind,priority,desc,words) in media.PROFILES.items():
            if kind=='video':
                self.rows[key]=dict(id=key,role='media',media=kind,ctx=8192,rank=priority,
                                    description=desc,keywords=words,needs_image=key=='svd-xt')
        jev.payload('Make a movie',routing.cards_for(self.rows))
        self.assertEqual(routing.route_auto(message(text='Сгенерируй видео'),self.rows,{})[0],'wan2.2-ti2v-5b')
        self.assertEqual(routing.route_auto(message(text='Оживи '+'a'*32+'.png'),self.rows,{})[0],'svd-xt')
        self.assertEqual(routing.route_auto(message(text='Сними видео о море'),self.rows,{},
                                            ('video','svd-xt'))[0],'wan2.2-ti2v-5b')

    async def ask(self,model,text,path='/v1/responses',headers=None):
        req=mock.Mock(path=path,headers=headers or {},match_info={},content_type='application/json',
                      host='localhost',remote='127.0.0.1')
        req.json=mock.AsyncMock(return_value=dict(model=model,input=text) if path=='/v1/responses' else message(model,text))
        return await self.r.chat(req)

    async def test_dispatch_and_access(self):
        reply=await self.ask('auto','Нарисуй эскиз')
        self.assertEqual(reply.headers['X-Reactor-Model'],'sdxl-base-1.0')
        self.assertEqual(reply.headers['X-Reactor-Media'],'image')
        self.r.jev.pick.assert_awaited_once()
        path=Path(json.loads(reply.text)['output'][0]['content'][0]['text'])
        self.assertEqual(path,self.r.media.lookup(path.name,'local'))
        self.assertEqual(path.stat().st_mode&0o777,0o600)
        self.assertEqual(reply.headers['X-Reactor-Artifact'],'/v1/media/'+path.name)
        with self.assertRaisesRegex(routing.Rejected,'media_not_found'):
            self.r.media.lookup(path.name,'client-other')
        reply=await self.ask('sdxl-turbo','demo text','/v1/chat/completions')
        self.assertEqual(reply.headers['X-Reactor-Reason'],'explicit')
        self.assertTrue(Path(json.loads(reply.text)['choices'][0]['message']['content']).is_file())
        reply=await self.ask('auto','Локально: Нарисуй эскиз')
        self.assertEqual(reply.headers['X-Reactor-Model'],'sdxl-turbo')
        self.assertEqual(reply.headers['X-Reactor-Local-Only'],'1')
        self.r.jev.pick.assert_awaited_once()
        self.assertFalse(self.r.active)
        self.assertFalse(self.r.warm)

    async def test_no_fake_success(self):
        self.engine.write_text('#!/bin/sh\nexit 0\n')
        with self.assertRaisesRegex(routing.Rejected,'media_generation_failed'):
            await self.ask('sdxl-turbo','test')
        self.assertFalse(self.r.media.outputs)
        self.assertFalse(list(self.r.media.root.iterdir()))
        self.assertFalse(self.r.active)
