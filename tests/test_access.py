"""Installation profile boundaries, using only synthetic private state."""
import asyncio
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase, mock

from reactor import access, app, native, network
from reactor.routing import Rejected
from test_selector_access import answer


class ProfileFileTests(TestCase):
    def setUp(self):
        self.private = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.private / 'access-profile'

    def test_installer_import_needs_only_stdlib(self):
        src = Path(__file__).resolve().parents[1] / 'src'
        probe = subprocess.run([sys.executable, '-I', '-S', '-B', '-c',
                                'import sys; sys.path.insert(0, sys.argv[1]); '
                                'from reactor.access import read_profile, write_profile', str(src)],
                               cwd=self.private, capture_output=True, text=True)
        self.assertEqual(probe.returncode, 0, probe.stderr)

    def test_round_trip_missing_and_atomic_replacement(self):
        self.assertEqual(access.read_profile(self.private), 'local')
        self.assertFalse(self.path.exists())
        for profile in ('network', 'local'):
            previous = self.path.stat().st_ino if self.path.exists() else None
            self.assertIsNone(access.write_profile(self.private, profile))
            info = self.path.stat()
            self.assertNotEqual(info.st_ino, previous)
            self.assertEqual((info.st_uid, stat.S_IMODE(info.st_mode), info.st_nlink),
                             (os.getuid(), 0o600, 1))
            self.assertEqual(self.path.read_bytes(), (profile + '\n').encode())
            self.assertEqual(access.read_profile(self.private), profile)
        self.assertEqual(list(self.private.iterdir()), [self.path])

    def assert_unsafe(self):
        before = self.path.lstat()
        with self.assertRaises((ValueError, OSError)):
            access.read_profile(self.private)
        with self.assertRaises((ValueError, OSError)):
            access.write_profile(self.private, 'network')
        self.assertEqual(before.st_ino, self.path.lstat().st_ino)

    def test_exact_bytes_and_invalid_write(self):
        for raw in (b'', b'local', b'network', b'NETWORK\n', b' local\n', b'local\r\n',
                    b'network\n\x00', b'\xff', b'network\n' + b'x' * 65536):
            with self.subTest(size=len(raw), prefix=raw[:8]):
                self.path.write_bytes(raw)
                self.path.chmod(0o600)
                self.assert_unsafe()
                self.assertEqual(self.path.read_bytes(), raw)
        self.path.unlink()
        for profile in ('network\n', 'LOCAL', ''):
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                access.write_profile(self.private, profile)
        self.assertFalse(self.path.exists())

    def test_regular_owner_only_single_link(self):
        self.path.write_bytes(b'network\n')
        for mode in (0o400, 0o640, 0o700, 0o4600):
            with self.subTest(mode=mode):
                self.path.chmod(mode)
                self.assert_unsafe()
        self.path.chmod(0o600)
        with mock.patch.object(os, 'getuid', return_value=self.path.stat().st_uid + 1):
            self.assert_unsafe()
        target = self.private / 'other'
        target.hardlink_to(self.path)
        self.assert_unsafe()
        self.path.unlink()
        self.path.symlink_to(target)
        self.assert_unsafe()
        self.assertEqual(target.read_bytes(), b'network\n')
        target.unlink()
        self.assert_unsafe()
        self.path.unlink()
        self.path.mkdir()
        self.assert_unsafe()

    def test_fifo_refused_without_waiting_for_writer(self):
        os.mkfifo(self.path, 0o600)
        src = Path(__file__).resolve().parents[1] / 'src'
        probe = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', '''
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from reactor.access import read_profile, write_profile
for fn, args in ((read_profile, ()), (write_profile, ('network',))):
    try:
        fn(Path.cwd(), *args)
    except (ValueError, OSError):
        continue
    raise AssertionError('accepted FIFO')
''', str(src)], cwd=self.private, capture_output=True, text=True, timeout=2)
        self.assertEqual(probe.returncode, 0, probe.stderr)
        self.assertTrue(self.path.is_fifo())

    def test_writer_refuses_stale_expected_profile_before_staging(self):
        with self.assertRaisesRegex(OSError, 'changed'):
            access.write_profile(self.private, 'local', expected_previous='network')
        self.assertFalse(self.path.exists())
        access.write_profile(self.private, 'network', expected_previous='local')
        with self.assertRaisesRegex(OSError, 'changed'):
            access.write_profile(self.private, 'local', expected_previous='local')
        self.assertEqual(self.path.read_bytes(), b'network\n')
        self.assertEqual(list(self.private.iterdir()), [self.path])

    def test_failed_replace_and_missing_readback_are_not_success(self):
        with mock.patch.object(os, 'replace', return_value=None), self.assertRaises(OSError):
            access.write_profile(self.private, 'local')
        self.assertFalse(self.path.exists())
        access.write_profile(self.private, 'network')
        with mock.patch.object(os, 'replace', side_effect=OSError), self.assertRaises(OSError):
            access.write_profile(self.private, 'local')
        self.assertEqual(access.read_profile(self.private), 'network')
        self.assertEqual(list(self.private.iterdir()), [self.path])


class AccessTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.private = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.dict(os.environ, HOME=str(self.private), XDG_STATE_HOME=str(self.private)))
        self.enterContext(mock.patch.multiple(app, PRIVATE=self.private, RUN=self.private, gpus=lambda: []))
        self.enterContext(mock.patch.object(native, 'topology', return_value=[]))
        for name, char in [('api', 'a'), ('pair', 'b'), ('jev', 'j')]:
            native.atomic(self.private / (name + '.key'), char * 40)
        self.profile = self.private / 'access-profile'
        self.grant = self.private / 'network.json'
        self.tcp = self.enterContext(mock.patch.object(app.web, 'TCPSite'))
        self.tcp.return_value.start = mock.AsyncMock()
        self.scan = self.enterContext(mock.patch.object(network, 'discover', return_value=[]))

    async def test_only_private_file_selects_network_at_startup(self):
        cfg = dict(accessProfile='network', network=True, networkPort=19483)
        for raw in (None, 'local\n', 'network', 'network\n\n'):
            with self.subTest(raw=raw):
                if raw is not None:
                    native.atomic(self.profile, raw)
                self.assertEqual(app.Reactor(cfg).snapshot().get('accessProfile'), 'local')
        native.atomic(self.profile, 'network\n')
        self.profile.chmod(0o644)
        self.assertEqual(app.Reactor(cfg).snapshot()['accessProfile'], 'local')
        self.profile.chmod(0o600)
        reactor = app.Reactor({'accessProfile': 'local'})
        await reactor.network.load()
        status = reactor.snapshot()
        self.assertEqual(status['accessProfile'], 'network')
        self.assertFalse(status['network']['active'])
        access.write_profile(self.private, 'local')
        self.assertEqual(reactor.snapshot()['accessProfile'], 'network')
        self.assertEqual(app.Reactor(cfg).snapshot()['accessProfile'], 'local')
        self.profile.unlink()
        self.profile.symlink_to('missing')
        self.assertEqual(app.Reactor(cfg).snapshot()['accessProfile'], 'local')
        self.scan.assert_not_called()
        self.tcp.assert_not_called()

    def test_app_import_does_not_require_tunnel_support(self):
        src = Path(__file__).resolve().parents[1] / 'src'
        probe = subprocess.run([sys.executable, '-I', '-B', '-c',
                                'import sys; sys.path.insert(0, sys.argv[1]); '
                                'from reactor import app; assert "reactor.tunnels" not in sys.modules',
                                str(src)], cwd=self.private, capture_output=True, text=True)
        self.assertEqual(probe.returncode, 0, probe.stderr)

    async def test_local_startup_ignores_proxy_and_vpn_restart_grants(self):
        vpn = 'vpn:office:10.1.2.3'
        grants = [dict(target='proxy:https://api.example/v1'),
                  dict(target=vpn, bindings=[dict(target=vpn, kind='WireGuard', source='local', network_id='')])]
        for grant in grants:
            with self.subTest(target=grant['target']):
                raw = json.dumps(dict(grant, salt='a'*64))
                native.atomic(self.grant, raw)
                reactor = app.Reactor({'accessProfile': 'network'})
                reactor.pool.start = mock.AsyncMock()
                reactor.pool.stop = mock.AsyncMock()
                reactor.sources.load = mock.Mock()
                reactor.refresh_devices = mock.AsyncMock()
                reactor.agents.publish = mock.Mock(return_value=True)
                self.tcp.reset_mock()
                with mock.patch.object(asyncio.get_running_loop(), 'add_signal_handler',
                                       side_effect=lambda sig, stop: stop()), \
                        mock.patch.object(app.web, 'UnixSite') as unix, mock.patch('builtins.print'), \
                        mock.patch.object(app.aiohttp, 'ClientSession'):
                    unix.return_value.start = mock.AsyncMock()
                    await reactor.serve()
                self.tcp.assert_called_once_with(mock.ANY, '127.0.0.1', reactor.port)
                self.scan.assert_not_called()
                self.assertEqual(self.grant.read_text(), raw)
                self.assertFalse(reactor.network.salt)
                self.assertFalse(reactor.network.listeners)
                self.assertEqual(reactor.agents.publish.call_args_list[0].args[0]['accessProfile'], 'local')

    async def test_local_rejects_all_network_ipc_before_dispatch(self):
        access.write_profile(self.private, 'local')
        reactor = app.Reactor({'accessProfile': 'network'})
        change = reactor.network.change = mock.AsyncMock()
        token = reactor.network.token = mock.Mock(return_value='synthetic')
        reactor.publish = mock.Mock()
        with mock.patch.dict(sys.modules, {'reactor.tunnels': None}):
            for action in ('info', 'read', 'copy', 'on', 'add', 'remove', 'rotate', 'off', 'unknown'):
                for current in (True, False):
                    with self.subTest(action=action, current=current):
                        data = dict(action='network-' + action, value='vpn:office:10.1.2.3')
                        if current:
                            data['generation'] = reactor.generation
                        req = SimpleNamespace(method='POST', path='/action', json=mock.AsyncMock(return_value=data))
                        res = await app.errors(req, reactor.control)
                        self.assertEqual(res.status, 403)
                        self.assertEqual(json.loads(res.body)['error']['code'], 'network_disabled')
        change.assert_not_called()
        token.assert_not_called()
        reactor.publish.assert_not_called()
        self.scan.assert_not_called()

    async def test_local_lower_network_rejects_direct_use(self):
        access.write_profile(self.private, 'local')
        net = app.Reactor({}).network
        access.write_profile(self.private, 'network')  # no authority change while running
        for action, value in [('on', 'proxy:https://api.example/v1'), ('add', 'vpn:office:10.1.2.3'),
                              ('remove', ''), ('rotate', ''), ('off', ''), ('info', ''), ('read', '')]:
            with self.subTest(action=action):
                with self.assertRaises(Rejected) as caught:
                    await net.change('network-' + action, value)
                self.assertEqual((caught.exception.status, caught.exception.code), (403, 'network_disabled'))
        with self.assertRaisesRegex(Rejected, 'network_disabled'):
            net.token()
        with self.assertRaisesRegex(Rejected, 'network_disabled'):
            net.authorize(SimpleNamespace(app={}), b'Bearer synthetic')
        self.assertFalse(self.grant.exists())
        self.scan.assert_not_called()
        self.tcp.assert_not_called()

    async def test_loopback_models_auto_jev_and_owner_cloud_independent_of_profile(self):
        native.atomic(self.private / 'jev-enabled', 'on\n')
        config = {'models': [{'id': 'small'}]}
        native.atomic(self.private / 'config.json', json.dumps(config))
        original = {p: p.read_bytes() for p in self.private.iterdir()}
        for profile in ('local', 'network'):
            with self.subTest(profile=profile):
                access.write_profile(self.private, profile)
                reactor = app.Reactor(config)
                reactor.pool.available = lambda: {'small': dict(id='small', role='cpu', ctx=8192,
                                                                description='Summaries', rank=50)}
                reactor.pool.can_load = mock.Mock(return_value=True)
                reactor.agents.publish = mock.Mock(return_value=True)
                reactor.cloud = 'connected'
                reactor.session = mock.Mock()
                reactor.session.post.side_effect = answer()
                reactor.forward = mock.AsyncMock(side_effect=lambda *args: args[-1])
                req = SimpleNamespace(remote='127.0.0.1', host='localhost', headers={}, path='/v1/models',
                                      match_info={}, content_type='application/json')
                models = json.loads((await reactor.models(req)).body)['data']
                self.assertEqual([row['id'] for row in models], ['auto', 'small'])
                req.path = '/v1/chat/completions'
                messages = [dict(role='user', content='hello')]
                req.json = mock.AsyncMock(return_value=dict(model='auto', messages=messages))
                result = await reactor.chat(req)
                self.assertEqual((result['X-Reactor-Model'], result['X-Reactor-Selector']), ('small', 'jev'))
                reactor.session.post.assert_called_once()
                req.json = mock.AsyncMock(return_value=dict(model='codex', messages=messages))
                with self.assertRaises(Rejected):
                    await reactor.chat(req)
                req.headers = {'Authorization': 'Bearer ' + 'a'*40}

                async def cloud_reply(messages, **kwargs):
                    yield 'mock cloud'

                with mock.patch.object(app.cloud, 'answer', side_effect=cloud_reply) as cloud:
                    reply = await reactor.chat(req)
                    cloud.assert_called_once()
                self.assertEqual(json.loads(reply.body)['choices'][0]['message']['content'], 'mock cloud')
                self.assertEqual(reactor.snapshot()['accessProfile'], profile)
                self.assertEqual({p: p.read_bytes() for p in original}, original)
        self.scan.assert_not_called()
        self.tcp.assert_not_called()
