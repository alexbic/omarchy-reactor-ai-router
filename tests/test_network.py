import asyncio
import json
import socket
from pathlib import Path
import runpy
import tempfile
from unittest import IsolatedAsyncioTestCase, mock

from aiohttp.test_utils import make_mocked_request

from reactor import access, app, native, network
from reactor.routing import Rejected
from reactor.tunnels import Tunnel


class NetworkCase(IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'network.json'
        access.write_profile(self.path.parent, 'network')
        self.tcp = self.enterContext(mock.patch.object(network.web, 'TCPSite'))
        self.tcp.return_value.start = mock.AsyncMock()
        self.socksite = self.enterContext(mock.patch.object(network.web, 'SockSite'))
        self.socksite.return_value.start = mock.AsyncMock()
        self.net = self.instance()

    def instance(self):
        async def handler(request):
            return network.web.Response()
        net = network.Network(self.path, 'a'*40, 19482, enabled=True)
        net.configure(handler, handler, network.web.middleware(mock.AsyncMock()), handler)
        self.addAsyncCleanup(net.change, 'network-off', '')
        return net

    def reactor(self):
        root = self.path.parent
        for name, char in [('api', 'a'), ('pair', 'b')]:
            (root / (name + '.key')).write_text(char * 40)
        self.enterContext(mock.patch.multiple(app, PRIVATE=root, RUN=root, gpus=lambda: []))
        with mock.patch.object(native, 'topology', return_value=[]):
            reactor = app.Reactor({})
        reactor.rows = mock.Mock(return_value={})
        reactor.agents.publish = mock.Mock(return_value=True)
        self.addAsyncCleanup(reactor.network.change, 'network-off', '')
        return reactor

    async def control(self, reactor, action, value=''):
        data = dict(action=action, value=value, generation=reactor.generation)
        req = mock.Mock(method='POST', path='/action', json=mock.AsyncMock(return_value=data))
        return await app.errors(req, reactor.control)


class NetworkTests(NetworkCase):
    async def test_remote_models_requires_exactly_one_authorization(self):
        reactor = self.reactor()
        net = reactor.network
        await net.change('network-on', 'proxy:https://api.example/v1')
        valid = 'Bearer ' + net.token()

        async def models(*values):
            headers = list(zip(('Authorization', 'aUtHoRiZaTiOn'), values))
            req = make_mocked_request('GET', '/v1/models', headers=headers, app=net.runner.app)
            return await app.errors(req, reactor.models)

        self.assertEqual((await models(valid)).status, 200)
        for values in ((valid, valid), (valid, 'Bearer wrong'), ('Bearer wrong', valid)):
            response = await models(*values)
            self.assertEqual(response.status, 401)
            self.assertNotIn(net.token().encode(), response.body)

    async def test_unpublished_proxy_is_closed_and_never_restarts(self):
        reactor = self.reactor()
        net = reactor.network
        status = self.path.parent / 'status.json'
        reactor.publish()
        writes = []

        def fail(path, data):
            self.assertEqual(path, status)
            writes.append((json.loads(data)['network']['active'], net.lock.locked()))
            raise OSError('synthetic-private-detail')

        with mock.patch.object(app, 'atomic', side_effect=fail), self.assertLogs(network.log, 'WARNING') as logs:
            response = await self.control(reactor, 'network-on', 'proxy:https://api.example/v1')
        self.assertEqual(response.status, 503)
        self.assertNotIn(b'synthetic-private-detail', response.body)
        self.assertNotIn('synthetic-private-detail', str(logs.output))
        self.assertFalse(net.listeners)
        self.assertIsNone(self.tcp.call_args.args[0].server)
        self.assertEqual(writes, [(True, True), (False, True)])
        self.assertTrue(reactor._removal_pending)
        self.assertEqual((await self.control(reactor, 'network-read')).status, 403)
        await net.stop()
        fresh = self.instance()
        await fresh.load()
        self.assertFalse(fresh.status()['active'])
        self.tcp.assert_called_once()

    async def test_watch_publishes_local_status_after_cleanup(self):
        reactor = self.reactor()
        net = reactor.network
        status = self.path.parent / 'status.json'
        with mock.patch.object(network, 'CHECK_INTERVAL', 0):
            await net.change('network-on', self.vpn())
            self.assertTrue(json.loads(status.read_text())['network']['active'])
            self.discovery.return_value = []
            await asyncio.wait_for(net.watcher, 1)
        self.assertEqual(json.loads(status.read_text())['network'], self.net.status())
        self.assertEqual(reactor.agents.publish.call_count, 2)

    async def test_only_normal_service_exit_preserves_proxy(self):
        for failure in ('startup', 'shutdown', None):
            with self.subTest(failure=failure):
                await self.check_service_exit(failure)

    async def check_service_exit(self, failure):
        self.tcp.reset_mock()
        reactor = self.reactor()
        await self.net.change('network-on', 'proxy:https://api.example/v1')
        token = self.net.token()
        await self.net.stop()
        reactor.pool.start = mock.AsyncMock()
        reactor.pool.stop = mock.AsyncMock()
        reactor.sources.load = mock.Mock()
        reactor.refresh_devices = mock.AsyncMock()
        if failure == 'startup':
            reactor.refresh_devices.side_effect = RuntimeError(failure)
        elif failure == 'shutdown':
            reactor.pool.stop.side_effect = RuntimeError(failure)
        with mock.patch.object(asyncio.get_running_loop(), 'add_signal_handler', side_effect=lambda sig, stop: stop()), \
                mock.patch.object(app.web, 'UnixSite') as unix, mock.patch.object(app.aiohttp, 'ClientSession'), \
                mock.patch('builtins.print'):
            unix.return_value.start = mock.AsyncMock()
            if failure:
                with self.assertRaisesRegex(RuntimeError, failure):
                    await reactor.serve()
            else:
                await reactor.serve()
        self.assertEqual(self.tcp.call_count, 3)  # initial, service loopback, restored proxy
        fresh = self.instance()
        await fresh.load()
        if failure:
            self.assertFalse(fresh.status()['active'])
        else:
            self.assertEqual(fresh.token(), token)

    async def test_vpn_loss_with_unwritable_state_does_not_reopen(self):
        target = self.vpn()
        await self.net.change('network-on', target)
        await self.net.change('network-rotate', '')
        self.discovery.return_value = []
        with mock.patch.object(network, 'CHECK_INTERVAL', 0), \
                mock.patch.object(network, 'atomic', side_effect=OSError('test-secret')):
            await asyncio.wait_for(self.net.watcher, 1)
        self.assert_local()
        self.discovery.return_value = [self.link]
        fresh = self.instance()
        await fresh.load()
        self.assertFalse(fresh.status()['active'])
        self.socksite.assert_called_once()

    async def test_off_revokes_restart_even_with_a_pending_clean_stop(self):
        for pending in (False, True):
            with self.subTest(pending=pending):
                await self.net.change('network-on', 'proxy:https://api.example/v1')
                if pending:
                    await self.net.stop()
                    await self.net.change('network-off', '')
                else:
                    with mock.patch.object(network, 'atomic', side_effect=OSError):
                        await self.net.change('network-off', '')
                await self.net.stop()
                fresh = self.instance()
                await fresh.load()
                self.assertFalse(fresh.status()['active'])

    async def load_with_unreadable_grant(self):
        target = 'proxy:https://api.example/v1'
        await self.net.change('network-on', target)
        await self.net.stop()
        fresh = self.instance()
        with mock.patch.object(Path, 'read_text', side_effect=OSError):
            await fresh.load()
        self.assertEqual(fresh.salt, '')
        self.assertEqual(json.loads(self.path.read_text())['target'], target)
        return fresh

    async def test_off_revokes_restart_after_load_read_error(self):
        fresh = await self.load_with_unreadable_grant()
        await fresh.change('network-off', '')
        later = self.instance()
        await later.load()
        self.assertFalse(later.status()['active'])
        self.tcp.assert_called_once()

    async def test_off_rejects_failed_revocation_after_load_read_error(self):
        fresh = await self.load_with_unreadable_grant()
        with mock.patch.object(Path, 'unlink', side_effect=PermissionError('test-secret')), \
                self.assertNoLogs('reactor.network'), \
                self.assertRaisesRegex(Rejected, '^address_unavailable$'):
            await fresh.change('network-off', '')
        self.assertFalse(fresh.status()['active'])
        self.assertTrue(json.loads(self.path.read_text())['target'])

    async def test_only_clean_stop_arms_one_restart(self):
        target = self.vpn()
        await self.net.change('network-on', target)
        self.assertEqual(json.loads(self.path.read_text()), dict(target='', salt=self.net.salt))
        await self.net.change('network-rotate', '')
        token = self.net.token()
        self.assertEqual(json.loads(self.path.read_text()), dict(target='', salt=self.net.salt))
        await self.net.stop()
        self.assertEqual(json.loads(self.path.read_text())['target'], target)
        observed = []

        def probe(name):
            observed.append(json.loads(self.path.read_text())['target'])
            return [self.link]

        self.discovery.side_effect = probe
        fresh = self.instance()
        await fresh.load()
        self.assertEqual(fresh.token(), token)
        self.assertTrue(observed)
        self.assertFalse(any(observed))
        # Simulate process loss without calling stop on the restored listener.
        after_crash = self.instance()
        await after_crash.load()
        self.assertFalse(after_crash.status()['active'])
        self.assertEqual(self.socksite.call_count, 2)

    def vpn(self, ip='10.1.2.3'):
        self.link = Tunnel('office', ip, 'WireGuard', 9)
        self.discovery = self.enterContext(mock.patch.object(network, 'discover', return_value=[self.link]))
        self.socket = self.enterContext(mock.patch.object(network, 'socket', create=True))
        for key in ('AF_INET', 'AF_INET6', 'SOCK_STREAM', 'SOL_SOCKET', 'SO_BINDTODEVICE',
                    'IPPROTO_IPV6', 'IPV6_V6ONLY', 'SO_REUSEADDR'):
            setattr(self.socket, key, getattr(socket, key))
        self.socket.if_nametoindex.return_value = self.link.index
        self.sock = self.socket.socket.return_value
        self.sock.getsockopt.return_value = b'office\0'
        return 'vpn:office:' + ip

    async def test_vpn_address_and_device_required(self):
        target = self.vpn()
        for value in ['vpn:wg0:10.1.2.3', 'vpn:office:10.1.2.4', 'vpn:office:0.0.0.0',
                      'vpn:office:::', 'vpn:office:10.1.2.3/32', 'vpn:office:10.1.2.3:22']:
            with self.subTest(value=value), self.assertRaises(Rejected):
                await self.net.change('network-on', value)
        self.socket.socket.assert_not_called()
        await self.net.change('network-on', target)
        self.socket.socket.assert_called_once_with(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt.assert_any_call(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b'office\0')
        self.sock.bind.assert_called_once_with(('10.1.2.3', 19482))
        self.socksite.assert_called_once_with(self.net.runner, self.sock)
        self.tcp.assert_not_called()
        self.assertEqual(self.net.status(), dict(active=True, mode='vpn', bind='10.1.2.3',
            lastBind='10.1.2.3', port=19482, url='http://10.1.2.3:19482/v1', interface='office',
            suffix=self.net.token()[-6:], bindings=[dict(name='office', ip='10.1.2.3',
                kind='WireGuard', url='http://10.1.2.3:19482/v1')]))
        token = self.net.token()
        await self.net.stop()
        await self.net.load()
        self.assertEqual(self.net.token(), token)
        self.assertEqual(self.net.status()['mode'], 'vpn')
        await self.net.stop()
        self.discovery.return_value = [self.link._replace(name='other')]
        await self.net.load()
        self.assert_local()
        self.assertEqual(self.socksite.call_count, 2)

    async def test_vpn_ipv6_is_v6_only(self):
        await self.net.change('network-on', self.vpn('fd00::4'))
        self.socket.socket.assert_called_once_with(socket.AF_INET6, socket.SOCK_STREAM)
        self.sock.setsockopt.assert_any_call(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        self.sock.setsockopt.assert_any_call(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b'office\0')
        self.sock.bind.assert_called_once_with(('fd00::4', 19482))
        self.assertEqual(self.net.status()['url'], 'http://[fd00::4]:19482/v1')

    async def test_device_bind_failure_no_fallback_even_after_restart(self):
        await self.net.change('network-on', 'proxy:https://api.example/v1')
        target = self.vpn()
        self.sock.setsockopt.side_effect = PermissionError
        with self.assertRaisesRegex(Rejected, 'address_unavailable'):
            await self.net.change('network-on', target)
        self.sock.close.assert_called_once()
        self.sock.bind.assert_not_called()
        self.socksite.assert_not_called()
        await self.net.load()
        self.tcp.assert_called_once()
        self.assert_local()

    async def test_changed_index_or_address_during_bind_is_rejected(self):
        target = self.vpn()
        self.socket.if_nametoindex.side_effect = [9, 11]
        with self.assertRaises(Rejected):
            await self.net.change('network-on', target)
        self.assert_local()
        self.socket.if_nametoindex.side_effect = None
        self.discovery.side_effect = [[self.link], []]
        with self.assertRaises(Rejected):
            await self.net.change('network-on', target)
        self.socksite.assert_not_called()
        self.tcp.assert_not_called()
        self.assert_local()

    async def test_running_vpn_loss_closes_and_does_not_rearm(self):
        target = self.vpn()
        self.enterContext(mock.patch.object(network, 'CHECK_INTERVAL', 0.005, create=True))
        for loss in ('address', 'ifindex', 'device', 'query'):
            with self.subTest(loss=loss):
                self.discovery.return_value = [self.link]
                self.discovery.side_effect = None
                self.socket.if_nametoindex.return_value = self.link.index
                await self.net.change('network-on', target)
                assert self.net.runner is not None
                req = mock.Mock(app=self.net.runner.app)
                header = ('Bearer ' + self.net.token()).encode()
                self.net.authorize(req, header)
                if loss == 'address':
                    self.discovery.return_value = [self.link._replace(ip='10.1.2.4')]
                elif loss == 'ifindex':
                    self.discovery.return_value = [self.link._replace(index=11)]
                elif loss == 'device':
                    self.socket.if_nametoindex.return_value = 11
                else:
                    self.discovery.side_effect = OSError
                for _ in range(50):
                    if not self.net.runner:
                        break
                    await asyncio.sleep(0.01)
                self.assert_local()
                with self.assertRaises(Rejected):
                    self.net.authorize(req, header)
                self.discovery.side_effect = None
                self.discovery.return_value = [self.link]
                self.socket.if_nametoindex.return_value = self.link.index
                await self.net.load()
                self.assert_local()
        self.tcp.assert_not_called()

    async def test_stop_rechecks_tunnel_even_before_first_watch(self):
        await self.net.change('network-on', self.vpn())
        self.discovery.return_value = [self.link._replace(index=11)]
        await self.net.stop()
        self.discovery.return_value = [self.link]
        fresh = self.instance()
        await fresh.load()
        self.assertFalse(fresh.status()['active'])
        self.socksite.assert_called_once()

    async def test_stop_cannot_override_detected_loss_waiting_for_lock(self):
        await self.net.change('network-on', self.vpn())
        detected = asyncio.Event()

        async def lose(vpn):
            detected.set()
            raise OSError

        async with self.net.lock:
            with mock.patch.object(network, 'CHECK_INTERVAL', 0), mock.patch.object(self.net, '_verify', lose):
                await asyncio.wait_for(detected.wait(), 1)
            # Probe is healthy again, but the watcher already observed a loss.
            await self.net.stop()
        fresh = self.instance()
        await fresh.load()
        self.assertFalse(fresh.status()['active'])
        self.socksite.assert_called_once()

    async def test_refused_switch_does_not_restore_previous_target(self):
        await self.net.change('network-on', 'proxy:https://api.example/v1')
        target = self.vpn()
        self.discovery.return_value = []
        with self.assertRaises(Rejected):
            await self.net.change('network-on', target)
        await self.net.stop()
        fresh = self.instance()
        await fresh.load()
        self.assertFalse(fresh.status()['active'])
        self.tcp.assert_called_once()

    async def test_pending_watch_cannot_close_replacement(self):
        target = self.vpn()
        self.enterContext(mock.patch.object(network, 'CHECK_INTERVAL', 0.005, create=True))
        await self.net.change('network-on', target)
        assert self.net.runner is not None
        old = mock.Mock(app=self.net.runner.app)
        header = ('Bearer ' + self.net.token()).encode()
        async with self.net.lock:
            change = asyncio.create_task(self.net.change('network-on', 'proxy:https://api.example/v1'))
            self.discovery.return_value = []
            await asyncio.sleep(0.05)
        await asyncio.wait_for(change, 1)
        await asyncio.sleep(0.02)
        self.assertEqual(self.net.status()['mode'], 'proxy')
        with self.assertRaises(Rejected):
            self.net.authorize(old, header)

    async def test_wrong_socket_device_is_rejected_before_listen(self):
        target = self.vpn()
        self.sock.getsockopt.return_value = b'eth0\0'
        with self.assertRaises(Rejected):
            await self.net.change('network-on', target)
        self.sock.close.assert_called_once()
        self.socksite.assert_not_called()
        self.assert_local()

    async def test_disappeared_target_does_not_reopen_on_a_later_boot(self):
        await self.net.change('network-on', self.vpn())
        await self.net.stop()
        self.discovery.return_value = []
        await self.net.load()
        self.assert_local()
        self.discovery.return_value = [self.link]
        await self.net.load()
        self.assert_local()

    async def test_revalidating_missing_link_closes_immediately(self):
        target = self.vpn()
        await self.net.change('network-on', target)
        self.discovery.return_value = []
        with self.assertRaises(Rejected):
            await self.net.change('network-on', target)
        self.assert_local()

    async def test_invalid_listener_ports_fail_before_site_creation(self):
        for port in (True, 0, -1, 65536, '19482'):
            self.net.port = port
            with self.subTest(port=port), self.assertRaises(Rejected):
                await self.net.change('network-on', 'proxy:https://api.example/v1')
        self.tcp.assert_not_called()

    def assert_local(self):
        self.assertEqual(self.net.status(), dict(active=False, mode='local', port=19482,
            bind='', lastBind='', url='', interface='', suffix=''))

    async def test_default_and_legacy_never_listen(self):
        await self.net.load()
        await self.net.change('network-off', '')
        self.assertFalse(self.path.exists())
        for value in ('0.0.0.0', '192.0.2.10', '127.0.0.1', '::', '::1', 'localhost', '',
                      '0.0.0.0:22', 'https://api.example/v1', 'vpn:wg0', 'vpn::10.0.0.1'):
            with self.subTest(value=value):
                with self.assertRaises(Rejected):
                    await self.net.change('network-on', value)
                self.path.write_text(json.dumps(dict(bind=value, lastBind=value, salt='a'*64)))
                await self.net.load()
                self.assert_local()
        self.tcp.assert_not_called()
        self.socksite.assert_not_called()

    async def test_proxy_loopback_only_and_restart(self):
        for url in ('https://api.example/v1', 'https://api-2.example:8443/v1',
                    'https://192.0.2.12/v1', 'https://[2001:db8::1]:443/v1'):
            await self.net.change('network-on', 'proxy:' + url)
            self.tcp.assert_called_with(self.net.runner, '127.0.0.1', 19482)
            assert self.net.runner is not None
            self.assertTrue(self.net.runner.app[network.EXTERNAL])
            expected = dict(active=True, mode='proxy', bind='127.0.0.1', lastBind='127.0.0.1',
                            port=19482, url=url, interface='', suffix=self.net.token()[-6:])
            self.assertEqual(self.net.status(), expected)
            await self.net.stop()
            await self.net.load()
            self.assertEqual(self.net.status(), expected)
            await self.net.change('network-off', '')
            await self.net.load()
            self.assert_local()
        self.socksite.assert_not_called()

    async def test_proxy_malformed_urls_never_open_port(self):
        bad = ['http://a/v1', 'https://a', 'https:///v1', 'https://a/v1/', 'https://a/x/v1',
               'https://a/v1?', 'https://a/v1#', 'https://a/v1?q=x', 'https://a/v1#bad',
               'https://a/v1\n', ' https://a/v1', 'https://a\tb/v1', 'https://a/v1 ',
               'https://user:p@host/v1', 'https://@host/v1', 'https://a:0/v1',
               'https://a:65536/v1', 'https://a:/v1', 'https://a:foo/v1', 'https://a..b/v1',
               'https://999.0.0.1/v1', 'https://-host/v1', 'https://foo_bar/v1',
               'https://::1/v1', 'https://[::1]hidden/v1', 'https://[fe80::1%25lo]/v1',
               'https://0.0.0.0/v1', 'https://[::]/v1', 'https://a%2fb/v1', 'https://a\\b/v1']
        for url in bad:
            with self.subTest(url=url), self.assertRaises(Rejected):
                await self.net.change('network-on', 'proxy:' + url)
        self.tcp.assert_not_called()
        self.assert_local()

    async def test_copy_regenerate_revoke(self):
        await self.net.change('network-on', 'proxy:https://api.example/v1')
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

        with self.assertRaises(Rejected):
            await self.net.change('network-rotate', '')

    async def test_failed_grant_consumption_never_probes_or_listens(self):
        await self.net.change('network-on', self.vpn())
        await self.net.stop()
        self.discovery.reset_mock()
        fresh = self.instance()
        with mock.patch.object(network, 'atomic', side_effect=OSError('test-secret')), \
                self.assertLogs('reactor.network', level='WARNING') as logs:
            await fresh.load()
        self.assertNotIn('test-secret', str(logs.output))
        self.assertFalse(fresh.status()['active'])
        self.discovery.assert_not_called()
        later = self.instance()
        await later.load()
        self.assertFalse(later.status()['active'])
        self.socksite.assert_called_once()

    async def test_write_failures_leave_no_restart_and_log_no_secrets(self):
        target = 'proxy:https://api.example/v1'
        for step in ('enable', 'rotate', 'stop'):
            with self.subTest(step=step):
                if step != 'enable':
                    await self.net.change('network-on', target)
                with mock.patch.object(network, 'atomic', side_effect=OSError('test-secret')), \
                        self.assertLogs('reactor.network', level='WARNING') as logs:
                    if step == 'stop':
                        await self.net.stop()
                    else:
                        with self.assertRaises(Rejected):
                            if step == 'rotate':
                                await self.net.change('network-rotate', '')
                            else:
                                await self.net.change('network-on', target)
                self.assertNotIn('test-secret', str(logs.output))
                self.assertNotIn(target, str(logs.output))
                self.assert_local()
                await self.net.stop()
                fresh = self.instance()
                await fresh.load()
                self.assertFalse(fresh.status()['active'])

    async def test_boot_failure_never_widens_bind(self):
        await self.net.change('network-on', 'proxy:https://api.example/v1')
        await self.net.stop()
        self.tcp.reset_mock()
        self.tcp.return_value.start.side_effect = OSError
        await self.net.load()
        self.tcp.assert_called_once_with(mock.ANY, '127.0.0.1', 19482)
        self.assert_local()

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
