from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
from unittest import TestCase, mock

from reactor import network_helper, tunnels


ZT_ID = '0123456789abcdef'


class HelperTests(TestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory(dir='.'))
        self.path = self.directory + '/helper.sock'
        self.enterContext(mock.patch.object(tunnels, 'SOCKET_PATH', self.path))
        self.enterContext(mock.patch.object(tunnels, '_ZT_SOCKET_PATH', self.directory + '/absent'))
        self.links, self.addrs = [], []
        self.add('private-lan', 'ether', '192.0.2.55')
        self.add('west', 'tap', '10.1.1.5')
        self.add('east', 'tun', '100.64.0.1')
        self.zt = dict(status='OK', bridge=False, id=ZT_ID, portDeviceName='west',
                       assignedAddresses=['10.1.1.5/24', '10.1.1.99/24'], name='private-network')
        self.ts = dict(BackendState='Running', TUN=True, TailscaleIPs=['100.64.0.1'],
                       Peer={'private-peer': 'private-token'})
        self.replies = {('ip', '-j', '-d', 'link'): self.links, ('ip', '-j', 'addr'): self.addrs,
                        ('zerotier-cli', 'listnetworks', '-j'): [self.zt],
                        ('tailscale', 'status', '--json'): self.ts}
        self.output = self.enterContext(mock.patch.object(tunnels, '_output', side_effect=self.reply))
        self.enterContext(mock.patch.object(tunnels, '_tun_device',
            side_effect=lambda kind: 'east' if kind in ('Tailscale', 'NetBird') else ''))

    def reply(self, argv):
        key = (argv[0].removeprefix('/usr/bin/'), *argv[1:])
        if key not in self.replies:
            raise FileNotFoundError('private-error')
        return json.dumps(self.replies[key]).encode()

    def add(self, name, kind, ip):
        row = dict(ifindex=len(self.links) + 1, ifname=name, flags=['UP', 'LOWER_UP'], operstate='UP')
        info = dict(info_kind='tun', info_data={'type': kind}) if kind in ('tap', 'tun') else {}
        self.links.append(dict(row, linkinfo=info))
        self.addrs.append(dict(row, addr_info=[dict(family='inet', scope='global', local=ip)]))

    def test_minimal_snapshot_joins_only_provider_confirmed_pairs(self):
        start = time.monotonic()
        doc = json.loads(tunnels.snapshot())
        self.assertLessEqual(start, doc['monotonic'])
        self.assertLessEqual(doc['monotonic'], time.monotonic())
        self.assertEqual(doc, dict(version=1, monotonic=doc['monotonic'], observed=3, interfaces=[
            dict(name='west', ip='10.1.1.5', index=2, kind='ZeroTier', network_id=ZT_ID),
            dict(name='east', ip='100.64.0.1', index=3, kind='Tailscale', network_id='')]))

    def test_ambiguous_or_unverified_zerotier_is_not_an_owner(self):
        key = ('zerotier-cli', 'listnetworks', '-j')
        for bad in (dict(bridge=True), dict(bridge=0), dict(bridge=None), dict(id='bad'),
                    dict(status='ACCESS_DENIED'), dict(portDeviceName='east'),
                    dict(assignedAddresses=['10.1.1.7/24']),
                    dict(assignedAddresses=['10.1.1.5/24', '10.1.1.5/32'])):
            with self.subTest(bad=bad), mock.patch.dict(self.zt, bad):
                self.assertEqual([x['kind'] for x in json.loads(tunnels.snapshot())['interfaces']],
                                 ['Tailscale'])
        for bad in (dict(id='bbbbbbbbbbbbbbbb'), dict(portDeviceName='another')):
            self.replies[key] = [self.zt, dict(self.zt, assignedAddresses=['10.1.1.6/24'], **bad)]
            self.assertEqual([x['kind'] for x in json.loads(tunnels.snapshot())['interfaces']],
                             ['Tailscale'])

    def test_conflicting_tun_claims_do_not_poison_unrelated_zerotier(self):
        self.addrs[2]['addr_info'].append(dict(family='inet', scope='global', local='100.64.0.2'))
        self.replies['netbird', 'status', '--json'] = dict(interfaceType='Userspace',
            management=dict(connected=True), netbirdIp='100.64.0.2/24')
        with self.reply_once(tunnels.snapshot()):
            self.assertEqual(tunnels.inventory(), dict(helper='ready', observed=3,
                interfaces=[dict(name='west', ip='10.1.1.5', kind='ZeroTier')]))

    def test_providers_run_independently_of_stalled_or_failing_cli(self):
        started = threading.Barrier(3, timeout=0.3)

        def race(argv):
            if argv[0] != '/usr/bin/ip':
                started.wait()
            if argv[0] == '/usr/bin/zerotier-cli':
                raise TimeoutError('private-error')
            return self.reply(argv)

        self.output.side_effect = race
        doc = json.loads(tunnels.snapshot())
        self.assertEqual([x['kind'] for x in doc['interfaces']], ['Tailscale'])
        self.output.side_effect = self.reply
        del self.replies['tailscale', 'status', '--json']
        self.assertEqual([x['kind'] for x in json.loads(tunnels.snapshot())['interfaces']], ['ZeroTier'])

    @contextmanager
    def reply_once(self, data, *, trusted=True):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.bind(self.path)
            server.listen()
            server.settimeout(0.5)

            def send():
                try:
                    peer, _ = server.accept()
                    with peer:
                        peer.settimeout(0.5)
                        if callable(data):
                            data(peer)
                        else:
                            peer.sendall(data)
                except OSError:
                    pass

            sender = threading.Thread(target=send)
            sender.start()
            try:
                with mock.patch.object(tunnels, '_HELPER_UID', os.getuid() if trusted else -1):
                    yield
            finally:
                sender.join(1)
                os.unlink(self.path)
                self.assertFalse(sender.is_alive())

    def test_socket_evidence_is_not_transferred_to_local_provider_or_public_projection(self):
        raw = tunnels.snapshot()
        with self.reply_once(raw):
            west, east = tunnels.discover()
            self.assertEqual(west, tunnels.Tunnel('west', '10.1.1.5', 'ZeroTier', 2, 'helper', ZT_ID))
            self.assertEqual(east, tunnels.Tunnel('east', '100.64.0.1', 'Tailscale', 3, 'helper'))
        with self.reply_once(raw):
            self.assertEqual(tunnels.inventory(), dict(helper='ready', observed=3, interfaces=[
                dict(name='west', ip='10.1.1.5', kind='ZeroTier'),
                dict(name='east', ip='100.64.0.1', kind='Tailscale')]))
        self.assertEqual(tunnels.discover('west'), [])
        fallback, = tunnels.discover()
        self.assertEqual(fallback.source, 'local')
        self.assertNotEqual(fallback, east)

    def test_refuse_spoofed_stale_malformed_or_duplicate_evidence(self):
        self.assertEqual(tunnels._HELPER_UID, 0)
        raw = tunnels.snapshot()
        with self.reply_once(raw, trusted=False):
            self.assertEqual(tunnels.inventory()['helper'], 'unavailable')
        doc = json.loads(raw)
        row = doc['interfaces'][0]
        bad_docs = [dict(version=True), dict(version=2), dict(observed=-1), dict(observed=True),
                    dict(monotonic=time.monotonic()-30), dict(monotonic=time.monotonic()+30),
                    dict(monotonic=float('nan')), dict(monotonic=True), dict(config='hidden'),
                    dict(interfaces=[row, row]), dict(interfaces={})]
        for bad in (dict(kind='Bridge'), dict(kind='Tailscale'), dict(index=True),
                    dict(network_id=''), dict(name='../bad'), dict(ip='::1'), dict(peers=[])):
            bad_docs.append(dict(interfaces=[dict(row, **bad)]))
        data = [b'{}', b'[' * 4096, raw + b' ' * 65536, b'{"version":1,' + raw[1:]]
        data.extend(json.dumps(dict(doc, **bad)).encode() for bad in bad_docs)
        for i, payload in enumerate(data):
            with self.subTest(i=i), self.reply_once(payload):
                result = tunnels.inventory()
                self.assertEqual(result['helper'], 'unavailable')
                self.assertEqual([x['kind'] for x in result['interfaces']], ['Tailscale'])

    def test_slow_drip_has_one_budget_and_kernel_wireguard_survives(self):
        self.add('direct', 'ether', '10.0.0.1')
        self.links[-1]['linkinfo'] = dict(info_kind='wireguard')

        def drip(peer):
            for _ in range(30):
                peer.sendall(b' ')
                time.sleep(0.01)
            peer.sendall(tunnels.snapshot())

        with self.reply_once(drip), mock.patch.object(tunnels, '_SOCKET_TIMEOUT', 0.05):
            start = time.monotonic()
            self.assertEqual(tunnels.discover('direct'), [tunnels.Tunnel('direct', '10.0.0.1', 'WireGuard', 4)])
            self.assertLess(time.monotonic() - start, 0.25)

    def test_live_kernel_change_revokes_old_evidence_immediately(self):
        raw = tunnels.snapshot()
        for bad in (dict(ifname='gone'), dict(ifindex=10), dict(flags=['UP']), dict(master='br0'),
                    dict(linkinfo={'info_kind': 'bridge'}), dict(linkinfo={'info_kind': 'tun',
                    'info_data': {'type': 'tun'}})):
            with self.subTest(bad=bad), mock.patch.dict(self.links[1], bad), self.reply_once(raw):
                self.assertEqual(tunnels.discover('west'), [])
        self.addrs[1]['addr_info'].clear()
        with self.reply_once(raw):
            self.assertEqual(tunnels.discover('west'), [])
        self.links.pop(1)
        with self.reply_once(raw):
            self.assertEqual(tunnels.inventory()['observed'], 2)

    def test_failed_kernel_probe_and_oversize_observations_publish_nothing(self):
        with mock.patch.object(tunnels, '_MAX_BYTES', 100):
            self.assertEqual(tunnels.snapshot(), b'')
        with mock.patch.object(tunnels, '_MAX_INTERFACES', 1):
            self.assertEqual(tunnels.snapshot(), b'')
        del self.replies['ip', '-j', 'addr']
        self.assertEqual(tunnels.snapshot(), b'')
        self.assertEqual(tunnels.discover(), [])

    @contextmanager
    def daemon(self, observe):
        stop = threading.Event()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server, \
                mock.patch.object(tunnels, 'snapshot', side_effect=observe), \
                mock.patch.object(tunnels, '_HELPER_UID', os.getuid()), \
                mock.patch.object(network_helper, 'POLL_INTERVAL', 0.04):
            server.bind(self.path)
            server.listen()
            worker = threading.Thread(target=network_helper.serve, args=(server, tunnels, stop))
            worker.start()
            try:
                yield worker
            finally:
                stop.set()
                worker.join(1)
                self.assertFalse(worker.is_alive())
                os.unlink(self.path)

    def test_first_client_waits_for_initial_snapshot(self):
        collect = tunnels.snapshot

        def observe():
            time.sleep(0.05)
            return collect()

        with self.daemon(observe):
            self.assertEqual(tunnels._validate(tunnels._receive())[0].network_id, ZT_ID)

    def test_stalled_startup_has_one_bounded_wait(self):
        release = threading.Event()

        def observe():
            release.wait(3)
            return b''

        with self.daemon(observe):
            try:
                start = time.monotonic()
                for _ in range(3):
                    with self.assertRaises(ValueError):
                        tunnels._receive()
                self.assertLess(time.monotonic() - start, tunnels._SOCKET_TIMEOUT)
            finally:
                release.set()

    def test_slow_netbird_refresh_serves_zerotier_only_until_expiry(self):
        blocked = threading.Event()
        release = threading.Event()
        collect = tunnels.snapshot
        collectors = []

        def observe():
            collectors.append(threading.current_thread())
            return collect()

        def slow_netbird(argv):
            if argv[0] == '/usr/bin/netbird' and len(collectors) == 2:
                blocked.set()
                release.wait(3)
            return self.reply(argv)

        self.output.side_effect = slow_netbird
        with self.daemon(observe) as server:
            try:
                self.assertTrue(blocked.wait(1))
                doc = tunnels._receive()
                self.assertEqual(tunnels._validate(doc)[0].network_id, ZT_ID)
                self.assertEqual(tunnels._receive(), doc)
                self.assertEqual(collectors, [collectors[0]] * 2)
                self.assertIsNot(collectors[0], server)
                with mock.patch.object(network_helper, 'time') as clock:
                    clock.monotonic.return_value = doc['monotonic'] + tunnels.MAX_AGE
                    with self.assertRaises(ValueError):
                        tunnels._receive()
            finally:
                release.set()
        self.assertFalse(collectors[0].is_alive())

    def test_failed_or_empty_refresh_revokes_previous_snapshot(self):
        collect = tunnels.snapshot
        for failure in (b'', RuntimeError('private-error')):
            with self.subTest(failure=failure):
                fail = threading.Event()
                retried = threading.Event()
                attempts = 0

                def observe():
                    nonlocal attempts
                    if not fail.is_set():
                        return collect()
                    attempts += 1
                    if attempts > 1:
                        retried.set()  # Previous failure has been published.
                    if isinstance(failure, Exception):
                        raise failure
                    return failure

                with self.daemon(observe):
                    self.assertEqual(tunnels._validate(tunnels._receive())[0].network_id, ZT_ID)
                    fail.set()
                    self.assertTrue(retried.wait(1))
                    with self.assertRaises(ValueError):
                        tunnels._receive()

    def test_daemon_refreshes_without_requests_then_serves_and_revokes(self):
        ready = threading.Event()
        dropped = threading.Event()
        collect = tunnels.snapshot
        samples = []

        def observe():
            if samples and 'ZeroTier' not in samples[-1]:
                dropped.set()  # Prior snapshot has been published, not just collected.
            data = collect()
            kinds = [row['kind'] for row in json.loads(data)['interfaces']]
            samples.append(kinds)
            if len(samples) >= 2:
                ready.set()
            return data

        with self.daemon(observe):
            self.assertTrue(ready.wait(1))  # No connections yet.
            self.assertEqual(tunnels.discover('west')[0].network_id, ZT_ID)
            self.zt['status'] = 'ACCESS_DENIED'
            self.assertTrue(dropped.wait(1))
            self.assertEqual(tunnels.discover('west'), [])
            self.assertEqual(tunnels.discover('east')[0].source, 'helper')


class ActivationTests(TestCase):
    def test_inherited_unix_stream_fd3_only(self):
        script = """
import os, runpy, sys
listener = runpy.run_path(sys.argv[1])['_listener']
os.environ['LISTEN_PID'] = str(os.getpid())
os.environ['LISTEN_FDS'] = '1'
os.dup2(int(sys.argv[2]), 3)
with listener(sys.argv[3]) as sock:
    assert sock.fileno() == 3 and not os.get_inheritable(3)
"""
        with tempfile.TemporaryDirectory(dir='.') as tmp, socket.socket(socket.AF_UNIX) as server:
            path = tmp + '/activated'
            server.bind(path)

            def check(target):
                return subprocess.run(['/usr/bin/python3', '-IBS', '-c', script, network_helper.__file__,
                                       str(server.fileno()), target], env={}, pass_fds=[server.fileno()],
                                      timeout=2, capture_output=True).returncode
            self.assertNotEqual(check(path), 0)  # Not listening yet.
            server.listen()
            self.assertEqual(check(path), 0)
            self.assertNotEqual(check(path + '-wrong'), 0)
            for bad in (dict(LISTEN_PID='0', LISTEN_FDS='1'),
                        dict(LISTEN_PID=str(os.getpid()), LISTEN_FDS='2')):
                with mock.patch.dict(os.environ, bad), mock.patch('socket.socket') as factory:
                    with self.assertRaises(ValueError):
                        network_helper._listener(path)
                    factory.assert_not_called()

    def test_isolated_entry_rejects_checkout_and_untrusted_files(self):
        script = Path(network_helper.__file__)
        result = subprocess.run(['/usr/bin/python3', '-IBS', str(script)], env={},
                                capture_output=True, timeout=2)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((result.stdout, result.stderr), (b'', b''))
        for uid, mode in [(1, 0o100644), (0, 0o100664), (0, 0o100646), (0, 0o120777), (0, 0o40755)]:
            with mock.patch.object(Path, 'lstat', return_value=mock.Mock(st_uid=uid, st_mode=mode)):
                with self.assertRaises(ValueError):
                    network_helper._check(script, directory=False)
        with mock.patch.object(network_helper, '_DIRECTORY', script.parent), \
                mock.patch.object(network_helper, '_check') as check:
            module = network_helper._load()
            self.assertEqual(Path(module.__file__), script.with_name('tunnels.py'))
            check.assert_any_call(script, directory=False)
            check.assert_any_call(script.with_name('tunnels.py'), directory=False)
            for parent in script.parents:
                check.assert_any_call(parent, directory=True)

    def test_zerotier_status_is_a_private_output_only_socket_activation(self):
        ops = Path(__file__).resolve().parents[1] / 'ops'
        main = (ops / 'reactor-network-helper.socket').read_text().splitlines()
        self.assertIn('Wants=reactor-zt-status.socket', main)
        self.assertIn('After=reactor-zt-status.socket', main)
        sock = (ops / 'reactor-zt-status.socket').read_text().splitlines()
        service = (ops / 'reactor-zt-status@.service').read_text().splitlines()
        self.assertNotIn('[Install]', sock + service)
        self.assertNotIn('After=reactor-network-helper.socket', sock)
        self.assertEqual([line for line in sock if line.startswith('Listen')],
                         ['ListenStream=/run/reactor-zt-status.sock'])
        for required in ('PartOf=reactor-network-helper.socket',
                         'ConditionFileIsExecutable=/usr/bin/zerotier-cli', 'Accept=yes',
                         'MaxConnections=2', 'SocketMode=0600', 'SocketUser=root',
                         'SocketGroup=root', 'RemoveOnStop=yes'):
            self.assertIn(required, sock)
        self.assertEqual([line for line in service if line.startswith('Exec')],
                         ['ExecStart=/usr/bin/zerotier-cli listnetworks -j'])
        for required in ('User=zerotier-one', 'StandardInput=null', 'StandardOutput=socket',
                         'StandardError=null', 'CollectMode=inactive-or-failed', 'RuntimeMaxSec=1s',
                         'NoNewPrivileges=yes', 'CapabilityBoundingSet=', 'AmbientCapabilities=',
                         'ProtectSystem=strict', 'ProtectHome=yes', 'SocketBindDeny=any',
                         'RestrictAddressFamilies=AF_INET AF_INET6', 'IPAddressDeny=any',
                         'IPAddressAllow=localhost', 'SystemCallFilter=@system-service', 'LimitCORE=0'):
            self.assertIn(required, service)

    def test_units_have_one_restricted_socket_and_no_write_or_external_network_privileges(self):
        ops = Path(__file__).resolve().parents[1] / 'ops'
        sock = (ops / 'reactor-network-helper.socket').read_text().splitlines()
        unit = (ops / 'reactor-network-helper.service').read_text().splitlines()
        self.assertEqual([line for line in sock if line.startswith('Listen')],
                         ['ListenStream=' + tunnels.SOCKET_PATH])
        for required in ('Accept=no', 'SocketMode=0600', 'SocketUser=root'):
            self.assertIn(required, sock)
        self.assertEqual([line for line in unit if line.startswith('Exec')],
                         ['ExecStart=/usr/bin/python3 -IBS /usr/local/lib/reactor-network-helper/network_helper.py'])
        for required in ('User=root', 'NoNewPrivileges=yes', 'CapabilityBoundingSet=',
                         'ProtectSystem=strict', 'ProtectHome=yes', 'SocketBindDeny=any',
                         'RestrictAddressFamilies=AF_UNIX AF_NETLINK AF_INET AF_INET6',
                         'IPAddressDeny=any', 'IPAddressAllow=localhost'):
            self.assertIn(required, unit)
        self.assertNotIn('PrivateNetwork=yes', unit)