import json
from pathlib import Path
import runpy
import tempfile
from unittest import IsolatedAsyncioTestCase, mock

from reactor import network
from reactor.routing import Rejected


class NetworkTests(IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'network.json'
        self.net=network.Network(self.path,'a'*40,19482)

    async def test_default_and_addresses(self):
        await self.net.load()
        self.assertFalse(self.net.status()['active'])
        self.assertFalse(self.path.exists())
        for value in ['127.0.0.1','255.255.255.255','::1','localhost','0.0.0.0:22','aaa']:
            with self.assertRaises(Rejected):
                await self.net.change('network-on',value)
        with mock.patch.object(network.asyncio,'to_thread',return_value=[]):
            with self.assertRaisesRegex(Rejected,'address_unavailable'):
                await self.net.change('network-on','192.0.2.10')
        self.assertFalse(self.path.exists())

    async def test_copy_regenerate_revoke(self):
        async def start(bind):
            self.net.runner=mock.Mock(cleanup=mock.AsyncMock())
        self.net.start=start
        await self.net.change('network-on','0.0.0.0')
        req=mock.Mock(app=self.net.runner.app)
        token=self.net.token()
        self.assertNotIn(token,self.path.read_text()+json.dumps(self.net.status()))
        self.assertEqual(self.path.stat().st_mode & 0o777,0o600)
        header=('Bearer '+token).encode()
        self.assertTrue(self.net.authorize(req,header).startswith('client-net-'))
        for credential in [b'',b'Bearer '+b'a'*40,b'Bearer rct_example']:
            with self.assertRaises(Rejected):
                self.net.authorize(req,credential)
        await self.net.change('network-rotate','')
        with self.assertRaises(Rejected):
            self.net.authorize(req,header)
        replacement=self.net.token()
        self.assertNotEqual(token,replacement)
        await self.net.stop()
        await self.net.load()
        self.assertEqual(self.net.token(),replacement)
        await self.net.change('network-off','')
        await self.net.load()
        self.assertFalse(self.net.status()['active'])

    async def test_remember_address_without_reopening_port(self):
        ip='192.0.2.19'
        self.net.save(ip,'c'*64)
        await self.net.change('network-off','')
        restored=network.Network(self.path,'a'*40,19482)
        with mock.patch.object(restored,'start') as start:
            await restored.load()
            start.assert_not_awaited()
            self.assertFalse(restored.status()['active'])
            self.assertEqual(restored.status()['bind'],'')
            self.assertEqual(restored.status()['lastBind'],ip)
            with mock.patch.object(network.asyncio,'to_thread',return_value=[]):
                with self.assertRaisesRegex(Rejected,'address_unavailable'):
                    await restored.change('network-on',restored.status()['lastBind'])
            start.assert_not_awaited()
            self.assertEqual(restored.status()['lastBind'],ip)

    async def test_legacy_bind_is_remembered(self):
        self.path.write_text(json.dumps(dict(bind='192.0.2.2',salt='a'*64)))
        with mock.patch.object(self.net,'start') as start:
            await self.net.load()
            start.assert_awaited_once_with('192.0.2.2')
        await self.net.change('network-off','')
        self.assertEqual(self.net.status()['lastBind'],'192.0.2.2')

    async def test_boot_failure_never_widens_bind(self):
        self.net.save('192.0.2.19','a'*64)
        with mock.patch.object(self.net,'start',side_effect=OSError) as start:
            await self.net.load()
            start.assert_awaited_once_with('192.0.2.19')
            self.assertFalse(self.net.status()['active'])

    def test_wired_interface_detection(self):
        wired=runpy.run_path(str(Path(__file__).resolve().parents[1]/'reactorctl'))['wired_interface']
        root=self.path.parent
        for name in ('eth0','enp195s0','office','wlan0','modem','docker0','bond0','zt0','veth0','br-test'):
            dev=root/name
            dev.mkdir()
            (dev/'type').write_text('512' if name=='modem' else '1')
            if name in ('eth0','enp195s0','office','wlan0','modem'):
                (dev/'device').mkdir()
            if name=='wlan0':
                (dev/'phy80211').mkdir()
            if name=='bond0':
                (dev/'bonding').mkdir()
            self.assertEqual(wired(name,root),name in ('eth0','enp195s0','office','bond0'),name)
        self.assertFalse(wired('missing',root))

    def test_copy_no_secret_in_cli(self):
        fn=runpy.run_path(str(Path(__file__).resolve().parents[1]/'reactorctl'))['copy_network_token']
        control=mock.Mock(side_effect=[{'token':'rnet_secret'},{'version':'test'}])
        with mock.patch.dict(fn.__globals__,control=control),mock.patch('subprocess.run') as run:
            result=fn('id')
            self.assertEqual(result,{'version':'test'})
            self.assertEqual(run.call_args.kwargs['input'],b'rnet_secret')
            self.assertNotIn('rnet_secret',str(run.call_args.args))
