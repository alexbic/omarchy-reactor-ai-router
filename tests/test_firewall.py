"""Offline reactorctl tests: anonymous IPC only, no network, UFW or Polkit."""
from contextlib import contextmanager, nullcontext, redirect_stdout, redirect_stderr
import fcntl
from io import StringIO
import json
import os
from pathlib import Path
import runpy
import select
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from unittest import TestCase, mock

CLI = str(Path(__file__).resolve().parents[1] / 'reactorctl')
GEN = '0123456789abcdef'
DEV, IP, NET = 'ztabc123', '10.77.0.9', '10.77.0.0/24'
PAIR = f'vpn:{DEV}:{IP}'
ARGS = [PAIR, '--generation', GEN]
SCOPE = ['--subnet', NET, '--port', '19482']


def cli(*args):
    out, err = StringIO(), StringIO()
    with mock.patch.object(sys, 'argv', [CLI, *args]), mock.patch.object(sys, 'path', sys.path[:]), \
            redirect_stdout(out), redirect_stderr(err):
        try:
            runpy.run_path(CLI, run_name='__main__')
        except SystemExit as exc:
            code = exc.code
        else:
            code = 0
    return code, out.getvalue(), err.getvalue()


class Arguments(TestCase):
    def test_exact_arguments_required_even_for_info(self):
        with mock.patch('http.client.HTTPConnection.request') as send, mock.patch('subprocess.run') as run:
            for values in ([], [PAIR], [PAIR, '--gen', GEN], ['--generation', GEN, PAIR],
                           [*ARGS, *SCOPE], [*ARGS, '--model', 'x'], [*ARGS, '--generation', GEN], [PAIR, '--generation', ''],
                           ['proxy:https://secret/v1', *ARGS[1:]], ['vpn:wg+:10.1.1.1', *ARGS[1:]],
                           ['vpn:wg0:fd00::1', *ARGS[1:]], ['vpn:wg0:8.8.8.8', *ARGS[1:]]):
                code, out, err = cli('firewall-info', *values)
                self.assertEqual(out, '{"state":"unavailable","subnet":"","port":0}\n')
                self.assertEqual(err, '')
                self.assertNotEqual(code, 0)
            send.assert_not_called()
            run.assert_not_called()


TAG = 'REACTOR-ZeroTier-19482'
HEADER = f'### tuple ### allow tcp 19482 {IP} any {NET} in_{DEV} comment={TAG.encode().hex()}'
BODY = f'-A ufw-user-input -i {DEV} -p tcp -d {IP} --dport 19482 -s {NET} -j ACCEPT'
OWN = HEADER + '\n' + BODY + '\n'
PREFIX = '*filter\n:ufw-user-input - [0:0]\n:ufw-user-output - [0:0]\n:ufw-user-forward - [0:0]\n### RULES ###\n'


class Firewall(TestCase):
    def setUp(self):
        from reactor import firewall

        self.edit = self.enterContext(mock.patch.object(firewall, '_isolated_edit', wraps=firewall._edit))
        self.binding = dict(name=DEV, ip=IP, kind='ZeroTier', url=f'http://{IP}:19482/v1')
        self.net = dict(active=True, mode='vpn', bindings=[self.binding], port=19482)
        self.status = dict(accessProfile='network', generation=GEN, network=self.net, port=19480,
                           suffix='SECRET')
        self.inventory = dict(interfaces=[dict(name=DEV, ip=IP, kind='ZeroTier')])
        self.addr = dict(family='inet', local=IP, prefixlen=24, scope='global')
        self.device = dict(ifname=DEV, ifindex=7, flags=['UP', 'LOWER_UP'], operstate='UNKNOWN',
                           addr_info=[self.addr])
        self.route = dict(dst=NET, dev=DEV, protocol='kernel', scope='link', prefsrc=IP, flags=[])
        self.addresses = [self.device]
        self.link = dict(ifname=DEV, ifindex=7, linkinfo=dict(info_kind='tun', info_data=dict(type='tap')))
        self.routes = [dict(dst='default', gateway='192.168.1.1', dev='eth0'), self.route]
        self.conf = 'ENABLED=yes\nLOGLEVEL=low\n'
        self.rules = OWN
        self.sent, self.commands, self.effects = [], [], []
        self.writes = []
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(mock.patch.object(firewall.ufw, '_PENDING', str(root / 'pending')))
        self.lock = self.enterContext((root / 'lock').open('wb'))
        self.enterContext(mock.patch.object(firewall.ufw, '_trusted'))
        self.on_expect = self.on_write = self.after_write = lambda: None
        self.expect_code = self.pk_code = 0
        self.expect_stdout = b'ok\n'
        self.persist = True
        self.live = None
        self.publication_error = None
        self.enterContext(mock.patch.dict('os.environ', {
            'HOME': '/case', 'PRIVATE_ENV': 'SECRET', 'OMARCHY_PATH': '/untrusted', 'WAYLAND_DISPLAY': 'wayland-test',
        }, clear=True))
        self.enterContext(mock.patch('http.client.HTTPConnection.request', side_effect=self.send))
        self.enterContext(mock.patch('http.client.HTTPConnection.getresponse', side_effect=self.receive))
        self.enterContext(mock.patch('os.getuid', return_value=1001))
        self.enterContext(mock.patch('os.geteuid', return_value=1001))
        self.enterContext(mock.patch('subprocess.run', side_effect=self.run_process))
        self.enterContext(mock.patch('reactor.firewall._locked')).return_value.__enter__.return_value = 45
        self.enterContext(mock.patch('reactor.ufw_transaction._read', side_effect=self.read))
        self.enterContext(mock.patch('reactor.ufw_transaction._program'))

    def send(self, method, path, body, headers):
        self.sent.append((method, path, json.loads(body) if body else None))

    def receive(self):
        doc = self.status if self.sent[-1][0] == 'GET' else self.inventory
        return mock.Mock(status=200, read=lambda size: json.dumps(doc).encode())

    def read(self, fd, name, *, fingerprint=None):
        if name == 'ufw.conf':
            return self.conf
        if name == 'user.rules':
            return PREFIX + self.rules + '### END RULES ###\nCOMMIT\n'
        raise AssertionError(name)

    def run_process(self, argv, **kwargs):
        self.commands.append(argv)
        if argv[0] != '/usr/bin/ip':
            self.effects.append((argv, kwargs))
            if argv[0] == '/usr/bin/omarchy-shell':
                self.on_expect()
                return subprocess.CompletedProcess(argv, self.expect_code, self.expect_stdout, b'SECRET')
            else:
                self.on_write()
                code = self.pk_code
                if self.persist and not code:
                    if argv[2] == '/usr/bin/ufw':
                        # Legacy handoff attempts a write without checking the post-Polkit state.
                        self.writes.append(argv[3])
                    else:
                        code = self.authorized(argv, kwargs['stdout'])
                        self.after_write()
            return subprocess.CompletedProcess(argv, code, b'SECRET', b'SECRET')
        doc = {'addr': self.addresses, 'route': self.routes, 'link': [self.link]}[argv[-1]]
        return subprocess.CompletedProcess(argv, 0, json.dumps(doc).encode(), b'SECRET')

    def authorized(self, argv, channel):
        from reactor import ufw_transaction as tx

        if self.live is None:
            self.live = OWN in self.rules

        def active(text):
            return self.live == (OWN in text)

        def apply(action, *args):
            self.live = action == '-A'
            self.writes.append('delete' if action == '-D' else 'allow')
            return ''

        def publish():
            if self.publication_error == 'replace':
                raise OSError('SECRET')
            self.rules = self.rules + OWN if self.live else self.rules.replace(OWN, '')
            if self.publication_error == 'sync':
                raise OSError('SECRET')

        confirm = tx._confirm
        with mock.patch.object(tx, '_native_lock', return_value=nullcontext(self.lock.fileno())), \
                mock.patch.object(tx, '_directory'), \
                mock.patch.object(tx, '_check_lock'), mock.patch.object(tx, '_check_directory'), \
                mock.patch.object(tx, '_preflight'), mock.patch.object(tx, '_active', side_effect=active), \
                mock.patch.object(tx, '_listener'), mock.patch.object(tx, '_stage', return_value=nullcontext(publish)), \
                mock.patch.object(tx, '_iptables', side_effect=apply), \
                mock.patch.object(tx, '_confirm', side_effect=lambda: confirm(channel)):
            try:
                return tx._transaction(argv[6:])
            except ValueError:
                return tx.FAILED

    def expect(self, state, verb='info', *, known=True):
        args = ARGS if verb == 'info' else [*ARGS, *SCOPE]
        code, out, err = cli('firewall-' + verb, *args)
        doc = dict(state=state, subnet=NET if known else '', port=19482 if known else 0)
        self.assertEqual(err, '')
        self.assertEqual(out, json.dumps(doc, separators=(',', ':')) + '\n')
        self.assertEqual(code == 0, state in ('missing', 'configured'))

    def test_edits_require_exact_scope_after_generation_before_probing(self):
        for verb in ('firewall-allow', 'firewall-remove', 'firewall-check',
                     'firewall-reconcile-allow', 'firewall-reconcile-remove'):
            self.rules = '' if verb == 'firewall-allow' else OWN
            for args in (ARGS, [*ARGS, *SCOPE[:2]], [*ARGS, *SCOPE[2:]],
                         [PAIR, *SCOPE, '--generation', GEN], [*ARGS, *SCOPE[2:], *SCOPE[:2]],
                         [*ARGS, '--net', NET, '--port', '19482'], [*ARGS, '--subnet', NET, '--p', '19482'],
                         [*ARGS, *SCOPE, *SCOPE]):
                with self.subTest(verb=verb, args=args):
                    code, out, err = cli(verb, *args)
                    self.assertNotEqual(code, 0)
                    self.assertEqual(out, '{"state":"unavailable","subnet":"","port":0}\n')
                    self.assertEqual(err, '')
        self.assertFalse(self.commands or self.sent)

    def test_subnet_change_since_info_refuses_before_expect_with_same_generation(self):
        self.rules = ''
        self.expect('missing')
        self.addr['prefixlen'] = 16
        self.route['dst'] = '10.77.0.0/16'
        self.commands.clear()
        self.expect('unavailable', 'allow', known=False)
        self.assertEqual(self.commands, [['/usr/bin/ip', '-j', '-4', op] for op in ('addr', 'route')])

    def test_port_change_since_info_refuses_removal_before_expect(self):
        self.expect('configured')
        self.net['port'] = 19483
        self.binding['url'] = f'http://{IP}:19483/v1'
        self.rules = OWN.replace('19482', '19483').replace(TAG.encode().hex(), b'REACTOR-ZeroTier-19483'.hex())
        self.commands.clear()
        self.expect('unavailable', 'remove', known=False)
        self.assertEqual(self.commands, [['/usr/bin/ip', '-j', '-4', op] for op in ('addr', 'route')])

    def test_confirmation_is_literal_not_normalized(self):
        for subnet, port in ((NET, '019482'), (NET, '+19482'), ('10.77.0.0/255.255.255.0', '19482')):
            with self.subTest(subnet=subnet, port=port):
                code, out, err = cli('firewall-remove', *ARGS, '--subnet', subnet, '--port', port)
                self.assertNotEqual(code, 0)
                self.assertEqual(out, '{"state":"unavailable","subnet":"","port":0}\n')
                self.assertEqual(err, '')
        self.assertFalse(self.effects)

    def test_saved_rule_and_absence_read_only_nonprimary(self):
        self.net['bindings'].insert(0, dict(name='wg0', ip='10.4.5.6', kind='WireGuard',
                                           url='http://10.4.5.6:19482/v1'))
        self.expect('configured')
        self.assertIn(('POST', '/action', dict(action='network-info', value='', generation=GEN)), self.sent)
        self.assertIn(('GET', '/status', None), self.sent)
        self.assertEqual(self.commands, [['/usr/bin/ip', '-j', '-4', op] for op in ('addr', 'route')])
        self.rules = ''
        self.expect('missing')
        self.edit.assert_not_called()

    def test_unrelated_rules_and_independent_binding_with_same_label(self):
        other = OWN.replace(DEV, 'ztsecond').replace('10.77.', '10.88.')
        ssh = ('### tuple ### allow tcp 22 0.0.0.0/0 any 0.0.0.0/0 in\n'
               '-A ufw-user-input -p tcp --dport 22 -j ACCEPT\n')
        self.rules = ssh + other
        self.expect('missing')
        self.rules += OWN
        self.expect('configured')

    def test_never_adopt_or_delete_a_collision(self):
        for self.rules in (OWN.split(' comment=')[0] + '\n' + BODY + '\n',
                           OWN.replace(TAG.encode().hex(), 'deadbeef'), OWN + OWN, HEADER + '\n',
                           BODY + '\n', OWN.replace('ACCEPT', 'DROP'), OWN.replace('-p tcp', '-p udp'),
                           OWN.replace('allow tcp', 'deny tcp'), OWN.replace(IP, IP + '/32'),
                           OWN.replace(NET, '10.77.0.0/16'), OWN.replace(DEV, 'zt+'),
                           OWN.replace(DEV, 'ztother'), OWN.replace(' -s ', ' ! -s '),
                           OWN.replace('allow tcp 19482', 'allow tcp 22'),
                           OWN.replace(' --dport 19482', ' --dport 22'), OWN + BODY + '\n'):
            with self.subTest(rule=self.rules):
                self.expect('conflict')
                for verb in ('allow', 'remove'):
                    self.expect('conflict', verb)
        self.assertTrue(all(argv[0] == '/usr/bin/ip' for argv in self.commands))

    def test_outside_output_rule_blocks_both_edits_before_authorization(self):
        for verb, self.rules in [('allow', ''), ('remove', OWN)]:
            manual = '-A ufw-user-output -p tcp --dport 43210 -j DROP\n'
            def read(fd, name, **kw):
                return self.read(fd, name, **kw).replace('COMMIT\n', manual + 'COMMIT\n')
            with mock.patch('reactor.ufw_transaction._read', side_effect=read):
                self.expect('conflict', verb)
        self.assertFalse(self.effects or self.writes)

    def test_no_probe_or_output_for_unapproved_target(self):
        for doc, changes in ((self.status, dict(accessProfile='local')), (self.status, dict(generation='stale')),
                            (self.net, dict(active=False)), (self.net, dict(active=1)), (self.net, dict(mode='proxy')),
                            (self.net, dict(bindings=[])), (self.net, dict(bindings=[self.binding] * 2)),
                            (self.net, dict(port=True)), (self.net, dict(port=19480)), (self.net, dict(port=65536)),
                            (self.binding, dict(name='wg0')), (self.binding, dict(kind='Anything')),
                            (self.inventory, dict(interfaces=[])),
                            (self.inventory, dict(interfaces=[dict(name=DEV, ip=IP, kind='WireGuard')]))):
            with self.subTest(changes=changes), mock.patch.dict(doc, changes):
                self.expect('unavailable', 'allow', known=False)
        self.assertFalse(self.commands)

    def test_no_guessing_subnet(self):
        for doc, changes in ((self.device, dict(flags=['UP'])), (self.device, dict(ifname='wg0')),
                             (self.addr, dict(prefixlen=0)), (self.addr, dict(prefixlen=32)),
                             (self.addr, dict(prefixlen=7)), (self.addr, dict(scope='host')),
                             (self.addr, dict(local='10.77.0.3')), (self.addr, dict(tentative=True)),
                             (self.route, dict(scope='global')), (self.route, dict(dst='0.0.0.0/0')),
                             (self.route, dict(prefsrc='10.77.0.3')), (self.route, dict(dev='wg0')),
                             (self.route, dict(protocol='static')), (self.route, dict(flags=['linkdown'])),
                             (self.route, dict(gateway='10.77.0.1')), (self.route, dict(dst='10.77.0.0/16'))):
            with self.subTest(changes=changes), mock.patch.dict(doc, changes):
                self.expect('unavailable', known=False)
        self.routes.append(dict(self.route, dev='eth0'))
        self.expect('unavailable', known=False)
        self.routes.pop()
        self.addresses.append(dict(self.device, ifname='eth0', ifindex=8))
        self.expect('unavailable', known=False)
        self.assertTrue(all(argv[0] == '/usr/bin/ip' for argv in self.commands))

    def test_disabled_unreadable_or_unsupported_ufw(self):
        for self.conf in ('', 'ENABLED=no', '# ENABLED=yes', 'ENABLED=yes\nENABLED=no', 'ENABLED=yes\nenabled=no'):
            self.expect('unavailable', known=False)
        with mock.patch('reactor.ufw_transaction._read', side_effect=PermissionError('SECRET')):
            self.expect('unavailable', known=False)
        with mock.patch('reactor.ufw_transaction._read', side_effect=['ENABLED=yes', '# SECRET']):
            self.expect('unavailable', known=False)

    def test_exact_explicit_edit_and_independent_readback(self):
        from reactor import firewall

        self.rules = ''
        for verb, state in [('allow', 'configured'), ('remove', 'missing')]:
            self.effects.clear()
            self.sent.clear()
            self.expect(state, verb)
            (expect, registration), (run, params) = self.effects
            command = run[2:]
            self.assertEqual(command[:4], ['/usr/bin/python3', '-IBS', '-c', firewall._BOOTSTRAP])
            self.assertRegex(command[4], '^[0-9a-f]{64}$')
            self.assertEqual(command[5:], ['7', 'ZeroTier', 'UFW', 'delete' if verb == 'remove' else 'allow',
                                           DEV, NET, IP, '19482'])
            self.assertEqual(params['input'], firewall._payload())
            self.assertNotIn('stdin', params)
            self.assertEqual(registration['stdin'], subprocess.DEVNULL)
            self.assertEqual(expect[:-1], ['/usr/bin/omarchy-shell', 'omarchy.polkit', 'expect', ' '.join(command)])
            self.assertFalse(any(s in expect[-1] for s in (IP, DEV, NET, 'SECRET')))
            self.assertEqual(run, ['/usr/bin/pkexec', '--disable-internal-agent', *command])
            fixed = {'PATH': '/usr/bin', 'LC_ALL': 'C'}
            self.assertEqual(params['env'], fixed)
            self.assertEqual(registration['env'], dict(fixed, OMARCHY_PATH='/usr/share/omarchy',
                                                      WAYLAND_DISPLAY='wayland-test'))
            self.assertEqual(registration['stdout'], subprocess.PIPE)
            self.assertGreater(params['stdout'], 2)
            for options in (registration, params):
                self.assertEqual(options['stderr'], subprocess.DEVNULL)
                self.assertFalse(options.get('shell'))
                self.assertNotIn('PRIVATE_ENV', options['env'])
                self.assertEqual(options['cwd'], '/')
            self.assertEqual(sum(method == 'POST' for method, *_ in self.sent), 4)
            self.effects.clear()
            self.expect('conflict', verb)
            self.assertFalse(self.effects)

        self.assertEqual(self.writes, ['allow', 'delete'])

    def test_opposite_edit_after_split_refuses_without_authorization(self):
        for verb, split, opposite, final in [('allow', 'live-only', 'remove', 'configured'),
                                             ('remove', 'saved-only', 'allow', 'missing')]:
            with self.subTest(split=split, opposite=opposite), TemporaryDirectory() as tmp, \
                    mock.patch('reactor.ufw_transaction._PENDING', str(Path(tmp) / 'pending')):
                original = '' if verb == 'allow' else OWN
                self.rules, self.live = original, bool(original)
                self.writes.clear()
                self.publication_error = 'replace'
                self.expect(split, verb)
                self.publication_error = None

                self.effects.clear()
                self.edit.reset_mock()
                self.expect('conflict', opposite)
                self.edit.assert_not_called()
                self.assertFalse(self.effects)
                self.assertEqual((self.rules, self.live), (original, not bool(original)))

                self.expect(split, 'check')
                self.expect(final, 'reconcile-' + verb)
                self.expect(final, 'check')
                self.assertEqual(self.writes, ['allow' if verb == 'allow' else 'delete'])

    def test_each_check_and_file_only_repair_has_its_own_authorization(self):
        self.rules = ''
        for verb, old, split, new in [('allow', 'missing', 'live-only', 'configured'),
                                      ('remove', 'configured', 'saved-only', 'missing')]:
            self.effects.clear()
            self.publication_error = 'replace'
            self.expect(split, verb)
            self.publication_error = None
            self.expect(old)  # info deliberately knows only the file
            self.expect(split, 'check')
            self.expect(new, 'reconcile-' + verb)
            self.expect(new, 'check')
            self.expect('conflict', 'reconcile-' + verb)
            self.assertEqual([cmd[0] for cmd, _ in self.effects],
                             ['/usr/bin/omarchy-shell', '/usr/bin/pkexec'] * 5)
            self.assertEqual([cmd[10] for cmd, _ in self.effects[1::2]],
                             ['delete' if verb == 'remove' else verb, 'check', 'reconcile-' + verb,
                              'check', 'reconcile-' + verb])
        self.assertEqual(self.writes, ['allow', 'delete'])

    def test_sync_error_and_lost_result_never_report_success(self):
        self.rules = ''
        self.publication_error = 'sync'
        self.expect('both-present', 'allow')
        self.expect('both-absent', 'remove')
        for self.pk_code in (-9, 137, 14):
            self.expect('uncertain', 'allow')
        self.assertEqual(self.writes, ['allow', 'delete'])

    def test_no_successful_check_without_a_handshake(self):
        self.persist = False
        self.expect('uncertain', 'check')
        self.assertFalse(self.writes)

    def test_check_and_recovery_reject_post_prompt_changes(self):
        for verb in ('check', 'reconcile-allow', 'reconcile-remove'):
            with self.subTest(verb=verb):
                self.rules = OWN if verb == 'reconcile-remove' else ''
                self.effects.clear()
                self.on_write = lambda: setattr(self, 'rules', OWN.replace(TAG.encode().hex(), '4142'))
                self.expect('conflict', verb)
                self.assertEqual(len(self.effects), 2)
                self.assertFalse(self.writes)

    def test_cancellation_or_failure_does_not_claim_success(self):
        self.rules = ''
        for self.pk_code, state in ((126, 'cancelled'), (127, 'failed'), (1, 'failed')):
            self.expect(state, 'allow')
        self.pk_code, self.persist = 0, False
        self.expect('uncertain', 'allow')
        self.rules = OWN
        self.expect('uncertain', 'remove')

        self.assertFalse(self.writes)

    def test_expect_requires_success_and_exact_ipc_ack_before_pkexec(self):
        for code, output in ((0, b''), (0, b'OMARCHY_PATH is not set\n'), (0, b'OK'),
                             (0, b'ok\nSECRET'), (1, b'ok\n')):
            with self.subTest(code=code, output=output):
                self.effects.clear()
                self.rules = OWN
                self.expect_code, self.expect_stdout = code, output
                self.expect('failed', 'remove')
                self.assertEqual([cmd[0] for cmd, _ in self.effects], ['/usr/bin/omarchy-shell'])

    def test_collision_after_expect_or_lost_listener_fences_edit(self):
        self.on_expect = lambda: setattr(self, 'rules', OWN.replace(TAG.encode().hex(), '4142'))
        self.expect('conflict', 'remove')
        self.assertEqual(len(self.effects), 1)
        self.rules = ''
        self.on_expect = lambda: self.net.update(active=False)
        self.expect('failed', 'allow', known=False)
        self.assertEqual(len(self.effects), 2)

    def test_admin_replacement_during_polkit_is_untouched(self):
        for verb, replacement in [('allow', OWN.replace(TAG.encode().hex(), '4142')),
                                  ('remove', OWN.replace('ACCEPT', 'DROP')),
                                  ('remove', OWN.replace(TAG.encode().hex(), '4142'))]:
            with self.subTest(verb=verb, replacement=replacement):
                self.rules = '' if verb == 'allow' else OWN
                self.effects.clear()
                self.writes.clear()
                self.on_write = lambda: setattr(self, 'rules', replacement)
                _, out, _ = cli('firewall-' + verb, *ARGS, *SCOPE)
                self.assertEqual(len(self.effects), 2)
                self.assertFalse(self.writes)
                self.assertEqual(self.rules, replacement)
                self.assertEqual(json.loads(out)['state'], 'conflict')

    def test_wrong_device_for_an_otherwise_unique_address(self):
        self.device['addr_info'] = []
        self.addresses.append(dict(self.device, ifname='eth0', ifindex=8, addr_info=[self.addr]))
        self.expect('unavailable', 'remove', known=False)
        self.assertFalse(self.effects)

    def test_after_polkit_stale_generation_or_listener_never_writes(self):
        for verb, original in [('allow', ''), ('remove', OWN)]:
            for doc, change in ((self.status, dict(generation='fedcba9876543210')),
                                (self.net, dict(active=False)), (self.net, dict(bindings=[])),
                                (self.inventory, dict(interfaces=[]))):
                with self.subTest(verb=verb, change=change), mock.patch.dict(doc):
                    self.rules = original
                    self.live = bool(original)
                    def change_status(document: dict = doc, updates: dict = change):
                        document.update(updates)
                    self.on_write = change_status
                    self.expect('failed', verb, known=False)
                    self.assertFalse(self.writes)
                    self.assertEqual(self.rules, original)

    def test_non_vpn_device_during_polkit_never_writes(self):
        self.link = dict(ifname=DEV, ifindex=7, linkinfo=dict(info_kind='dummy'))
        self.expect('failed', 'remove')
        self.assertEqual(self.rules, OWN)
        self.assertEqual(len(self.effects), 2)

    def test_post_edit_change_does_not_claim_success_or_retry(self):
        self.after_write = lambda: self.device.update(ifindex=19)
        self.expect('uncertain', 'remove')
        self.assertEqual(self.rules, '')
        self.assertEqual(len(self.effects), 2)

    def test_changed_ifindex_during_polkit_never_writes(self):
        self.on_write = lambda: self.device.update(ifindex=19)
        self.expect('failed', 'remove', known=False)
        self.assertEqual(self.rules, OWN)  # link changed while Polkit was open
        self.assertEqual(len(self.effects), 2)

    def test_edited_or_replaced_unrelated_rule_is_not_success(self):
        other = OWN.replace(DEV, 'ztsecond').replace('10.77.', '10.88.')
        self.rules = other
        self.on_write = lambda: setattr(self, 'rules', '')
        self.expect('conflict', 'allow')
        self.assertEqual(len(self.effects), 2)

    def test_failed_or_missing_privileged_boundary_has_no_direct_fallback(self):
        for error in (FileNotFoundError('SECRET'), subprocess.TimeoutExpired('SECRET', 120)):
            self.effects.clear()
            self.on_write = mock.Mock(side_effect=error)
            self.expect('uncertain' if isinstance(error, subprocess.TimeoutExpired) else 'failed', 'remove')
            self.assertEqual(self.rules, OWN)
            self.assertEqual([args[0] for args, _ in self.effects], ['/usr/bin/omarchy-shell', '/usr/bin/pkexec'])
        self.effects.clear()
        with mock.patch('reactor.firewall._payload', side_effect=ValueError('SECRET')):
            self.expect('failed', 'remove', known=False)
        self.assertFalse(self.effects)

    def test_no_edit_when_another_client_holds_lock(self):
        with mock.patch('reactor.firewall._locked', side_effect=BlockingIOError('SECRET')):
            self.expect('unavailable', 'remove', known=False)
            self.assertFalse(self.sent or self.commands)


@contextmanager
def _test_lock(root):
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield fd
    finally:
        os.close(fd)


def _wait_for(path):
    deadline = time.monotonic() + 5
    while not path.exists():
        if time.monotonic() >= deadline:
            raise TimeoutError(path.name)
        time.sleep(0.01)


def _client():
    """Disposable reactorctl with a real directory lock and no external calls."""
    from reactor import firewall

    root, verb = Path(sys.argv[1]), sys.argv[2]
    rule = firewall.Rule(DEV, IP, 'ZeroTier', 19482, NET, 7)
    edited = False

    def pause(stage):
        with (root / 'events').open('a') as log:
            print(verb, stage, file=log)
        (root / stage).touch()
        _wait_for(root / ('resume-' + stage))

    def run(argv, **kwargs):
        nonlocal edited
        if argv[0] == '/usr/bin/omarchy-shell':
            return subprocess.CompletedProcess(argv, 0, b'ok')
        assert argv[0] == '/usr/bin/pkexec'
        (root / 'worker').write_text(str(os.getpid()))
        pause('pkexec')
        firewall.ufw._confirm(kwargs['stdout'])
        edited = True
        return subprocess.CompletedProcess(argv, 0)

    def saved(fd, rule):
        if edited:
            pause('readback')
            if not os.path.samestat(os.fstat(fd), root.stat()):
                raise AssertionError('lost lock descriptor')
            (root / 'readback-done').touch()
        before, after = ('missing', 'configured') if verb == 'allow' else ('configured', 'missing')
        state = after if edited else before
        text = PREFIX + (OWN if state == 'configured' else '') + '### END RULES ###\nCOMMIT\n'
        return firewall.ufw.Snapshot(state, (), 'a' * 64, text)

    os.dup(1)  # Extra panel pipe: the worker must not keep stdout alive through it.
    with mock.patch.object(firewall, '_locked', lambda: _test_lock(root)), \
            mock.patch.object(firewall, '_resolve', return_value=rule), \
            mock.patch.object(firewall, '_saved', saved), mock.patch('subprocess.run', run), \
            mock.patch.object(firewall.ufw, '_program'), \
            mock.patch('os.getuid', return_value=1001), mock.patch('os.geteuid', return_value=1001):
        sys.argv = [CLI, 'firewall-' + verb, *ARGS, *SCOPE]
        runpy.run_path(CLI, run_name='__main__')


class EditLifetime(TestCase):
    def test_worker_loss_and_partial_results_cross_real_pipe(self):
        from reactor import firewall
        rule = firewall.Rule(DEV, IP, 'ZeroTier', 19482, NET, 7)
        before = firewall.ufw.Snapshot('missing', (), 'a' * 64)

        def killed(*args):
            os.kill(os.getpid(), signal.SIGKILL)

        with TemporaryDirectory() as tmp, _test_lock(Path(tmp)) as fd:
            for effect, expected in [(killed, 'uncertain'), (lambda *_: rule.result(''), 'uncertain'),
                                     (lambda *_: rule.result('live-only'), 'live-only'),
                                     (lambda *_: rule.result('both-present'), 'both-present')]:
                with self.subTest(state=expected), mock.patch.object(firewall, '_edit', side_effect=effect):
                    self.assertEqual(firewall._isolated_edit(fd, None, None, rule, before, 'firewall-allow'),
                                     rule.result(expected))

    def test_parent_death_does_not_release_lock_before_readback(self):
        tests = Path(__file__).resolve().parent
        for verb, sig in [('allow', signal.SIGKILL), ('remove', signal.SIGTERM)]:
            with self.subTest(verb=verb), TemporaryDirectory() as tmp:
                root = Path(tmp)
                cmd = [sys.executable, '-B', '-c', 'from test_firewall import _client; _client()', tmp, verb]
                env = {'PYTHONPATH': str(tests.parent / 'src'), 'HOME': tmp}
                with subprocess.Popen(cmd, cwd=tests, env=env, stdin=subprocess.DEVNULL,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE) as parent:
                    try:
                        _wait_for(root / 'pkexec')
                        worker = int((root / 'worker').read_text())
                        parent.send_signal(sig)
                        self.assertEqual(parent.wait(timeout=3), -sig)
                        with self.assertRaises(BlockingIOError):
                            with _test_lock(root):
                                pass
                        self.assertEqual(os.getsid(worker), worker)
                        self.assertEqual(parent.communicate(timeout=1), (b'', b''))
                        (root / 'resume-pkexec').touch()
                        _wait_for(root / 'readback')
                        with self.assertRaises(BlockingIOError):
                            with _test_lock(root):
                                pass
                        with os.fdopen(os.pidfd_open(worker), 'rb') as done:
                            (root / 'resume-readback').touch()
                            self.assertTrue(select.select([done], [], [], 3)[0])
                    finally:
                        (root / 'resume-pkexec').touch()
                        (root / 'resume-readback').touch()
                self.assertTrue((root / 'readback-done').exists())
                self.assertEqual((root / 'events').read_text(), f'{verb} pkexec\n{verb} readback\n')
                again = subprocess.run(cmd, cwd=tests, env=env, stdin=subprocess.DEVNULL,
                                       capture_output=True, timeout=5)
                self.assertEqual((again.returncode, again.stderr), (0, b''))
                self.assertEqual(json.loads(again.stdout), dict(
                    state='configured' if verb == 'allow' else 'missing', subnet=NET, port=19482))


class TrustedFiles(TestCase):
    def test_nofollow_root_owned_regular_single_link_stable_file(self):
        import os
        from types import SimpleNamespace
        from reactor import firewall

        info = dict(st_mode=0o100644, st_uid=0, st_nlink=1, st_dev=1, st_ino=3, st_ctime_ns=2, st_size=3)
        with mock.patch.object(os, 'open', return_value=73) as opened, \
                mock.patch.object(os, 'fdopen') as stream, mock.patch.object(os, 'fstat') as current, \
                mock.patch.object(os, 'stat') as latest:
            stream.return_value.__enter__.return_value.read.return_value = b'abc'
            current.return_value = latest.return_value = SimpleNamespace(**info)
            self.assertEqual(firewall.ufw._read(45, 'user.rules'), 'abc')
            self.assertTrue(opened.call_args.args[1] & os.O_NOFOLLOW)
            self.assertEqual(opened.call_args.kwargs['dir_fd'], 45)
            for change in (dict(st_mode=0o120644), dict(st_mode=0o100664), dict(st_nlink=2), dict(st_uid=1000)):
                current.return_value = SimpleNamespace(**(info | change))
                with self.assertRaises(ValueError):
                    firewall.ufw._read(45, 'user.rules')
            current.return_value = SimpleNamespace(**info)
            latest.return_value = SimpleNamespace(**(info | dict(st_ino=4)))
            with self.assertRaises(ValueError):
                firewall.ufw._read(45, 'user.rules')

    def test_lock_held_on_trusted_directory_until_exit(self):
        import os
        import fcntl
        from types import SimpleNamespace
        from reactor import firewall

        root = SimpleNamespace(st_uid=0, st_mode=0o40755)
        with mock.patch.object(os, 'open', return_value=73) as opened, \
                mock.patch.object(os, 'lstat', return_value=root), mock.patch.object(os, 'fstat', return_value=root), \
                mock.patch.object(os, 'close') as close, mock.patch.object(fcntl, 'flock') as lock:
            with firewall._locked() as fd:
                self.assertEqual(fd, 73)
                self.assertTrue(opened.call_args.args[1] & os.O_NOFOLLOW)
                lock.assert_called_once_with(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                close.assert_not_called()
            close.assert_called_once_with(73)