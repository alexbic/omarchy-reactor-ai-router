"""Offline generation with known weights and trusted engines. No command templates from clients."""
import asyncio
import os
from pathlib import Path
import re
import secrets
import signal
import tempfile
import time

from aiohttp import web

from .native import ROOT
from .routing import Rejected
from . import responses


PROFILES = {
    'sdxl-base-1.0': ('image', 80,
        'Создаёт подробные изображения по тексту. Портреты, пейзажи, иллюстрации, фотографии и художественные стили. Не пишет промпты и код SVG.',
        'sdxl base,портрет,пейзаж,фотограф,живопис,иллюстрац,portrait,landscape,painting'),
    'sdxl-turbo': ('image', 70,
        'Быстрые изображения, черновые визуализации, эскизы и предварительные варианты композиции по короткому запросу.',
        'turbo,быстро,набросок,эскиз,чернов,превью,sketch,draft,preview,quick'),
    'flux.1-schnell': ('image', 85,
        'Создаёт растровое изображение по тексту. Предметная съёмка, дизайн, рекламные плакаты и композиции с несколькими объектами.',
        'flux,schnell,постер,плакат,предмет,баннер,упаковк,poster,product,banner'),
    'wan2.2-ti2v-5b': ('video', 90,
        'Создаёт короткий видеоролик по текстовому описанию сцены, действия и движения камеры. Не пишет сценарии, раскадровки и промпты.',
        'wan,видео,видеоролик,ролик,анимац,движение камеры,video,clip,animation,movie'),
    'svd-xt': ('video', 80,
        'Анимирует готовое изображение Reactor. Нужен исходный кадр PNG, указанный в последнем запросе. Создаёт короткое видео с движением.',
        'svd,оживи,анимируй,оживить,анимировать,animate,image to video'),
}
PNG = re.compile(r'(?<![a-z0-9])([0-9a-f]{32}\.png)\b')
OUTPUT = re.compile(r'[0-9a-f]{32}\.(?:png|mp4)')


def discover(roots, runtime):
    """Probe only known model layouts. A weights directory is never an executable source."""
    rows = {}
    cli = runtime/'bin/sd-cli'
    python = runtime/'media-venv/bin/python'

    def add(key, engine, files, args):
        if key in rows or not engine.is_file() or not os.access(engine,os.X_OK):
            return
        try:
            if not all(f.is_file() and f.stat().st_size and os.access(f,os.R_OK) for f in files):
                return
            size = sum(f.stat().st_size for f in files if f.suffix!='.json')
        except OSError:
            return
        kind, priority, description, words = PROFILES[key]
        rows[key] = dict(id=key,role='media',media=kind,ctx=8192,tools=False,rank=priority,
                         description=description,keywords=words,engine=engine,parts=tuple(files),
                         args=tuple(args),fileBytes=size,needs_image=key=='svd-xt')

    for root in dict.fromkeys(Path(d).expanduser() for d in roots):
        for key, filename in [('sdxl-base-1.0','sd_xl_base_1.0.safetensors'),
                              ('sdxl-turbo','sd_xl_turbo_1.0_fp16.safetensors')]:
            path = root/filename
            turbo = key=='sdxl-turbo'
            add(key,cli,[path],['-m',path,'--steps','4' if turbo else '24',
                '--cfg-scale','1' if turbo else '6','--sampling-method','euler_a' if turbo else 'euler'])
        flux = root/'flux1-schnell'
        parts = [flux/f for f in ('flux1-schnell-Q4_K_S.gguf','clip_l.safetensors','t5xxl_fp16.safetensors','ae.safetensors')]
        add('flux.1-schnell',cli,parts,['--diffusion-model',parts[0],'--clip_l',parts[1],
            '--t5xxl',parts[2],'--vae',parts[3],'--steps','4','--cfg-scale','1','--sampling-method','euler'])
        if not (runtime/'media-venv/ready').is_file() or not Path('/usr/bin/ffmpeg').is_file():
            continue
        wan = root/'Wan-AI/Wan2.2-TI2V-5B-Diffusers'
        for folder in [root/wan.name,wan,*sorted(wan.glob('????????????????????????????????????????'))]:
            parts = [folder/'model_index.json',folder/'vae/diffusion_pytorch_model.safetensors',
                     folder/'transformer/diffusion_pytorch_model.safetensors.index.json',
                     folder/'text_encoder/model.safetensors.index.json']
            parts += [folder/f'transformer/diffusion_pytorch_model-{i:05}-of-00005.safetensors' for i in range(1,6)]
            parts += [folder/f'text_encoder/model-{i:05}-of-00003.safetensors' for i in range(1,4)]
            add('wan2.2-ti2v-5b',python,parts,[folder])
        svd = root/'svd-xt-diffusers'
        parts = [svd/f for f in ('model_index.json','image_encoder/model.fp16.safetensors',
                 'unet/diffusion_pytorch_model.fp16.safetensors','vae/diffusion_pytorch_model.fp16.safetensors')]
        add('svd-xt',python,parts,[svd])
    return rows


class Media:
    def __init__(self):
        self.rows = {}
        self.root = Path(os.getenv('XDG_DATA_HOME') or Path.home()/'.local/share')/'omarchy-reactor-ai-router/media'
        self.outputs = {}

    def scan(self, workdir, base):
        home = Path.home()
        self.rows = discover([workdir,base,home/'.models',home/'.lmstudio/models',home/'Projects/sd.cpp/models'],ROOT/'runtime')

    def lookup(self, filename, scope):
        if not OUTPUT.fullmatch(filename) or self.outputs.get(filename) != scope:
            raise Rejected('media_not_found',404)
        path = self.root/filename
        if path.is_symlink() or not path.is_file():
            raise Rejected('media_not_found',404)
        return path

    async def generate(self,row,text,scope):
        self.root.mkdir(parents=True,mode=0o700,exist_ok=True)
        if self.root.is_symlink() or self.root.stat().st_mode & 0o077 or self.root.stat().st_uid!=os.getuid():
            raise Rejected('unsafe_media_directory',503)
        if not text.strip() or len(text)>4096:
            raise Rejected('invalid_media_prompt',422)
        image = row['media']=='image'
        suffix = '.png' if image else '.mp4'
        name = secrets.token_hex(16)+suffix
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            work = Path(tmp)
            out = work/('output'+suffix)
            prompt = work/'prompt.txt'
            prompt.write_text(text,encoding='utf-8')
            if image:
                args = [row['engine'],*row['args'],'--prompt-file',prompt,'--disable-image-metadata',
                        '--offload-to-cpu','--vae-tiling','-W','512','-H','512','-s','-1','-o',out]
            else:
                args = [row['engine'],'-I','-B',Path(__file__).with_name('video_worker.py'),row['id'],
                        *row['args'],prompt,out]
                if row['needs_image']:
                    match = PNG.search(text)
                    if not match:
                        raise Rejected('reactor_png_required',422)
                    args.append(self.lookup(match[1],scope))
            env = dict(PATH='/usr/bin:/bin',HOME=tmp,LANG='C.UTF-8',HF_HUB_OFFLINE='1',
                       TRANSFORMERS_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1')
            proc = await asyncio.create_subprocess_exec(*args,cwd=tmp,env=env,start_new_session=True,
                stdin=asyncio.subprocess.DEVNULL,stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL)
            try:
                code = await proc.wait()
            finally:
                if proc.returncode is None:
                    try:
                        os.killpg(proc.pid,signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    await proc.wait()
            if code or out.is_symlink() or not out.is_file() or out.stat().st_size<32:
                raise Rejected('media_generation_failed',502)
            with out.open('rb') as fp:
                head = fp.read(12)
            if not (head.startswith(b'\x89PNG\r\n\x1a\n') if image else head[4:8]==b'ftyp'):
                raise Rejected('invalid_media_output',502)
            out.chmod(0o600)
            out.rename(self.root/name)
        self.outputs[name] = scope
        if len(self.outputs)>1024:
            self.outputs.pop(next(iter(self.outputs)))
        return name

    async def render(self,req,body,row,scope,headers):
        name = await self.generate(row,body['messages'][-1]['content'],scope)
        uri = '/v1/media/'+name
        headers['X-Reactor-Media'] = row['media']
        headers['X-Reactor-Artifact'] = uri
        text = str(self.root/name) if scope in ('local','api') else uri
        base = dict(model=row['id'],id='chatcmpl-'+headers['X-Reactor-Request'],created=int(time.time()))
        if body.get('stream'):
            stream = responses.Stream(req,headers)
            for delta,finish in [(dict(role='assistant',content=text),None),({},'stop')]:
                await stream.write(dict(base,object='chat.completion.chunk',choices=[
                    dict(index=0,delta=delta,finish_reason=finish)]))
            return await stream.close()
        return responses.reply(req,dict(base,object='chat.completion',choices=[
            dict(index=0,message=dict(role='assistant',content=text),finish_reason='stop')]),headers)
