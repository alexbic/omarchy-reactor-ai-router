import asyncio
import io
import json
from pathlib import Path
import runpy
import socket
import sys
from types import SimpleNamespace
from unittest import mock

from multidict import CIMultiDict

from reactor import app, network
from reactor.routing import Rejected
from reactor.tunnels import Tunnel
from test_network import NetworkCase


A = 'vpn:office:10.1.2.3'
B = 'vpn:remote:fd00::4'
PROXY = 'proxy:https://api.example/v1'


class MultiVPNTests(NetworkCase):
    def setUp(self):
        super().setUp()
        self.links: list[Tunnel | SimpleNamespace] = [
            Tunnel('office', '10.1.2.3', 'WireGuard', 9),
            Tunnel('remote', 'fd00::4', 'WireGuard', 10),
        ]
        self.discovery = self.enterContext(mock.patch.object(network, 'discover', side_effect=self.lookup))
        self.socket = self.enterContext(mock.patch.object(network, 'socket', wraps=socket))
        for key in ('AF_INET', 'AF_INET6', 'SOCK_STREAM', 'SOL_SOCKET', 'SO_BINDTODEVICE',
                    'IPPROTO_IPV6', 'IPV6_V6ONLY', 'SO_REUSEADDR'):
            setattr(self.socket, key, getattr(socket, key))
        self.socket.if_nametoindex.side_effect = lambda name: self.lookup(name)[0].index
        self.socket.socket.side_effect = self.new_socket

    def lookup(self, name=None):
        return [link for link in self.links if name is None or link.name == name]

    @staticmethod
    def new_socket(*args):
        sock = mock.Mock(spec=socket.socket)
        sock.getsockopt.side_effect = lambda *a: sock.setsockopt.call_args_list[0].args[2]
        return sock

    def auth(self, req, token):
        return self.net.authorize(req, ('Bearer ' + token).encode())

    async def test_add_write_error_after_replace_keeps_only_confirmed_listener(self):
        reactor = self.reactor()
        net = reactor.network
        status = self.path.parent / 'status.json'
        self.assertEqual((await self.control(reactor, 'network-add', A)).status, 200)
        first = net.primary
        header = ('Bearer ' + net.token()).encode()
        atomic = app.atomic

        def write(path, data):
            atomic(path, data)
            self.assertEqual(path, status)
            if len(json.loads(data)['network']['bindings']) == 2:
                raise OSError('synthetic-private-detail')

        with mock.patch.object(app, 'atomic', side_effect=write):
            response = await self.control(reactor, 'network-add', B)
        self.assertEqual(response.status, 503)
        self.assertNotIn(header[7:], response.body + status.read_bytes() + self.path.read_bytes())
        runner, sock = self.socksite.call_args.args
        with self.assertRaises(Rejected):
            net.authorize(SimpleNamespace(app=runner.app), header)
        self.assertIsNone(runner.server)
        sock.close.assert_called_once()
        self.assertIs(net.primary, first)
        self.assertFalse(first.watcher.done())
        self.assertTrue(net.authorize(SimpleNamespace(app=first.runner.app), header))
        self.assertEqual(json.loads(status.read_text())['network'], net.status())
        await net.stop()
        fresh = self.instance()
        await fresh.load()
        self.assertEqual(list(fresh.listeners), [A])
        self.assertTrue(fresh.authorize(SimpleNamespace(app=fresh.runner.app), header))

    async def test_add_dual_stack_rotate_and_remove_first(self):
        await self.net.change('network-add', A)
        token = self.net.token()
        await self.net.change('network-add', B)
        (runner4, v4), (runner6, v6) = [call.args for call in self.socksite.call_args_list]
        self.assertIsNot(runner4.app, runner6.app)
        req4, req6 = [SimpleNamespace(app=r.app) for r in (runner4, runner6)]
        for req in (req4, req6):
            self.assertTrue(req.app[network.EXTERNAL])
            self.assertTrue(self.auth(req, token))
        for sock, link in zip((v4, v6), self.links):
            sock.bind.assert_called_once_with((link.ip, 19482))
            sock.setsockopt.assert_any_call(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, link.name.encode() + b'\0')
        v6.setsockopt.assert_any_call(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        self.tcp.assert_not_called()
        self.assertEqual(self.net.status()['bindings'], [
            dict(name='office', ip='10.1.2.3', kind='WireGuard', url='http://10.1.2.3:19482/v1'),
            dict(name='remote', ip='fd00::4', kind='WireGuard', url='http://[fd00::4]:19482/v1')])
        self.assertEqual(self.net.status()['interface'], 'office')
        await self.net.change('network-rotate', '')
        for req in (req4, req6):
            with self.assertRaises(Rejected):
                self.auth(req, token)
            self.assertTrue(self.auth(req, self.net.token()))
        await self.net.change('network-remove', A)
        self.assertEqual(self.net.status()['interface'], 'remote')
        self.assertEqual(self.net.status()['url'], 'http://[fd00::4]:19482/v1')
        with self.assertRaises(Rejected):
            self.auth(req4, self.net.token())
        self.assertTrue(self.auth(req6, self.net.token()))
        self.assertIsNone(runner4.server)
        await self.net.change('network-remove', B)
        self.assertEqual(self.net.status()['mode'], 'local')
        self.assertIsNone(runner6.server)

    async def test_reject_unsafe_or_ambiguous_probe_and_keep_sibling(self):
        await self.net.change('network-add', A)
        first = self.net.runner
        for ip in ('::', '0.0.0.0', '::ffff:0:0', '127.0.0.1', '::1', 'ff02::1', 'fd00::4%other'):
            self.links[1] = self.links[1]._replace(ip=ip)
            with self.subTest(ip=ip), self.assertRaises(Rejected):
                await self.net.change('network-add', 'vpn:remote:' + ip)
        self.links[1] = self.links[1]._replace(ip='fd00::4')
        self.links.append(self.links[1]._replace(index=3))
        with self.assertRaises(Rejected):
            await self.net.change('network-add', B)
        self.links.pop()
        for name in ('lo', '.', 'bad\x00other', 'too-long-to-be-an-iface', '*', 'a/b'):
            self.links[1] = self.links[1]._replace(name=name)
            with self.subTest(name=name), self.assertRaises(Rejected):
                await self.net.change('network-add', 'vpn:' + name + ':fd00::4')
        self.assertIs(self.net.runner, first)
        self.socket.socket.assert_called_once()

    async def test_refused_edits_never_reset_siblings_or_mix_modes(self):
        await self.net.change('network-on', A)
        before = self.net.status()
        for action, target in [('network-add', A), ('network-remove', B), ('network-add', PROXY),
                               ('network-add', 'vpn:office:fd00::4'), ('network-remove', '')]:
            with self.subTest(action=action, target=target), self.assertRaises(Rejected):
                await self.net.change(action, target)
            self.assertEqual(self.net.status(), before)
        bad = self.new_socket()
        bad.getsockopt.side_effect = lambda *args: b'other\0'
        self.socket.socket.side_effect = [bad]
        with self.assertRaises(Rejected):
            await self.net.change('network-add', B)
        bad.close.assert_called_once()
        self.assertEqual(self.net.status(), before)
        self.socket.socket.side_effect = self.new_socket
        await self.net.change('network-add', B)
        await self.net.change('network-on', B)
        self.assertEqual([b['name'] for b in self.net.status()['bindings']], ['remote'])
        await self.net.change('network-on', PROXY)
        before = self.net.status()
        for action in ('network-add', 'network-remove'):
            for target in (A, PROXY):
                with self.assertRaises(Rejected):
                    await self.net.change(action, target)
                self.assertEqual(self.net.status(), before)
        self.tcp.assert_called_once_with(self.net.runner, '127.0.0.1', 19482)

    async def test_moved_ip_cannot_be_added_until_old_socket_closes(self):
        await self.net.change('network-add', B)
        old = self.net.primary
        moved = 'vpn:office:fd00::4'
        self.links = [self.links[0]._replace(ip='fd00::4')]
        with self.assertRaises(Rejected):
            await self.net.change('network-add', moved)
        self.assertIs(self.net.primary, old)
        self.socket.socket.assert_called_once()
        await self.net.change('network-remove', B)
        await self.net.change('network-add', moved)
        self.assertEqual(self.net.status()['interface'], 'office')

    async def test_moved_ip_remains_reserved_while_lost_socket_drains(self):
        with mock.patch.object(network, 'CHECK_INTERVAL', 0.005):
            await self.net.change('network-add', A)
            old = self.net.primary
            entered, finish = asyncio.Event(), asyncio.Event()
            close = old.close

            async def delayed():
                entered.set()
                await finish.wait()
                await close()

            old.close = delayed
            self.links = [self.links[1]._replace(ip='10.1.2.3')]
            try:
                await asyncio.wait_for(entered.wait(), 1)
                self.assertFalse(self.net.listeners)
                with self.assertRaises(Rejected):
                    await self.net.change('network-add', 'vpn:remote:10.1.2.3')
                self.socket.socket.assert_called_once()
            finally:
                finish.set()
                await asyncio.wait_for(old.watcher, 1)
            await self.net.change('network-add', 'vpn:remote:10.1.2.3')
            self.assertEqual(self.net.status()['interface'], 'remote')

    async def test_activation_rechecks_ip_after_concurrent_site_starts(self):
        other = self.links[1]._replace(ip='10.1.2.3')
        self.links[1] = other
        grants = [network._grant(A, self.links[0]), network._grant('vpn:remote:10.1.2.3', other)]
        self.path.write_text(json.dumps(dict(target=A, salt='a' * 64, bindings=grants)))
        # Bypass the file guard to exercise the independent post-bind guard.
        with mock.patch.object(network, '_grants', return_value=grants):
            await self.net.load()
        self.assertEqual(len(self.net.listeners), 1)
        self.assertEqual(self.socksite.call_count, 2)
        for call in self.socksite.call_args_list:
            runner, sock = call.args
            if runner is self.net.runner:
                sock.close.assert_not_called()
            else:
                self.assertIsNone(runner.server)
                sock.close.assert_called_once()

    async def test_limit_and_distinct_addresses_on_one_device(self):
        self.links = [self.links[0]._replace(ip=f'10.1.2.{n}') for n in range(1, 18)]
        for link in self.links[:16]:
            await self.net.change('network-add', 'vpn:office:' + link.ip)
        with self.assertRaises(Rejected):
            await self.net.change('network-add', 'vpn:office:10.1.2.17')
        self.assertEqual(len(self.net.status()['bindings']), 16)
        self.assertEqual(self.socket.socket.call_count, 16)
        await self.net.change('network-off', '')
        self.assertTrue(all(call.args[0].server is None for call in self.socksite.call_args_list))

    async def test_restart_consumed_before_discovery_and_each_identity_pinned(self):
        for field, changed in [('kind', 'TUN'), ('source', 'other'), ('network_id', 'fedcba9876543210')]:
            with self.subTest(field=field):
                original = SimpleNamespace(name='office', ip='10.1.2.3', kind='ZeroTier', index=9,
                                           source='helper', network_id='0123456789abcdef')
                self.links[0] = original
                net = self.instance()
                await net.change('network-add', A)
                await net.change('network-add', B)
                token = net.token()
                self.assertEqual(json.loads(self.path.read_text()), {'target': '', 'salt': net.salt})
                await net.stop()
                self.links[0] = SimpleNamespace(**{**vars(original), field: changed})
                fresh = self.instance()
                observed = []

                def probe(name):
                    observed.append((json.loads(self.path.read_text()), fresh.lock.locked()))
                    return self.lookup(name)

                self.discovery.side_effect = probe
                await fresh.load()
                self.discovery.side_effect = self.lookup
                self.assertTrue(observed)
                self.assertTrue(all(cfg == {'target': '', 'salt': net.salt} and not locked
                                    for cfg, locked in observed))
                self.assertEqual([b['name'] for b in fresh.status()['bindings']], ['remote'])
                self.assertEqual(fresh.token(), token)
                self.assertNotIn(original.network_id, json.dumps(fresh.status()))
                self.links[0] = original
                after_crash = self.instance()
                await after_crash.load()
                self.assertFalse(after_crash.status()['active'])
                await fresh.stop()
                await after_crash.load()
                self.assertEqual([b['name'] for b in after_crash.status()['bindings']], ['remote'])
                await after_crash.change('network-off', '')

    async def test_shutdown_only_grants_survivors_and_restores_in_order(self):
        await self.net.change('network-add', A)
        await self.net.change('network-add', B)
        await self.net.stop()
        await self.net.load()
        self.assertEqual([b['name'] for b in self.net.status()['bindings']], ['office', 'remote'])
        async with self.net.shutdown():
            self.assertFalse(json.loads(self.path.read_text())['target'])
            self.links[0] = self.links[0]._replace(index=99)
        self.links[0] = self.links[0]._replace(index=9)
        await self.net.load()
        self.assertEqual([b['name'] for b in self.net.status()['bindings']], ['remote'])
        await self.net.change('network-add', A)
        with self.assertRaises(RuntimeError):
            async with self.net.shutdown():
                raise RuntimeError('failed shutdown')
        await self.net.load()
        self.assertEqual(self.net.status()['mode'], 'local')

    async def test_duplicate_ip_grant_consumed_without_discovery(self):
        grant = network._grant(B, self.links[1])
        grants = [grant, dict(grant, target='vpn:office:fd00::4')]
        self.path.write_text(json.dumps(dict(target=B, salt='a' * 64, bindings=grants)))
        await self.net.load()
        self.assertEqual(json.loads(self.path.read_text()), dict(target='', salt='a' * 64))
        self.discovery.assert_not_called()
        self.socket.socket.assert_not_called()
        self.assertFalse(self.net.listeners)

    async def test_unpinned_legacy_vpn_never_probes(self):
        self.path.write_text(json.dumps(dict(target=A, salt='a' * 64)))
        await self.net.load()
        self.discovery.assert_not_called()
        self.assertFalse(self.net.status()['active'])

    async def test_restore_publication_failure_does_not_rearm_failed_pair(self):
        await self.net.change('network-add', A)
        await self.net.change('network-add', B)
        await self.net.stop()
        reactor = self.reactor()
        net = reactor.network
        status = self.path.parent / 'status.json'
        atomic = app.atomic
        failed = []

        def write(path, data):
            if B in net.listeners:
                failed.append((net.listeners[B], net.lock.locked()))
                raise OSError('status unavailable')
            atomic(path, data)

        with mock.patch.object(app, 'atomic', side_effect=write):
            await net.load()
        self.assertEqual(list(net.listeners), [A])
        (item, locked), = failed
        self.assertTrue(locked)
        self.assertIsNone(item.runner.server)
        item.sock.close.assert_called_once()
        self.assertEqual(json.loads(status.read_text())['network'], net.status())
        await net.stop()
        fresh = self.instance()
        await fresh.load()
        self.assertEqual(list(fresh.listeners), [A])

    def startup_fixture(self):
        reactor = self.reactor()
        reactor.pool.start = mock.AsyncMock()
        reactor.pool.stop = mock.AsyncMock()
        reactor.sources.load = mock.Mock()
        reactor.refresh_devices = mock.AsyncMock()
        signals = {}
        self.enterContext(mock.patch.object(asyncio.get_running_loop(), 'add_signal_handler',
                                            side_effect=signals.__setitem__))
        self.enterContext(mock.patch.object(app.web, 'UnixSite')).return_value.start = mock.AsyncMock()
        self.enterContext(mock.patch.object(app.aiohttp, 'ClientSession'))
        self.enterContext(mock.patch('builtins.print'))
        stop = asyncio.Event()
        self.enterContext(mock.patch.object(app, 'asyncio', wraps=asyncio)).Event.return_value = stop
        return reactor, stop, signals

    async def test_serve_keeps_published_vpn_when_restore_and_removal_writes_fail(self):
        await self.net.change('network-add', A)
        await self.net.change('network-add', B)
        header = ('Bearer ' + self.net.token()).encode()
        await self.net.stop()
        reactor, stop, signals = self.startup_fixture()
        net = reactor.network
        status = self.path.parent / 'status.json'
        published = asyncio.Event()
        resolve, atomic = net._resolve, app.atomic
        attempts = []

        async def ordered(target):
            if target == B:
                await asyncio.wait_for(published.wait(), 1)
            return await resolve(target)

        def write(path, data):
            attempts.append(tuple(net.listeners))
            if published.is_set():
                raise OSError('status unavailable')
            atomic(path, data)
            published.set()

        async def tick():
            self.assertEqual(list(net.listeners), [A])
            self.assertTrue(reactor._removal_pending)
            self.assertEqual(json.loads(status.read_text())['network'], net.status())
            self.assertTrue(net.authorize(SimpleNamespace(app=net.runner.app), header))
            runner, sock = self.socksite.call_args.args
            with self.assertRaises(Rejected):
                net.authorize(SimpleNamespace(app=runner.app), header)
            self.assertIsNone(runner.server)
            sock.close.assert_called_once()
            if stop.wait.await_count == 1:
                self.assertEqual(attempts, [(A,), (A, B), (A,), (A,)])
                raise TimeoutError
            self.assertEqual(attempts[4:], [(A,)])
            signals[app.signal.SIGTERM]()

        stop.wait = mock.AsyncMock(side_effect=tick)
        with mock.patch.object(net, '_resolve', ordered), mock.patch.object(app, 'atomic', side_effect=write), \
                self.assertLogs(network.log, 'WARNING'):
            await reactor.serve()
        self.assertEqual(stop.wait.await_count, 2)
        self.assertFalse(status.exists())
        self.assertEqual([g['target'] for g in json.loads(self.path.read_text())['bindings']], [A])
        fresh = self.instance()
        await fresh.load()
        self.assertEqual(list(fresh.listeners), [A])

    async def test_serve_requires_initial_status_if_no_restore_was_published(self):
        await self.net.change('network-add', B)
        await self.net.stop()
        reactor, stop, _ = self.startup_fixture()
        stop.wait = mock.AsyncMock(side_effect=AssertionError('unexpected ready'))
        with mock.patch.object(app, 'atomic', side_effect=OSError('status unavailable')), \
                self.assertLogs(network.log, 'WARNING'), self.assertRaisesRegex(OSError, 'status unavailable'):
            await reactor.serve()
        self.assertFalse(json.loads(self.path.read_text())['target'])

    async def test_restore_one_bind_failure_keeps_other_pair(self):
        await self.net.change('network-add', A)
        await self.net.change('network-add', B)
        await self.net.stop()

        def create(family, kind):
            sock = self.new_socket()
            if family == socket.AF_INET:
                sock.bind.side_effect = OSError
            return sock

        self.socket.socket.side_effect = create
        await self.net.load()
        self.assertEqual([b['name'] for b in self.net.status()['bindings']], ['remote'])

    def test_snapshot_revision_is_strictly_increasing_decimal_across_instances(self):
        first, second = self.reactor(), self.reactor()
        tick = 10**17 - 1  # Beyond JS safe integers; the next revision gains a digit.
        with mock.patch.object(app, '_last_snapshot_revision', 0, create=True), \
                mock.patch.object(app.time, 'monotonic_ns', side_effect=[0, tick, tick, tick]):
            initial = first.snapshot()
            first.publish()
            saved = json.loads((self.path.parent / 'status.json').read_text())
            snapshots = [initial, saved, second.snapshot(), first.snapshot()]
        self.assertEqual([s.get('snapshotRevision') for s in snapshots],
                         ['1', str(tick), str(tick + 1), str(tick + 2)])

    async def test_ipc_publishes_all_transitions_including_failed_replacement(self):
        reactor = self.reactor()
        status = self.path.parent / 'status.json'

        async def ipc(action, value=''):
            data = dict(action=action, value=value, generation=reactor.generation)
            req = SimpleNamespace(method='POST', json=mock.AsyncMock(return_value=data))
            return json.loads((await reactor.control(req)).body)

        info = dict(interfaces=network.interfaces(), helper='ready', observed=2)
        with mock.patch('reactor.tunnels.inventory', create=True, return_value=info) as inventory:
            self.assertEqual(await ipc('network-info'), info)
            inventory.assert_called_once_with()
        for op, value in [('network-add', A), ('network-add', B), ('network-remove', A),
                          ('network-rotate', ''), ('network-off', ''), ('network-on', A)]:
            response = await ipc(op, value)
            self.assertEqual(response['accessProfile'], 'network')
            self.assertEqual(response['network'], json.loads(status.read_text())['network'])
            self.assertEqual(response['network'], reactor.network.status())
        self.assertEqual((await ipc('network-read'))['token'], reactor.network.token())
        self.links.clear()
        with self.assertRaises(Rejected):
            await ipc('network-on', B)
        self.assertEqual(json.loads(status.read_text())['network']['mode'], 'local')

    def test_cli_sends_one_vpn_pair_with_generation(self):
        cli = str(Path(__file__).resolve().parents[1] / 'reactorctl')
        with mock.patch('http.client.HTTPConnection.request') as send, \
                mock.patch('http.client.HTTPConnection.getresponse') as response, \
                mock.patch('sys.stderr', io.StringIO()), mock.patch('sys.stdout', io.StringIO()):
            response.return_value.status = 200
            response.return_value.read.return_value = b'{}'
            for action in ('network-add', 'network-remove'):
                for values in ([], [A, B], [PROXY], ['vpn:office'], ['vpn:office:0.0.0.0'],
                               ['vpn:office:not-an-ip'], ['vpn:office:fd00::4%eth0']):
                    with mock.patch.object(sys, 'argv', [cli, action, *values]), self.assertRaises(SystemExit):
                        runpy.run_path(cli, run_name='__main__')
                    send.assert_not_called()
                with mock.patch.object(sys, 'argv', [cli, action, B, '--generation', 'id']):
                    runpy.run_path(cli, run_name='__main__')
                send.assert_called_once()
                self.assertEqual(send.call_args.args[:2], ('POST', '/action'))
                self.assertEqual(json.loads(send.call_args.args[2]), dict(action=action, value=B, generation='id'))
                send.reset_mock()

    async def test_per_socket_loss_publishes_immediately_and_does_not_reopen(self):
        reactor = self.reactor()
        net = reactor.network
        with mock.patch.object(network, 'CHECK_INTERVAL', 0.005):
            await net.change('network-add', A)
            await net.change('network-add', B)
            (runner4, v4), (runner6, v6) = [call.args for call in self.socksite.call_args_list]
            token = ('Bearer ' + net.token()).encode()
            status = self.path.parent / 'status.json'
            req4, req6 = [SimpleNamespace(app=r.app) for r in (runner4, runner6)]
            async with net.lock:
                lost = net.watcher
                v4.getsockopt.side_effect = OSError
                await asyncio.wait_for(lost, 1)
                self.assertEqual(json.loads(status.read_text())['network']['interface'], 'remote')
                with self.assertRaises(Rejected):
                    net.authorize(req4, token)
                self.assertTrue(net.authorize(req6, token))
            v4.close.assert_called_once()
            v6.close.assert_not_called()
            v4.getsockopt.side_effect = None
            lost = net.watcher
            self.discovery.side_effect = OSError
            await asyncio.wait_for(lost, 1)
            v6.close.assert_called_once()
            self.assertEqual(json.loads(status.read_text())['network']['mode'], 'local')
            self.discovery.side_effect = self.lookup
            await net.stop()
            await net.load()
            self.assertEqual(net.status()['mode'], 'local')
            self.assertEqual(self.socksite.call_count, 2)

    async def test_idle_retries_fresh_removal_status_until_success_or_shutdown(self):
        for action in ('watch', 'network-remove', 'network-off'):
            with self.subTest(action=action):
                await self.check_removal_retry(action, persistent=False)
        await self.check_removal_retry('network-off', persistent=True)

    async def check_removal_retry(self, action, persistent):
        reactor = self.reactor()
        net = reactor.network
        reactor.pool.start = mock.AsyncMock()
        reactor.pool.stop = mock.AsyncMock()
        reactor.sources.load = mock.Mock()
        reactor.refresh_devices = mock.AsyncMock()
        status = self.path.parent / 'status.json'
        stop = mock.Mock(spec=asyncio.Event)
        stop.is_set.return_value = False
        attempts = []
        atomic = app.atomic

        def write(path, data):
            # Fault only after activation and service startup have published.
            if path == status and stop.wait.await_count:
                attempts.append(json.loads(data))
                if persistent or len(attempts) < 3:
                    raise OSError('status unavailable')
            atomic(path, data)

        async def tick():
            n = stop.wait.await_count
            if n == 1:
                if action == 'watch':
                    net.primary.sock.getsockopt.side_effect = OSError
                    await asyncio.wait_for(net.watcher, 1)
                else:
                    await net.change(action, A if action == 'network-remove' else '')
                self.assertTrue(json.loads(status.read_text())['network']['active'])
                reactor.count = 42  # The retry must not replay the failed snapshot.
            self.assertFalse(net.listeners)
            self.assertEqual(len(attempts), n if persistent else min(n, 3))
            if n == 4:
                if not persistent:
                    saved = json.loads(status.read_text())
                    self.assertEqual(saved['network'], net.status())
                    self.assertEqual(saved['total'], 42)
                stop.is_set.return_value = True
                return
            raise TimeoutError

        stop.wait = mock.AsyncMock(side_effect=tick)
        with mock.patch.object(network, 'CHECK_INTERVAL', 0.005), \
                mock.patch.object(asyncio.get_running_loop(), 'add_signal_handler'), \
                mock.patch.object(app, 'asyncio', wraps=asyncio) as clock, \
                mock.patch.object(app.web, 'UnixSite') as unix, mock.patch.object(app.aiohttp, 'ClientSession'), \
                mock.patch.object(app, 'atomic', side_effect=write), mock.patch('builtins.print'), \
                self.assertLogs(network.log, 'WARNING'):
            clock.Event.return_value = stop
            unix.return_value.start = mock.AsyncMock()
            await net.change('network-add', A)
            await reactor.serve()
            self.assertEqual([call.args[1] for call in clock.wait_for.call_args_list], [5] * 4)
            self.assertTrue(all(not s['network']['active'] for s in attempts))
            net.on_loss()  # A late notification must not recreate status.json.
            self.assertFalse(status.exists())
            self.assertEqual(reactor.agents.publish.call_args.args, (None,))

    async def test_one_address_loss_keeps_same_device_sibling(self):
        self.links[1] = self.links[1]._replace(name='office', index=9)
        with mock.patch.object(network, 'CHECK_INTERVAL', 0.005):
            await self.net.change('network-add', A)
            await self.net.change('network-add', 'vpn:office:fd00::4')
            old = self.net.watcher
            lost = self.links.pop(0)
            await asyncio.wait_for(old, 1)
            self.assertEqual(self.net.status()['bind'], 'fd00::4')
            self.links.insert(0, lost)
            await self.net.stop()
            await self.net.load()
            self.assertEqual([b['ip'] for b in self.net.status()['bindings']], ['fd00::4'])

    async def test_restore_in_flight_can_be_revoked(self):
        await self.net.change('network-on', A)
        await self.net.change('network-add', B)
        await self.net.stop()
        entered = asyncio.Event()
        release = asyncio.Event()
        verify = self.net._verify

        async def wait_for_probe(vpn):
            entered.set()
            await release.wait()
            await verify(vpn)

        with mock.patch.object(self.net, '_verify', wait_for_probe):
            load = asyncio.create_task(self.net.load())
            try:
                await asyncio.wait_for(entered.wait(), 1)
                await asyncio.wait_for(self.net.change('network-off', ''), 1)
            finally:
                release.set()
                await load
        self.assertEqual(self.net.status()['mode'], 'local')
        self.assertEqual(self.socksite.call_count, 2)

    async def test_same_device_shutdown_uses_one_fresh_discovery(self):
        self.links[1] = self.links[1]._replace(name='office', index=9)
        await self.net.change('network-add', A)
        await self.net.change('network-add', 'vpn:office:fd00::4')
        self.discovery.reset_mock()
        await self.net.stop()
        self.discovery.assert_called_once_with('office')

    async def test_ipc_removal_revokes_and_publishes_before_drain(self):
        reactor = self.reactor()
        net = reactor.network
        await net.change('network-add', A)
        await net.change('network-add', B)
        reactor.publish()
        req4 = SimpleNamespace(app=net.runner.app)
        header = ('Bearer ' + net.token()).encode()
        request = SimpleNamespace(method='POST', json=mock.AsyncMock(return_value=dict(
            action='network-remove', value=A, generation=reactor.generation)))
        cleanup = network.web.AppRunner.cleanup
        entered, finish = asyncio.Event(), asyncio.Event()

        async def delayed(runner):
            entered.set()
            await finish.wait()
            await cleanup(runner)

        with mock.patch.object(network.web.AppRunner, 'cleanup', delayed):
            action = asyncio.create_task(reactor.control(request))
            try:
                await asyncio.wait_for(entered.wait(), 1)
                with self.assertRaises(Rejected):
                    net.authorize(req4, header)
                status = json.loads((self.path.parent / 'status.json').read_text())
                self.assertEqual(status['network']['interface'], 'remote')
            finally:
                finish.set()
                await action

    async def test_old_watch_cannot_close_readded_same_pair(self):
        await self.net.change('network-add', A)
        old = self.net.primary
        req = SimpleNamespace(app=old.runner.app)
        await self.net.change('network-remove', A)
        await self.net.change('network-add', A)
        with mock.patch.object(self.net, '_verify', side_effect=OSError), \
                mock.patch.object(network, 'CHECK_INTERVAL', 0):
            await self.net._watch(old)
        self.assertEqual(self.net.status()['interface'], 'office')
        with self.assertRaises(Rejected):
            self.auth(req, self.net.token())
        self.assertTrue(self.auth(SimpleNamespace(app=self.net.runner.app), self.net.token()))

    async def test_off_fences_late_restored_site_after_cancellation(self):
        await self.net.change('network-on', A)
        await self.net.stop()
        entered = asyncio.Event()

        async def late_site():
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                # Simulate a completed bind racing cancellation of startup.
                return

        self.socksite.return_value.start.side_effect = late_site
        load = asyncio.create_task(self.net.load())
        await asyncio.wait_for(entered.wait(), 1)
        await asyncio.wait_for(self.net.change('network-off', ''), 1)
        await load
        self.assertEqual(self.net.status()['mode'], 'local')
        runner, sock = self.socksite.call_args.args
        self.assertIsNone(runner.server)
        sock.close.assert_called_once()

    async def test_external_apps_never_fall_back_to_local_credentials(self):
        reactor = self.reactor()
        net = reactor.network
        await net.change('network-add', A)
        await net.change('network-add', B)
        requests = []
        for call in self.socksite.call_args_list:
            req = mock.Mock(spec=network.web.Request, app=call.args[0].app, headers={},
                            path='/v1/models', host='localhost', remote='127.0.0.1')
            for headers in ({}, {'Authorization': 'Bearer ' + 'a' * 40}):
                req.headers = CIMultiDict(headers)
                with self.assertRaises(Rejected):
                    reactor.authorize(req)
            req.headers = CIMultiDict(Authorization='Bearer ' + net.token())
            self.assertTrue(reactor.authorize(req).startswith('client-net-'))
            requests.append(req)
        await net.change('network-remove', A)
        with self.assertRaises(Rejected):
            reactor.authorize(requests[0])
        self.assertTrue(reactor.authorize(requests[1]).startswith('client-net-'))

    async def test_stalled_probe_fails_closed_for_that_device_only(self):
        from threading import Event
        release = Event()

        def scan(name):
            if name == 'office':
                release.wait(2)
            return self.lookup(name)

        with mock.patch.object(network, 'CHECK_INTERVAL', 0.01), \
                mock.patch.object(network, 'PROBE_TIMEOUT', 0.15):
            await self.net.change('network-add', A)
            await self.net.change('network-add', B)
            old = self.net.watcher
            self.discovery.side_effect = scan
            try:
                await asyncio.wait_for(asyncio.shield(old), 1)
                self.assertEqual(self.net.status()['interface'], 'remote')
            finally:
                release.set()
