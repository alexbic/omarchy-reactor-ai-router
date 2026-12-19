from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from reactor import hardware


class HardwareTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.proc = self.home/'proc'
        self.proc.mkdir()
        (self.proc/'cpuinfo').write_text('model name : Test Processor @ 5 GHz\n')
        (self.proc/'meminfo').write_text('MemTotal: 8388608 kB\nMemAvailable: 3145728 kB\n')
        self.gpus = []
        for patch in [mock.patch.object(hardware,'PROC',self.proc),
                      mock.patch.object(hardware,'DRM',self.home/'drm'),
                      mock.patch.object(hardware,'gpus',return_value=self.gpus)]:
            patch.start()
            self.addCleanup(patch.stop)

    def card(self, index, apu=False, external=False):
        node = 'renderD'+str(index)
        dev = self.home/'drm'/node/'device'
        slot = f'0000:0{index}:00.0'
        pci = self.home/slot
        pci.mkdir(exist_ok=True)
        dev.parent.mkdir(exist_ok=True,parents=True)
        dev.symlink_to(pci)
        (dev/'apu').write_text('1' if apu else '0')
        if external:
            (dev/'removable').write_text('removable\n')
        self.gpus.append(dict(chip='0x1002:0x7551',pci=slot,node=node,name='Test',
                              used=2048,total=16384))
        return slot

    def worker(self, n, name, cpu=False):
        pid = self.proc/str(n)
        (pid/'fdinfo').mkdir(parents=True)
        (pid/'comm').write_text('llama-server')
        args=['llama-server','-m','/private/model.gguf','--alias',name,'--device','none' if cpu else 'Vulkan0']
        (pid/'cmdline').write_text('\0'.join(args))
        (pid/'status').write_text('VmRSS: 524288 kB\n')
        return pid/'fdinfo'

    def test_cpu_only(self):
        self.worker(10,'cpu-model',True)
        devices=hardware.devices({},{})
        self.assertEqual(len(devices),1)
        cpu=devices[0]
        self.assertEqual((cpu['name'],cpu['total'],cpu['used']),('Test Processor',8192,5120))
        self.assertEqual(cpu['models'][0]['used'],512)
        self.assertNotIn('/private',str(cpu))

    def test_multi_device_and_model(self):
        a,b=self.card(1,external=True),self.card(2,apu=True)
        one=self.worker(111,'first')
        two=self.worker(112,'second')
        for fd in ['1','2']:
            (one/fd).write_text(f'drm-pdev: {a}\ndrm-client-id: 10\ndrm-resident-vram: 1048576 KiB\ndrm-memory-vram: 4096 MiB\ndrm-resident-gtt: 262144 KiB\n')
        (one/'3').write_text(f'drm-pdev: {b}\ndrm-client-id: 10\ndrm-resident-vram: 128 MiB\n')
        (two/'1').write_text(f'drm-pdev: {a}\ndrm-client-id: 11\ndrm-memory-vram: 536870912 B\n')
        devices=hardware.devices({},{})
        self.assertEqual([d['kind'] for d in devices],['eGPU','iGPU','CPU'])
        self.assertEqual(devices[0]['models'],[
            dict(name='first',used=1024,shared=256,estimated=False),
            dict(name='second',used=512,shared=0,estimated=True)])
        self.assertEqual(devices[1]['models'][0]['used'],128)
        self.assertFalse(devices[2]['models'])
        (two.parent/'status').unlink()
        self.gpus.pop()
        self.assertEqual([m['name'] for m in hardware.devices({},{})[0]['models']],['first'])

    def test_unsupported_counters(self):
        self.card(1)
        rules=dict(gpu=dict(chip=self.gpus[0]['chip']))
        profiles=dict(demo=dict(role='gpu'), stale=dict(role='gpu'))
        self.worker(34,'demo')
        devices=hardware.devices(rules,profiles)
        self.assertEqual(devices[0]['kind'],'GPU')
        self.assertEqual(devices[0]['models'],[dict(name='demo',used=None,shared=0,estimated=False)])
        rules['gpu']['external']=True
        self.assertEqual(hardware.devices(rules,profiles)[0]['kind'],'eGPU')

    def test_cpu_worker_ignores_driver_probe(self):
        slot=self.card(1)
        fd=self.worker(55,'cpu-model',True)
        (fd/'1').write_text(f'drm-pdev: {slot}\ndrm-client-id: 1\ndrm-resident-vram: 2 MiB\n')
        gpu,cpu=hardware.devices({},{})
        self.assertEqual(gpu['models'],[])
        self.assertEqual(cpu['models'][0]['name'],'cpu-model')

    def test_nvidia_headless(self):
        (self.proc/'driver/nvidia/gpus').mkdir(parents=True)
        self.worker(53,'cuda-model')
        with mock.patch.object(hardware.subprocess,'run',side_effect=[
                mock.Mock(stdout='00000000:01:00.0, NVIDIA GPU, 24576, 7000\n'),
                mock.Mock(stdout='00000000:01:00.0, 53, 6250\n')]):
            cards=hardware.devices({},{})
        self.assertEqual(cards[0]['name'],'NVIDIA GPU')
        self.assertEqual(cards[0]['models'][0]['used'],6250)
