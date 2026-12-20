import json
from pathlib import Path
import tempfile
from unittest import TestCase, mock

from ops import agents_panel, marketplace
from reactor import hardware, native, routing


class InstallTests(TestCase):
    def test_package(self):
        root = marketplace.REPO
        doc = json.loads((root/'manifest.json').read_text())
        self.assertEqual(doc['id'],agents_panel.PLUGIN_ID)
        self.assertEqual(doc['kinds'],['panel'])
        self.assertTrue((root/doc['entryPoints']['panel']).is_file())
        self.assertFalse((root/'plugin/manifest.json').exists())
        self.assertIn('%h/.config/omarchy/plugins/'+doc['id'], marketplace.unit_text())
        self.assertNotIn('/Projects/',marketplace.unit_text())
        with mock.patch.object(agents_panel,'REACTOR',root):
            self.assertFalse(agents_panel.install_settings())

    def test_install_reinstall_remove_with_mock_desktop(self):
        with tempfile.TemporaryDirectory() as d:
            home=Path(d)
            data=home/'data'
            cli=home/'.local/bin/reactorctl'
            unit=home/'.config/systemd/user'/marketplace.UNIT
            self.enterContext(mock.patch.multiple(marketplace,HOME=home,CHECKOUT=marketplace.REPO,
                                                   DATA=data,CLI=cli,SERVICE=unit))
            self.enterContext(mock.patch.object(agents_panel,'CLONE',home/'clone'))
            self.enterContext(mock.patch.object(agents_panel,'ensure_agents'))
            self.enterContext(mock.patch.object(marketplace.shutil,'which',return_value='/usr/bin/true'))
            self.enterContext(mock.patch.object(marketplace.os,'umask'))
            self.enterContext(mock.patch.dict(marketplace.os.environ, XDG_DATA_HOME=str(data)))
            run=self.enterContext(mock.patch.object(marketplace.subprocess,'run'))
            run.return_value.returncode=0
            with mock.patch.object(marketplace.sys,'argv',['setup','install']), \
                 mock.patch.object(marketplace,'preflight'):
                marketplace.main()
                self.assertEqual(unit.read_text(),marketplace.unit_text())
                self.assertEqual(cli.readlink(),marketplace.REPO/'reactorctl')
                key=(data/'private/api.key').read_bytes()
                marketplace.main()
                self.assertEqual(key,(data/'private/api.key').read_bytes())
            with mock.patch.object(marketplace.sys,'argv',['setup','remove']):
                unit.write_text('unrelated service')
                with self.assertRaises(SystemExit):
                    marketplace.main()
                self.assertEqual(unit.read_text(),'unrelated service')
                unit.write_text(marketplace.unit_text())
                marketplace.main()
                self.assertFalse(unit.exists())
                self.assertFalse(cli.is_symlink())
                self.assertTrue((data/'private/config.json').is_file())
                run.assert_any_call(('systemctl','--user','disable','--now',marketplace.UNIT),check=True)

    def test_first_run_preserves_data(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)/'data'
            config = marketplace.first_config('omarchy',None,None)
            marketplace.prepare(base,config)
            private = base/'private'
            self.assertEqual(private.stat().st_mode & 0o777,0o700)
            before = {p.name:p.read_bytes() for p in private.iterdir()}
            self.assertNotEqual(before['api.key'],before['pair.key'])
            marketplace.prepare(base,{'loader':'native'})
            self.assertEqual(before,{p.name:p.read_bytes() for p in private.iterdir()})
            (private/'api.key').unlink()
            (private/'api.key').symlink_to(private/'pair.key')
            with self.assertRaises(SystemExit):
                marketplace.prepare(base,config)

    def test_native_requires_both_engines(self):
        with self.assertRaises(SystemExit):
            marketplace.first_config('native','/usr/bin/true','/missing-swap')
        cfg=marketplace.first_config('native','/usr/bin/true','/usr/bin/true')
        self.assertTrue(cfg['autoDevices'])
        self.assertEqual(cfg['models'],[])
        self.assertEqual(cfg['devices'],{})

    def test_omarchy_first_run_auto(self):
        with mock.patch.object(native,'gpus',return_value=[]), \
             mock.patch.object(native,'omarchy_rows',return_value={'small':dict(id='small',role='omarchy',
                   tools=False,ctx=8192,rank=50,fits=True)}):
            pool=native.Pool(marketplace.first_config('omarchy',None,None))
            body=routing.validate(dict(model='auto',messages=[dict(role='user',content='Hello')]))
            self.assertEqual(routing.route_auto(body,pool.available(),{})[0],'small')


class DeviceTests(TestCase):
    def setUp(self):
        self.amd=dict(pci='0000:01:00.0',name='Radeon 7900',node='renderD192',chip='0x1002:0x1111',total=24000)
        self.intel=dict(pci='0000:00:02.0',name='Intel Iris Xe',node='renderD193',chip='0x8086:0x2222',total=0)
        self.nv=dict(pci='0000:44:00.0',name='GeForce RTX',node='renderD194',chip='0x10de:0x3333',total=16000)
        self.enterContext(mock.patch.object(hardware,'gpu_name',side_effect=lambda c,r,n:n))
        self.enterContext(mock.patch.object(hardware,'read',return_value=''))

    def mapping(self,out,cards):
        return native.device_map(out,cards,native.automatic_rules(out,cards))

    def test_vendor_pairs_and_fallback(self):
        out='Vulkan1: AMD Radeon 7900\nVulkan0: Intel Iris Xe\nROCm0: Radeon 7900\n'
        devices=[self.intel,self.amd]
        self.assertEqual(self.mapping(out,devices),dict(cpu='none',igpu='Vulkan0',gpu='ROCm0'))
        self.assertEqual(self.mapping(out,[self.intel]),dict(cpu='none',igpu='Vulkan0'))
        self.assertEqual(self.mapping(out,[]),dict(cpu='none'))
        self.assertEqual(self.mapping('',devices),dict(cpu='none'))
        self.assertEqual(self.mapping('CUDA1: NVIDIA GeForce RTX',[self.nv]),dict(cpu='none',gpu='CUDA1'))
        self.assertEqual(self.mapping(out,[self.nv]),dict(cpu='none'))

    def test_duplicate_and_ambiguous_cards(self):
        gpu=dict(self.nv,pci='0000:55:00.0')
        self.assertEqual(self.mapping('CUDA0: NVIDIA GeForce RTX',[self.nv,gpu]),dict(cpu='none'))
        self.assertEqual(self.mapping('CUDA0: NVIDIA GeForce RTX\nCUDA1: NVIDIA GeForce RTX',[self.nv]),dict(cpu='none'))
        self.assertEqual(self.mapping('Vulkan0: Software rasterizer',[self.amd]),dict(cpu='none'))
