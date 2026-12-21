from io import BytesIO
import json
import os
import socket
import stat
import struct
import subprocess
import tempfile
import threading
from types import SimpleNamespace
from unittest import TestCase, mock

from reactor import tunnels
from reactor.network import interfaces


class DiscoveryTests(TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory(dir='.'))
        self.enterContext(mock.patch.object(tunnels, 'SOCKET_PATH', tmp + '/absent'))
        self.devices = {}
        self.enterContext(mock.patch.object(tunnels, '_tun_device',
                                            side_effect=lambda kind: self.devices.get(kind, '')))
        self.links, self.addrs = [], []
        self.replies: dict = {('ip', '-j', '-d', 'link'): self.links,
                        ('ip', '-j', 'addr'): self.addrs}

        def reply(argv, **kwargs):
            key = (argv[0].rsplit('/', 1)[-1], *argv[1:])
            value = self.replies.get(key, FileNotFoundError())
            if isinstance(value, Exception):
                raise value
            return json.dumps(value).encode()

        self.command = self.enterContext(mock.patch.object(tunnels, '_output', side_effect=reply))

    def add(self, name, kind, *ips):
        index = len(self.links) + 1
        info = dict(info_kind=kind)
        if kind in ('tun', 'tap'):
            info = dict(info_kind='tun', info_data=dict(type=kind))
        self.links.append(dict(ifname=name, ifindex=index, flags=['UP', 'LOWER_UP'],
                               operstate='UNKNOWN', linkinfo=info))
        self.addrs.append(dict(ifname=name, ifindex=index, flags=['UP', 'LOWER_UP'],
                               operstate='UNKNOWN', addr_info=[
            dict(family='inet6' if ':' in ip else 'inet', local=ip, scope='global') for ip in ips]))

    def test_only_verified_kernel_links_with_usable_addresses(self):
        self.add('wg0', 'dummy', '192.0.2.5')
        self.add('tailscale0', 'veth', '100.64.3.4')
        self.add('zt123', 'bridge', '10.1.2.3')
        self.add('office', 'wireguard', '10.0.0.1', 'fd00::1', '::', '::1', 'fe80::3',
                 '0.0.0.0', '127.0.0.1', '224.0.0.1', '::ffff:192.0.2.1', '::2%lo')
        self.assertCountEqual(interfaces(), [dict(name='office', ip=ip, kind='WireGuard')
                                             for ip in ('10.0.0.1', 'fd00::1')])
        self.links[-1]['flags'] = []
        self.assertEqual(interfaces(), [])
        self.links[-1]['flags'] = ['UP']
        self.links[-1]['operstate'] = 'DOWN'
        self.assertEqual(interfaces(), [])
        self.links[-1]['operstate'] = 'UP'
        self.addrs[-1]['ifindex'] += 1
        self.assertEqual(interfaces(), [])

    def test_userspace_requires_matching_cli_address_and_device_type(self):
        self.devices.update(Tailscale='tailscale0', NetBird='bird')
        self.add('wt0', 'wireguard', '100.80.0.1')
        self.add('bird', 'tun', '100.80.0.2', '10.0.0.2')
        self.add('tailscale0', 'tun', '100.64.0.1', 'fd7a:115c:a1e0::1', '10.0.0.3')
        self.add('ztabc', 'tap', '192.0.2.4', '192.0.2.5')
        self.add('ztdummy', 'dummy', '192.0.2.6')
        self.add('eth0', 'veth', '100.80.0.4')
        kernel = [dict(name='wt0', ip='100.80.0.1', kind='WireGuard')]
        self.assertEqual(interfaces(), kernel)
        nb = self.replies['netbird', 'status', '--json'] = dict(netbirdIp='100.80.0.2/16',
            management={'connected': True}, interfaceType='Userspace')
        ts = self.replies['tailscale', 'status', '--json'] = dict(BackendState='Running', TUN=True,
            TailscaleIPs=['100.64.0.1', 'fd7a:115c:a1e0::1', '192.0.2.5', '100.80.0.4'])
        zt = self.replies['zerotier-cli', 'listnetworks', '-j'] = [
            dict(status='OK', id='0123456789abcdef', bridge=False, portDeviceName='ztabc',
                 assignedAddresses=['192.0.2.4/24', '10.0.0.2/24']),
            dict(status='OK', portDeviceName='wrong', assignedAddresses=['192.0.2.5/24']),
            dict(status='OK', portDeviceName='ztdummy', assignedAddresses=['192.0.2.6/24'])]
        self.assertCountEqual(interfaces(), kernel + [
            dict(name='bird', ip='100.80.0.2', kind='NetBird'),
            dict(name='tailscale0', ip='100.64.0.1', kind='Tailscale'),
            dict(name='tailscale0', ip='fd7a:115c:a1e0::1', kind='Tailscale')])
        self.assertFalse(any('zerotier-cli' in call.args[0][0] for call in self.command.call_args_list))
        ts['BackendState'] = 'Stopped'
        nb['management'] = {'connected': False}
        zt[0]['status'] = 'ACCESS_DENIED'
        self.assertEqual(interfaces(), kernel)
        ts.update(BackendState='Running', TUN=False)
        self.replies['netbird', 'status', '--json'] = subprocess.TimeoutExpired('netbird', 2)
        self.replies['zerotier-cli', 'listnetworks', '-j'] = PermissionError()
        self.assertEqual(interfaces(), kernel)

    def test_tailscale_requires_explicit_boolean_tun(self):
        self.devices['Tailscale'] = 'mesh-west'
        self.add('mesh-west', 'tun', '100.64.0.7')
        ts: dict = dict(BackendState='Running', TailscaleIPs=['100.64.0.7'], tun=True)
        self.replies['tailscale', 'status', '--json'] = ts
        with self.subTest(missing='TUN'):
            self.assertEqual(interfaces(), [])
        for value in (None, False, 1, 'true', 'Unknown', [True]):
            with self.subTest(TUN=value):
                ts['TUN'] = value
                self.assertEqual(interfaces(), [])
        ts['TUN'] = True
        self.assertEqual(interfaces(), [dict(name='mesh-west', ip='100.64.0.7', kind='Tailscale')])

    def test_netbird_requires_explicit_userspace_type(self):
        self.devices['NetBird'] = 'mesh-east'
        self.add('mesh-east', 'tun', '100.80.0.7')
        self.add('wt0', 'tun', '100.80.0.8')
        nb: dict = dict(management={'connected': True}, netbirdIp='100.80.0.7/16',
                        interface='Userspace')
        self.replies['netbird', 'status', '--json'] = nb
        with self.subTest(missing='interfaceType'):
            self.assertEqual(interfaces(), [])
        for value in (None, True, 1, 'Kernel', 'Unknown', 'userspace', ['Userspace']):
            with self.subTest(interfaceType=value):
                nb['interfaceType'] = value
                self.assertEqual(interfaces(), [])
        nb['interfaceType'] = 'Userspace'
        self.assertEqual(interfaces(), [dict(name='mesh-east', ip='100.80.0.7', kind='NetBird')])

    def test_cli_address_moved_to_another_tun_is_not_a_vpn(self):
        self.devices.update(Tailscale='north.2', NetBird='west_9')
        self.add('north.2', 'tun', '100.64.0.7')
        self.add('west_9', 'tun', '100.80.0.7')
        self.replies['tailscale', 'status', '--json'] = dict(
            BackendState='Running', TUN=True, TailscaleIPs=['100.64.0.7'])
        self.replies['netbird', 'status', '--json'] = dict(
            management={'connected': True}, interfaceType='Userspace', netbirdIp='100.80.0.7/16')
        self.assertCountEqual(interfaces(), [dict(name='north.2', ip='100.64.0.7', kind='Tailscale'),
                                             dict(name='west_9', ip='100.80.0.7', kind='NetBird')])
        for dev in self.addrs:
            dev['addr_info'].clear()
        self.add('tailscale0', 'tun', '100.64.0.7')
        self.add('wt0', 'tun', '100.80.0.7')
        self.assertEqual(interfaces(), [])
        self.assertEqual(tunnels.discover('tailscale0'), [])
        self.assertEqual(json.loads(tunnels.snapshot())['interfaces'], [])

    def test_missing_tun_evidence_does_not_disable_other_clients(self):
        self.add('tailscale0', 'tun', '100.64.0.7')
        self.add('custom', 'tun', '100.80.0.7')
        self.add('east', 'tap', '10.0.0.1')
        self.devices['NetBird'] = 'custom'
        self.replies['tailscale', 'status', '--json'] = dict(
            BackendState='Running', TUN=True, TailscaleIPs=['100.64.0.7', '10.0.0.1'])
        self.replies['netbird', 'status', '--json'] = dict(
            management={'connected': True}, interfaceType='Userspace', netbirdIp='100.80.0.7/16')
        self.replies['zerotier-cli', 'listnetworks', '-j'] = [dict(
            status='OK', id='0123456789abcdef', bridge=False, portDeviceName='east',
            assignedAddresses=['10.0.0.1/24'])]
        self.assertEqual(interfaces(), [dict(name='custom', ip='100.80.0.7', kind='NetBird')])
        rows = json.loads(tunnels.snapshot())['interfaces']
        self.assertCountEqual([row['kind'] for row in rows], ['NetBird', 'ZeroTier'])
        self.devices.clear()
        self.assertEqual(interfaces(), [])
        self.assertEqual([r['kind'] for r in json.loads(tunnels.snapshot())['interfaces']], ['ZeroTier'])

    def test_ambiguous_tun_or_malformed_metadata_not_accepted(self):
        self.devices['Tailscale'] = 'tailscale0'
        self.add('tailscale0', 'tun', '100.64.0.1')
        self.add('other', 'tun', '100.64.0.1')
        self.replies['tailscale', 'status', '--json'] = dict(BackendState='Running', TUN=True,
                                                             TailscaleIPs=['100.64.0.1'])
        self.assertEqual(interfaces(), [])
        self.replies['ip', '-j', 'addr'] = [None, dict(ifindex=True, ifname='tailscale0', addr_info=3)]
        self.assertEqual(interfaces(), [])
        self.replies['ip', '-j', '-d', 'link'] = PermissionError()
        self.assertEqual(interfaces(), [])

    def test_rejects_missing_flags_enslaved_links_and_duplicate_kernel_identity(self):
        self.add('office', 'wireguard', '10.0.0.1')
        for row in (self.links[0], self.addrs[0]):
            for bad in (dict(flags=None), dict(flags=['UP']), dict(flags=['UP', 'NO-CARRIER']),
                        dict(master='br0'), dict(operstate='DOWN')):
                with self.subTest(bad=bad), mock.patch.dict(row, bad):
                    self.assertEqual(interfaces(), [])
            with mock.patch.dict(row):
                del row['flags']
                self.assertEqual(interfaces(), [])
        self.add('eth0', 'veth', '10.0.0.1')
        self.assertEqual(interfaces(), [])
        self.addrs[1]['addr_info'].clear()
        for rows in self.links, self.addrs:
            rows.append(rows[0].copy())
            self.assertEqual(interfaces(), [])
            rows.pop()
        self.assertEqual(interfaces(), [dict(name='office', ip='10.0.0.1', kind='WireGuard')])

    def test_ambiguous_or_unusable_address_is_never_admitted(self):
        self.add('office', 'wireguard', '10.0.0.1')
        addr = self.addrs[0]['addr_info'][0]
        for bad in (dict(flags=['tentative']), dict(flags=['dadfailed']), dict(flags=['deprecated']),
                    dict(flags='bogus'), dict(dadfailed=True), dict(deprecated=True),
                    dict(tentative=True), dict(valid_life_time=0), dict(preferred_life_time=0)):
            with self.subTest(bad=bad), mock.patch.dict(addr, bad):
                self.assertEqual(interfaces(), [])
        self.add('eth0', 'veth', '10.0.0.1')
        self.addrs[1]['addr_info'][0]['scope'] = 'host'
        self.assertEqual(interfaces(), [])

    def test_observed_count_is_independent_of_address_probe_failure(self):
        self.add('office', 'wireguard', '10.0.0.1')
        self.add('physical', 'ether')
        self.replies['ip', '-j', 'addr'] = PermissionError()
        self.assertEqual(tunnels.inventory(), dict(interfaces=[], helper='absent', observed=2))

    def test_inventory_counts_nonloopback_without_publishing_unconfirmed_devices(self):
        self.add('lo', 'ether', '127.0.0.1')
        self.links[-1]['flags'].append('LOOPBACK')
        self.add('eth0', 'ether', '192.0.2.3')
        self.links[-1]['flags'] = []
        self.add('mesh', 'tap', '192.0.2.9')
        self.add('west', 'wireguard', '10.0.0.7')
        self.replies['zerotier-cli', '-j', 'listnetworks'] = [dict(status='OK', bridge=False,
            id='0123456789abcdef', portDeviceName='mesh', assignedAddresses=['192.0.2.9/24'])]
        self.assertEqual(interfaces(), [dict(name='west', ip='10.0.0.7', kind='WireGuard')])
        self.assertEqual(tunnels.inventory(), dict(helper='absent', observed=3,
            interfaces=[dict(name='west', ip='10.0.0.7', kind='WireGuard')]))
        self.assertEqual(tunnels.discover('mesh'), [])
        vpn, = tunnels.discover('west')
        self.assertEqual(vpn, tunnels.Tunnel('west', '10.0.0.7', 'WireGuard', 4))
        self.assertEqual((vpn.source, vpn.network_id), ('local', ''))


class ZeroTierStatusTests(TestCase):
    def setUp(self):
        self.network = dict(status='OK', bridge=False, id='0123456789abcdef',
                            portDeviceName='west', assignedAddresses=['10.1.1.5/24'],
                            name='private-network', routes=['private-route'])
        self.raw = json.dumps([self.network]).encode()
        self.tap = [('west', '10.1.1.5', 2, 'tap')]
        self.output = self.enterContext(mock.patch.object(tunnels, '_output', side_effect=PermissionError))
        self.node = SimpleNamespace(st_mode=stat.S_IFSOCK | 0o600, st_uid=0, st_gid=0)
        self.lstat = self.enterContext(mock.patch.object(tunnels.os, 'lstat', return_value=self.node))
        self.socket = self.enterContext(mock.patch.object(tunnels.socket, 'socket'))
        self.peer = self.socket.return_value.__enter__.return_value
        self.peer.getsockopt.return_value = struct.pack('iII', 1, 0, 0)
        self.peer.recv.side_effect = [self.raw[:10], self.raw[10:], b'']

    def test_system_tap_uses_receive_only_status_after_direct_failure(self):
        with mock.patch.object(tunnels, '_kernel', return_value=(self.tap, 1)):
            doc = json.loads(tunnels.snapshot())
        self.output.assert_called_once_with(['/usr/bin/zerotier-cli', 'listnetworks', '-j'])
        self.assertEqual(doc['interfaces'], [dict(name='west', ip='10.1.1.5', index=2,
                         kind='ZeroTier', network_id='0123456789abcdef')])
        self.assertEqual(set(doc), {'monotonic', 'observed', 'interfaces', 'version'})
        self.lstat.assert_called_once_with('/run/reactor-zt-status.sock')
        self.socket.assert_called_once_with(socket.AF_UNIX, socket.SOCK_STREAM)
        self.peer.connect.assert_called_once_with('/run/reactor-zt-status.sock')
        self.peer.getsockopt.assert_called_once_with(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
        self.assertTrue(all(call[0] in {'connect', 'settimeout', 'getsockopt', 'recv'}
                            for call in self.peer.method_calls))

    def test_no_status_query_from_client_or_without_usable_system_tap(self):
        with mock.patch.object(tunnels, '_receive', side_effect=FileNotFoundError), \
                mock.patch.object(tunnels, '_kernel', return_value=(self.tap, 1)):
            self.assertEqual(tunnels.discover(), [])
            self.assertEqual(tunnels.inventory()['interfaces'], [])
        for rows in ([], [('west', '10.1.1.5', 2, 'wireguard')]):
            self.assertEqual(tunnels._providers(rows, system=True), [])
        self.output.assert_not_called()
        self.lstat.assert_not_called()
        self.socket.assert_not_called()

    def test_direct_response_is_final_even_if_denied_empty_or_malformed(self):
        self.output.side_effect = None
        for raw in (b'[]', b'null', b'{', b'{}', b'[{"status":"OK","status":"ACCESS_DENIED"}]',
                    self.raw.replace(b'"OK"', b'"ACCESS_DENIED"')):
            with self.subTest(raw=raw):
                self.output.return_value = raw
                self.assertEqual(tunnels._providers(self.tap, system=True), [])
        self.output.return_value = self.raw
        self.assertEqual(len(tunnels._providers(self.tap, system=True)), 1)
        self.lstat.assert_not_called()
        self.socket.assert_not_called()

    def test_status_requires_a_root_only_socket_before_connect(self):
        for change in (dict(st_uid=1), dict(st_gid=1), dict(st_mode=stat.S_IFREG | 0o600),
                       dict(st_mode=stat.S_IFLNK | 0o600), dict(st_mode=stat.S_IFSOCK | 0o660),
                       dict(st_mode=stat.S_IFSOCK | 0o4600), dict(st_mode=stat.S_IFSOCK | 0o400)):
            with self.subTest(change=change), mock.patch.dict(vars(self.node), change):
                self.assertEqual(tunnels._providers(self.tap, system=True), [])
        self.lstat.side_effect = FileNotFoundError
        self.assertEqual(tunnels._providers(self.tap, system=True), [])
        self.socket.assert_not_called()

    def test_status_rejects_nonroot_or_missing_peer_before_read(self):
        for cred in (struct.pack('iII', 5, 1000, 0), b''):
            self.peer.getsockopt.return_value = cred
            self.assertEqual(tunnels._providers(self.tap, system=True), [])
        self.peer.connect.side_effect = ConnectionRefusedError
        self.assertEqual(tunnels._providers(self.tap, system=True), [])
        self.peer.recv.assert_not_called()

    def test_status_must_be_bounded_complete_unambiguous_and_match_the_tap(self):
        for bad in (dict(status='ACCESS_DENIED'), dict(bridge=True), dict(bridge=0), dict(id='bad'),
                    dict(portDeviceName='east'), dict(assignedAddresses=['10.1.1.6/24'])):
            with self.subTest(bad=bad):
                self.peer.recv.side_effect = [json.dumps([dict(self.network, **bad)]).encode(), b'']
                self.assertEqual(tunnels._providers(self.tap, system=True), [])
        for raw in (b'', b'\xff', b'[' * 4096, self.raw[:-1], self.raw + b'[]',
                    b'[{"status":"ACCESS_DENIED",' + self.raw[2:],
                    json.dumps([self.network, self.network]).encode()):
            self.peer.recv.side_effect = [raw, b'']
            self.assertEqual(tunnels._providers(self.tap, system=True), [])
        self.peer.recv.side_effect = [self.raw, TimeoutError]
        self.assertEqual(tunnels._providers(self.tap, system=True), [])
        with mock.patch.object(tunnels, '_CLI_LIMIT', len(self.raw)):
            self.peer.recv.side_effect = [self.raw, b' ', b'']
            self.assertEqual(tunnels._providers(self.tap, system=True), [])
            self.peer.recv.side_effect = [self.raw, b'']
            self.assertEqual(len(tunnels._providers(self.tap, system=True)), 1)
            self.peer.recv.assert_called_with(1)

    def test_cli_nonzero_exit_uses_status_but_not_a_late_eof(self):
        # _output raises ValueError on a nonzero exit, including unreadable credentials.
        self.output.side_effect = ValueError
        self.assertEqual(len(tunnels._providers(self.tap, system=True)), 1)
        with mock.patch.object(tunnels, 'time') as clock:
            clock.monotonic.return_value = 0

            def late_eof(size):
                if clock.monotonic.return_value == 0:
                    clock.monotonic.return_value = tunnels._CLI_TIMEOUT / 2
                    return self.raw
                clock.monotonic.return_value = tunnels._CLI_TIMEOUT + 1
                return b''

            self.peer.recv.side_effect = late_eof
            self.assertEqual(tunnels._providers(self.tap, system=True), [])

    def test_status_does_not_renew_deadline_for_partial_reads(self):
        with mock.patch.object(tunnels, 'time') as clock:
            clock.monotonic.return_value = 0

            def slow_read(size):
                clock.monotonic.return_value += tunnels._CLI_TIMEOUT * 0.6
                return (self.raw, b' ', b'')[self.peer.recv.call_count - 1]

            self.peer.recv.side_effect = slow_read
            self.assertEqual(tunnels._providers(self.tap, system=True), [])
            self.assertEqual(self.peer.recv.call_count, 2)
            self.assertLess(self.peer.settimeout.call_args.args[0], tunnels._CLI_TIMEOUT)


class TunDeviceTests(TestCase):
    def setUp(self):
        # Model the peer pidfd with a pipe: readable on peer exit, never a real daemon.
        reader, self.writer = os.pipe()
        self.addCleanup(os.close, reader)
        self.addCleanup(os.close, self.writer)
        self.cred = struct.pack('iII', 321, 0, 0)

        def option(level, key, *args):
            if key == socket.SO_PEERCRED:
                return self.cred
            self.assertEqual(key, getattr(socket, 'SO_PEERPIDFD', 77))
            return os.dup(reader)

        self.socket = self.enterContext(mock.patch.object(tunnels.socket, 'socket'))
        self.peer = self.socket.return_value.__enter__.return_value
        self.peer.getsockopt.side_effect = option
        self.proc = self.enterContext(mock.patch.object(tunnels, 'os', wraps=os))
        self.proc.O_PATH, self.proc.O_DIRECTORY, self.proc.O_RDONLY = os.O_PATH, os.O_DIRECTORY, os.O_RDONLY
        self.proc.readlink.return_value = str(os.getpid())
        self.proc.open.side_effect = lambda path, flags, **kw: os.dup(reader)
        self.proc.scandir = mock.MagicMock()
        self.entries = self.proc.scandir.return_value.__enter__.return_value = []
        self.ns = SimpleNamespace(st_dev=1, st_ino=3)
        self.other = SimpleNamespace(st_dev=1, st_ino=4)
        self.stats = {'/proc/self/ns/net': self.ns, 'ns/net': self.ns}
        self.proc.stat.side_effect = lambda path, **kw: self.stats[path]
        self.info = {}
        self.files = self.enterContext(mock.patch.object(tunnels, 'open', create=True,
            side_effect=lambda path, *a, **kw: BytesIO(self.info[path])))
        self.add_fd('1', stat.S_IFREG, os.makedev(10, 200))
        self.add_fd('3', stat.S_IFCHR, os.makedev(1, 3))
        self.add_fd('7', info=b'pos:\t0\nflags:\t0100002\niff:\tnorth.2-qa\n')

    def add_fd(self, number, mode=stat.S_IFCHR, device=os.makedev(10, 200), info=None):
        self.entries.append(SimpleNamespace(name=number))
        self.stats['fd/' + number] = SimpleNamespace(st_mode=mode, st_rdev=device, st_dev=2, st_ino=4)
        if info is not None:
            self.info['fdinfo/' + number] = info

    def test_reads_only_tun_fdinfo_for_root_socket_peer(self):
        for kind, path in [('Tailscale', '/run/tailscale/tailscaled.sock'),
                           ('NetBird', '/var/run/netbird.sock')]:
            with self.subTest(kind=kind):
                self.assertEqual(tunnels._tun_device(kind), 'north.2-qa')
                self.socket.assert_called_with(socket.AF_UNIX, socket.SOCK_STREAM)
                self.peer.connect.assert_called_with(path)
                self.peer.getsockopt.assert_any_call(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
                self.assertEqual(self.proc.open.call_args_list[0].args[0], '/proc/321')
                self.assertEqual([call.args[0] for call in self.files.call_args_list], ['fdinfo/7'])
                self.files.reset_mock()
        self.assertEqual(tunnels._tun_device('/tmp/other.sock'), '')
        self.assertEqual(self.peer.connect.call_count, 2)

    def test_wrong_peer_dead_pid_or_foreign_namespace_never_reads_fdinfo(self):
        for pid, uid in ((0, 0), (-1, 0), (321, 1000)):
            with self.subTest(pid=pid, uid=uid):
                self.cred = struct.pack('iII', pid, uid, 0)
                self.assertEqual(tunnels._tun_device('NetBird'), '')
        self.proc.open.assert_not_called()
        self.cred = struct.pack('iII', 321, 0, 0)
        with mock.patch.dict(self.stats, {'ns/net': self.other}):
            self.assertEqual(tunnels._tun_device('NetBird'), '')
        os.write(self.writer, b'x')
        self.assertEqual(tunnels._tun_device('NetBird'), '')
        self.files.assert_not_called()

    def test_peer_exit_during_fdinfo_read_invalidates_name(self):
        def exit_peer(path, *args, **kwargs):
            os.write(self.writer, b'x')
            return BytesIO(self.info[path])

        self.files.side_effect = exit_peer
        self.assertEqual(tunnels._tun_device('NetBird'), '')
        self.files.assert_called_once()

    def test_incomplete_or_ambiguous_evidence_is_not_a_device(self):
        self.add_fd('8', info=b'iff:\tnorth.2-qa\n')
        self.assertEqual(tunnels._tun_device('Tailscale'), 'north.2-qa')
        for raw in (b'', b'pos:\t0\n', b'iff:\t\n', b'iff:\tbad/name\n', b'iff:\tother\n',
                    b'iff:\tnorth.2-qa\niff:\tnorth.2-qa\n', b'iff:\tnorth.2-qa',
                    b'iff:\tnorth.2-qa\n' + b'x' * 4096 + b'\n'):
            with self.subTest(size=len(raw)), mock.patch.dict(self.info, {'fdinfo/8': raw}):
                self.assertEqual(tunnels._tun_device('Tailscale'), '')
        with mock.patch.object(tunnels, '_MAX_FDS', 3):
            self.assertEqual(tunnels._tun_device('Tailscale'), '')
        self.files.side_effect = PermissionError()
        self.assertEqual(tunnels._tun_device('Tailscale'), '')
        self.proc.open.side_effect = PermissionError()
        self.assertEqual(tunnels._tun_device('NetBird'), '')

    def test_stalled_proc_read_has_a_caller_deadline(self):
        release = threading.Event()
        blocked = []

        def stall(*args, **kwargs):
            blocked.append(threading.current_thread())
            release.wait(1)
            raise PermissionError

        self.files.side_effect = stall
        try:
            self.assertEqual(tunnels._tun_device('Tailscale'), '')
            self.assertEqual(len(blocked), 1)
            self.assertIsNot(blocked[0], threading.current_thread())
            self.assertTrue(blocked[0].is_alive())
            self.assertEqual(tunnels._tun_device('Tailscale'), '')
            self.assertEqual(len(blocked), 1)
        finally:
            release.set()
            for thread in blocked:
                if thread is not threading.current_thread():
                    thread.join(1)


class ProbeTests(TestCase):
    def test_read_only_command_limits_output_environment_and_wall_clock(self):
        original = subprocess.Popen

        def synthetic(argv, **kwargs):
            self.assertEqual(tuple(argv), ('/usr/bin/zerotier-cli', 'listnetworks', '-j'))
            self.assertFalse(kwargs.get('shell'))
            self.assertEqual(kwargs.get('env'), {'LC_ALL': 'C', 'PATH': '/usr/bin'})
            self.assertEqual(kwargs['stdin'], subprocess.DEVNULL)
            self.assertEqual(kwargs['stderr'], subprocess.DEVNULL)
            return original(['/usr/bin/python3', '-IBS', '-c', program], **kwargs)

        for program, expected in [("print('[1]')", [1]),
                                  ("print('[1]' + ' ' * 2000000)", None),
                                  ("print('[1]'); raise SystemExit(2)", None),
                                  ("print('[1]', flush=True); import time; time.sleep(3)", None),
                                  ('''print('{"a":1,"a":2}')''', None)]:
            with self.subTest(program=program), mock.patch('subprocess.Popen', side_effect=synthetic):
                self.assertEqual(tunnels._query('zerotier-cli', 'listnetworks', '-j'), expected)
        with mock.patch('subprocess.Popen') as popen:
            self.assertIsNone(tunnels._query('zerotier-cli', 'join'))
            popen.assert_not_called()