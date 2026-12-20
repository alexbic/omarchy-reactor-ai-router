"""Short-lived offline Diffusers worker. Called only with Reactor-owned output paths."""
import os
from pathlib import Path
import subprocess
import sys


def generate(model, folder, prompt, target, source=None):
    import torch
    from diffusers import AutoencoderKLWan, StableVideoDiffusionPipeline, WanPipeline
    from PIL import Image

    gpu = torch.cuda.is_available()
    torch.set_num_threads(min(8,os.cpu_count() or 1))
    options = dict(local_files_only=True,use_safetensors=True)
    if model=='wan2.2-ti2v-5b':
        vae = AutoencoderKLWan.from_pretrained(folder,subfolder='vae',torch_dtype=torch.float32,**options)
        dtype = torch.bfloat16 if not gpu or torch.cuda.is_bf16_supported() else torch.float16
        pipe = WanPipeline.from_pretrained(folder,vae=vae,torch_dtype=dtype,**options)
        kwargs = dict(prompt=Path(prompt).read_text(),height=320,width=512,num_frames=33,
                      num_inference_steps=22,guidance_scale=5.0)
        fps = 16
    elif model=='svd-xt' and source:
        dtype = torch.float16 if gpu else torch.float32
        pipe = StableVideoDiffusionPipeline.from_pretrained(folder,torch_dtype=dtype,variant='fp16',**options)
        with Image.open(source,formats=['PNG']) as image:
            frame = image.convert('RGB').resize((512,512))
        kwargs = dict(image=frame,width=512,height=512,num_frames=14,num_inference_steps=20,decode_chunk_size=2)
        fps = 7
    else:
        raise ValueError('invalid profile')
    if gpu:
        pipe.enable_model_cpu_offload()
    pipe.set_progress_bar_config(disable=True)
    frames = pipe(**kwargs,output_type='pil').frames[0]
    with subprocess.Popen(['/usr/bin/ffmpeg','-nostdin','-loglevel','error','-f','rawvideo','-pix_fmt','rgb24',
                           '-s',f'{frames[0].width}x{frames[0].height}','-r',str(fps),'-i','pipe:0',
                           '-an','-c:v','libx264','-pix_fmt','yuv420p','-movflags','+faststart',target],
                          stdin=subprocess.PIPE) as encoder:
        with encoder.stdin:
            for frame in frames:
                encoder.stdin.write(frame.convert('RGB').tobytes())
        if encoder.wait():
            raise RuntimeError('encoding failed')


if __name__=='__main__':
    generate(*sys.argv[1:])
