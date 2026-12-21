"""Only a temporary filesystem and an in-process systemd double; never elevate."""
from hashlib import sha256
import io
import os
from pathlib import Path
import signal
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
NAME = 'reactor-network-helper'
SERVICE, SOCKET = NAME + '.service', NAME + '.socket'
ZT_SOCKET = 'reactor-zt-status.socket'
ZT_TEMPLATE = 'reactor-zt-status@.service'
PROBE = 'reactor-zt-status@probe.service'
STOP = ('stop', SOCKET, SERVICE, ZT_SOCKET)
SOURCES = ('src/reactor/network_helper.py', 'src/reactor/tunnels.py',
           'ops/' + SERVICE, 'ops/' + SOCKET, 'ops/' + ZT_SOCKET, 'ops/' + ZT_TEMPLATE)
PAYLOAD = b''.join((REPO / path).read_bytes() for path in SOURCES)
UID = 1234


class HelperTests(unittest.TestCase):
    def setUp(self):
        from ops import helper_admin as admin
        self.admin = admin
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.lib = self.root / 'usr/local/lib' / NAME
        self.units = self.root / 'etc/systemd/system'
        self.drop = self.units / (SOCKET + '.d/10-user.conf')
        self.link = self.units / 'sockets.target.wants' / SOCKET
        self.node = self.root / 'run' / (NAME + '.sock')
        self.zt_node = self.root / 'run/reactor-zt-status.sock'
        self.cli = self.root / 'usr/bin/zerotier-cli'
        self.cli.parent.mkdir(parents=True)
        self.cli.touch(mode=0o755)
        self.zt_active = False
        self.shown = []
        for directory in (self.units, self.lib.parent, self.node.parent):
            directory.mkdir(parents=True)
        self.enterContext(patch.object(admin, 'ROOT', self.root))
        self.enterContext(patch.object(admin, 'OWNER', (os.getuid(), os.getgid())))
        self.enterContext(patch.object(os, 'geteuid', return_value=0))
        self.enterContext(patch.dict(os.environ, {'PKEXEC_UID': str(UID)}, clear=True))
        self.runner = self.enterContext(patch.object(subprocess, 'run', side_effect=self.systemctl))
        self.effects = []
        self.active = False
        self.service_active = False
        self.extra_drop = ''
        self.fail_command = ''
        # Model both /run nodes without opening any actual sockets.
        lstat = Path.lstat
        def metadata(path):
            result = lstat(path)
            active = (path == self.node and self.active) or (path == self.zt_node and self.zt_active)
            if active and stat.S_ISREG(result.st_mode):
                values = list(result)
                values[0] = stat.S_IFSOCK | stat.S_IMODE(result.st_mode)
                values[4] = UID if path == self.node else self.admin.OWNER[0]
                return os.stat_result(values)
            return result
        self.enterContext(patch.object(Path, 'lstat', metadata))

    def systemctl(self, cmd, **kwargs):
        self.assertEqual(cmd[0], '/usr/bin/systemctl')
        args = tuple(cmd[1:])
        if args[0] == 'show':
            self.assertNotEqual(args[-1], ZT_TEMPLATE)
            self.shown.append(args[-1])
            unit = self.units / (ZT_TEMPLATE if args[-1] == PROBE else args[-1])
            loaded = unit.exists()
            drop = self.drop if unit.name == SOCKET and self.drop.exists() else ''
            running = {SOCKET: self.active, SERVICE: self.service_active,
                       ZT_SOCKET: self.zt_active, PROBE: False}[args[-1]]
            state = 'active' if running else 'inactive'
            data = (f'LoadState={"loaded" if loaded else "not-found"}\n'
                    f'FragmentPath={unit if loaded else ""}\nDropInPaths={drop}{self.extra_drop}\nActiveState={state}\n')
            return subprocess.CompletedProcess(cmd, 0 if loaded else 4, stdout=data)
        self.effects.append(args)
        if self.fail_command == args[0]:
            return subprocess.CompletedProcess(cmd, 1)
        if args == ('enable', '--now', SOCKET):
            self.link.parent.mkdir(exist_ok=True)
            if not self.link.is_symlink():
                self.link.symlink_to(self.units / SOCKET)
            self.active = True
            self.node.touch(mode=0o600)
            if (self.units / ZT_SOCKET).exists() and self.cli.is_file():
                self.zt_active = True
                self.zt_node.touch(mode=0o600)
        elif args in (('stop', SOCKET, SERVICE), STOP):
            if args == STOP:
                self.zt_active = False
                self.zt_node.unlink(missing_ok=True)
            self.active = False
            self.service_active = False
            self.node.unlink(missing_ok=True)
        else:
            self.assertEqual(args, ('daemon-reload',))
        return subprocess.CompletedProcess(cmd, 0)

    def apply(self, action='install', data=None):
        if data is None:
            data = PAYLOAD if action == 'install' else b''
        return self.admin.main(action, io.BytesIO(data))

    def seed_v1(self):
        deployment = self.admin.Deployment(str(UID))
        self.lib.mkdir(mode=0o755)
        self.drop.parent.mkdir(mode=0o755)
        self.link.parent.mkdir(exist_ok=True)
        self.link.symlink_to(self.units / SOCKET)
        self.node.touch(mode=0o600)
        self.active = True
        legacy = (b'old observer', b'old tunnels', b'old service', b'old socket', deployment.config)
        for path, data in zip((*deployment.paths[:4], self.drop), legacy, strict=True):
            path.write_bytes(data)
            path.chmod(0o644)
        marker = b'reactor-network-helper v1\n1234\n' + b''.join(
            sha256(data).hexdigest().encode() + b'\n' for data in legacy)
        deployment.marker.write_bytes(marker)
        deployment.marker.chmod(0o644)
        return deployment

    def test_owned_v1_upgrade_and_remove(self):
        for action in ('remove', 'install'):
            with self.subTest(action=action):
                deployment = self.seed_v1()
                self.assertTrue(deployment.managed())
                self.assertEqual(deployment.inspect(), deployment.snapshot()[:-1])
                self.effects.clear()
                self.shown.clear()
                self.apply(action)
                self.assertEqual(self.effects[0], ('stop', SOCKET, SERVICE))
                self.assertEqual(set(self.shown[:4]), {SOCKET, SERVICE, ZT_SOCKET, PROBE})
                if action == 'install':
                    self.assertTrue(self.zt_active)
                    self.assertEqual(b''.join(deployment.inspect()[:-1]), PAYLOAD)
                    self.apply('remove')
                self.assertFalse(self.lib.exists())
                self.assertFalse(self.link.is_symlink())
                self.assertFalse(deployment.pending.exists())

    def test_interrupted_v1_upgrade_is_recoverable_or_removable(self):
        for action in ('install', 'remove'):
            for target in (self.units / ZT_SOCKET, self.units / ZT_TEMPLATE, self.lib / '.marketplace-owner'):
                with self.subTest(action=action, target=target):
                    deployment = self.seed_v1()
                    self.interrupt('install', self.admin, '_publish', target)
                    self.assertTrue(deployment.managed())
                    self.apply(action)
                    self.assertFalse(deployment.pending.exists())
                    if action == 'install':
                        self.assertTrue(self.zt_active)
                        self.apply('remove')
                    self.assertFalse(self.lib.exists())

    def test_recover_v1_pending_install_and_removal(self):
        deployment = self.admin.Deployment(str(UID))
        header = b'reactor-network-helper v1\n1234\n'
        config = sha256(deployment.config).hexdigest().encode()
        target = (b'3e798b2587e8cba11964d9e60839b1c14a4848ee19044ef38aa3a9ca21b7381f',
                  b'4d4cef954303374b4d5e7ffefd580026f6541b3dbe2c5a65117c7fb658fbd4b1',
                  b'c1a6205b7b5a3ec2b9176630399cada810fe6aad91717de2fbb02ea1a2bacea8',
                  b'8e6b922e0be8c5f88732ccc918a2e116f8ac294d2889177fb5a8b3efa4f30e35', config)
        marker = header + b'\n'.join(target) + b'\n'
        hashes = (*target, sha256(marker).hexdigest().encode())
        empty = (b'-',) * len(hashes)
        for action, before, after in (('install', empty, hashes), ('remove', hashes, empty)):
            body = header + b'pending\n' + b'\n'.join((*before, *after)) + b'\n'
            deployment.pending.write_bytes(body + sha256(body).hexdigest().encode() + b'\n')
            deployment.pending.chmod(0o644)
            self.effects.clear()
            extra = self.units / ZT_TEMPLATE
            extra.touch()
            self.refused()
            extra.unlink()
            self.assertTrue(deployment.managed())
            self.apply(action)
            self.assertFalse(deployment.pending.exists())
            if action == 'install':
                self.assertTrue(self.zt_active)
                self.apply('remove')
            self.assertFalse(self.lib.exists())

    def test_v1_never_claims_foreign_files_or_nodes(self):
        deployment = self.seed_v1()
        for path in (self.units / ZT_SOCKET, self.units / ZT_TEMPLATE, self.zt_node):
            path.touch()
            self.refused()
            self.assertTrue(path.exists())
            path.unlink()
        for path in (*deployment.paths[:4], self.drop, deployment.marker):
            data = path.read_bytes()
            path.write_bytes(data + b'x')
            self.refused()
            path.write_bytes(data)
        self.assertTrue(self.active)
        self.assertTrue(self.link.is_symlink())

    def test_status_deployment_and_manager(self):
        self.apply()
        self.assertTrue(self.zt_active)
        self.assertEqual(set(self.shown), {SOCKET, SERVICE, ZT_SOCKET, PROBE})
        self.assertTrue((self.lib / '.marketplace-owner').read_bytes().startswith(
            b'reactor-network-helper v2\n1234\n'))
        self.apply('remove')
        self.assertEqual(self.effects, [('daemon-reload',), ('enable', '--now', SOCKET),
                                        STOP, ('daemon-reload',)])
        self.assertFalse(self.zt_node.exists())

    def test_deploy_exact_files(self):
        self.apply()
        for path in SOURCES:
            dest = (self.lib if path.startswith('src/') else self.units) / Path(path).name
            self.assertEqual(dest.read_bytes(), (REPO / path).read_bytes())
            self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o644)
        self.assertEqual(self.drop.read_text(), '[Socket]\nSocketUser=1234\n')
        self.assertEqual(stat.S_IMODE(self.drop.stat().st_mode), 0o644)
        for path in (self.lib, self.drop.parent):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o755)
        self.assertEqual(self.effects, [('daemon-reload',), ('enable', '--now', SOCKET)])
        self.assertTrue(self.link.is_symlink())

    def test_reinstall_quiesces_and_remove_is_scoped_and_idempotent(self):
        self.apply()
        alias = self.units / 'unrelated.socket'
        alias.symlink_to(self.units / SOCKET)
        self.effects.clear()
        self.apply()
        self.assertEqual(self.effects, [STOP, ('daemon-reload',),
                                        ('enable', '--now', SOCKET)])
        self.effects.clear()
        self.apply('remove')
        self.assertEqual(self.effects, [STOP, ('daemon-reload',)])
        self.assertTrue(alias.is_symlink())
        for path in (self.link, self.units / SOCKET, self.units / SERVICE, self.drop.parent, self.lib,
                     self.units / ZT_SOCKET, self.units / ZT_TEMPLATE, self.zt_node):
            self.assertFalse(os.path.lexists(path))
        self.effects.clear()
        self.apply('remove')
        self.assertFalse(self.effects)

    def test_refuses_legacy_before_creating_anything(self):
        for path in (self.units / SOCKET, self.units / SERVICE, self.node, self.lib, self.drop.parent,
                     self.units / ZT_SOCKET, self.units / ZT_TEMPLATE, self.zt_node):
            with self.subTest(path=path):
                path.touch()
                with self.assertRaises(SystemExit):
                    self.apply()
                self.assertFalse(self.effects)
                self.assertEqual(path.read_bytes(), b'')
                path.unlink()

    def test_sentinel_owns_uid_and_digests(self):
        self.apply()
        self.effects.clear()
        marker = self.lib / '.marketplace-owner'
        self.assertIn(b'1234', marker.read_bytes())
        self.assertEqual(stat.S_IMODE(marker.stat().st_mode), 0o644)
        for target in (self.lib / 'network_helper.py', self.lib / 'tunnels.py', self.units / SOCKET,
                       self.units / SERVICE, self.units / ZT_SOCKET, self.units / ZT_TEMPLATE, self.drop, marker):
            original = target.read_bytes()
            target.write_bytes(original + b'x')
            self.refused()
            self.assertEqual(target.read_bytes(), original + b'x')
            target.write_bytes(original)
        with patch.dict(os.environ, PKEXEC_UID='1235'):
            self.refused()

    def refused(self):
        for action in ('install', 'remove'):
            with self.subTest(action=action), self.assertRaises(SystemExit):
                self.apply(action)
        self.assertFalse(self.effects)

    def test_malformed_identity_or_input(self):
        for uid in ('', '0', '01', '65535', '３', '4294967295', '1\nSocketMode=0666'):
            with patch.dict(os.environ, PKEXEC_UID=uid), self.assertRaises(SystemExit):
                self.apply()
        with patch.object(os, 'geteuid', return_value=UID), self.assertRaises(SystemExit):
            self.apply()
        for data in (b'', PAYLOAD[:-1], PAYLOAD + b'!', PAYLOAD[::-1]):
            with self.assertRaises(SystemExit):
                self.apply(data=data)
        self.assertFalse(self.lib.exists())
        self.runner.assert_not_called()

    def test_unsafe_parents_links_and_overrides(self):
        self.apply()
        self.effects.clear()
        for parent in (self.units, self.units.parent, self.lib.parent, self.lib, self.drop.parent,
                       self.link.parent, self.node.parent):
            mode = parent.stat().st_mode
            parent.chmod(0o777)
            self.refused()
            parent.chmod(mode)
        for target in (self.units / SERVICE, self.link, self.drop, self.lib, self.lib.parent,
                       self.node, self.zt_node, self.units / ZT_SOCKET, self.units / ZT_TEMPLATE, self.drop.parent):
            other = target.with_name('renamed')
            target.rename(other)
            target.symlink_to(other)
            self.refused()
            target.unlink()
            other.rename(target)
        for path in (self.drop.parent / '99-extra.conf', self.units / (SERVICE + '.d'),
                     self.lib / 'foreign', self.units / 'reactor-.socket.d',
                     self.root / 'run/systemd/system' / SERVICE,
                     self.root / 'usr/lib/systemd/system' / (SOCKET + '.d')):
            path.parent.mkdir(exist_ok=True, parents=True)
            path.touch()
            self.refused()
            self.assertTrue(path.exists())
            path.unlink()
        link = self.root / 'extra'
        link.hardlink_to(self.units / SERVICE)
        self.refused()
        link.unlink()
        self.node.chmod(0o660)
        self.refused()

    def test_status_template_instance_and_dependency_overrides_refused(self):
        self.apply()
        self.effects.clear()
        for path in (self.units / PROBE, self.units / (ZT_TEMPLATE + '.d'),
                     self.units / 'reactor-zt-status@0-foo.service.d',
                     self.units / 'reactor-zt-status@1.service',
                     self.units / 'reactor-zt-.socket.d', self.units / 'reactor-zt-.service.d',
                     self.units / (ZT_SOCKET + '.d'), self.units / (ZT_SOCKET + '.requires'),
                     self.units / (ZT_TEMPLATE + '.wants'), self.link.parent / ZT_SOCKET,
                     self.root / 'run/systemd/system' / ZT_TEMPLATE,
                     self.root / 'usr/lib/systemd/system' / ZT_SOCKET):
            with self.subTest(path=path):
                path.parent.mkdir(exist_ok=True, parents=True)
                path.symlink_to(self.root / 'missing')
                self.refused()
                self.assertTrue(path.is_symlink())
                path.unlink()
        self.assertTrue(self.zt_active)

    def test_v1_refuses_cached_status_before_stop(self):
        self.seed_v1()
        for name in (ZT_SOCKET, PROBE):
            def cached(cmd, **kwargs):
                result = self.systemctl(cmd, **kwargs)
                if cmd[1] == 'show' and cmd[-1] == name:
                    unit = self.units / (ZT_TEMPLATE if name == PROBE else name)
                    result.stdout = (f'LoadState=loaded\nFragmentPath={unit}\n'
                                     'DropInPaths=\nActiveState=inactive\n')
                    result.returncode = 0
                return result
            self.runner.side_effect = cached
            self.refused()
        self.assertTrue(self.active)

    def test_status_manager_cannot_substitute_template_or_socket(self):
        self.apply()
        self.effects.clear()
        for name, old, new in ((PROBE, ZT_TEMPLATE, PROBE), (PROBE, 'inactive', 'active'),
                               (PROBE, 'DropInPaths=', 'DropInPaths=/foreign'),
                               (PROBE, 'DropInPaths=', 'DropInPaths=/foreign\nDropInPaths='),
                               (ZT_SOCKET, 'DropInPaths=', 'DropInPaths=/foreign'),
                               (ZT_SOCKET, ZT_SOCKET, 'other.socket')):
            def substitute(cmd, **kwargs):
                result = self.systemctl(cmd, **kwargs)
                if cmd[1] == 'show' and cmd[-1] == name:
                    result.stdout = result.stdout.replace(old, new)
                return result
            self.runner.side_effect = substitute
            self.refused()
        self.assertTrue(self.zt_active)

    def test_effective_override_stops_before_effects(self):
        self.apply()
        self.effects.clear()
        self.extra_drop = ' /foreign.conf'
        self.refused()

    def test_missing_zerotier_skips_status_only(self):
        self.cli.unlink()
        self.apply()
        self.assertTrue(self.active)
        self.assertFalse(self.zt_node.exists())
        self.assertTrue((self.units / ZT_SOCKET).is_file())
        self.assertTrue((self.units / ZT_TEMPLATE).is_file())
        self.assertEqual(self.effects, [('daemon-reload',), ('enable', '--now', SOCKET)])
        self.apply('remove')
        self.assertFalse(self.lib.exists())

    def test_failed_status_activation_rolls_back_even_after_successful_enable(self):
        def skip_status(cmd, **kwargs):
            result = self.systemctl(cmd, **kwargs)
            if cmd[1] == 'enable':
                self.zt_active = False
                self.zt_node.unlink()
            return result
        self.runner.side_effect = skip_status
        with self.assertRaises(SystemExit):
            self.apply()
        self.assertEqual(self.effects[-2:], [STOP, ('daemon-reload',)])
        self.assertFalse(self.active)
        self.assertFalse(self.link.is_symlink())
        self.runner.side_effect = self.systemctl
        self.apply()
        self.assertTrue(self.zt_active)

    def test_unstopped_status_blocks_removal(self):
        self.apply()
        def incomplete_stop(cmd, **kwargs):
            result = self.systemctl(cmd, **kwargs)
            if cmd[1] == 'stop':
                self.zt_active = True
                self.zt_node.touch(mode=0o600)
            return result
        self.runner.side_effect = incomplete_stop
        with self.assertRaises(SystemExit):
            self.apply('remove')
        self.assertTrue(self.link.is_symlink())
        self.assertTrue(self.zt_node.exists())
        self.assertEqual((self.units / ZT_TEMPLATE).read_bytes(), (REPO / SOURCES[5]).read_bytes())

    def test_retry_after_failed_enable_and_stop(self):
        self.fail_command = 'enable'
        with self.assertRaises(SystemExit):
            self.apply()
        self.fail_command = ''
        self.apply()
        self.fail_command = 'stop'
        with self.assertRaises(SystemExit):
            self.apply('remove')
        self.assertTrue(self.link.is_symlink())
        self.assertTrue(self.node.exists())
        self.fail_command = ''
        self.apply('remove')
        self.assertFalse(self.node.exists())

    def test_activation_errors_stop_owned_units_and_undo_only_wanted_link(self):
        alias = self.units / 'unrelated.socket'
        alias.symlink_to(self.units / SOCKET)
        for fault in ('mode', 'status-mode', 'status-drift', 'enable', 'show', 'foreign-link'):
            with self.subTest(fault=fault):
                stopped = []
                def fail_once(cmd, **kwargs):
                    result = self.systemctl(cmd, **kwargs)
                    if cmd[1] == 'enable':
                        self.service_active = True
                        if fault == 'mode':
                            self.node.chmod(0o666)
                        elif fault == 'status-mode':
                            self.zt_node.chmod(0o660)
                        elif fault == 'enable':
                            result.returncode = 1
                        elif fault == 'foreign-link':
                            self.link.unlink()
                            self.link.symlink_to(alias)
                    if cmd[1] == 'show' and self.effects:
                        if self.effects[-1][0] == 'enable' and fault == 'status-drift' and cmd[-1] == PROBE:
                            self.zt_node.chmod(0o666)
                        if self.effects[-1][0] == 'enable' and fault == 'show' and cmd[-1] == SERVICE:
                            result.returncode = 1
                            self.effects.append(('failed-readback',))
                        if STOP in self.effects and not self.active:
                            stopped.append(cmd[-1])
                    return result
                self.runner.side_effect = fail_once
                with self.assertRaises(SystemExit):
                    self.apply()
                self.assertFalse(self.active)
                self.assertFalse(self.service_active)
                self.assertFalse(self.zt_active)
                self.assertFalse(self.zt_node.exists())
                self.assertFalse(self.node.exists())
                self.assertEqual(set(stopped), {SOCKET, SERVICE, ZT_SOCKET, PROBE})
                self.assertTrue(alias.is_symlink())
                if fault == 'foreign-link':
                    self.assertEqual(self.link.readlink(), alias)
                    self.link.unlink()
                self.assertFalse(os.path.lexists(self.link))
                self.runner.side_effect = self.systemctl
                self.apply()
                self.apply('remove')
                self.effects.clear()

    def client(self):
        from ops import helper_setup
        self.enterContext(patch.object(os, 'getuid', return_value=UID))
        self.enterContext(patch.object(os, 'geteuid', return_value=UID))
        self.enterContext(patch.object(os, 'access', return_value=True))
        self.enterContext(patch('sys.stdout', new_callable=io.StringIO))
        return helper_setup

    def test_managed_no_elevation_or_profile_or_tools(self):
        setup = self.client()
        with patch.object(os, 'access', side_effect=AssertionError), patch.dict(os.environ, {}, clear=True):
            self.assertFalse(setup.managed(REPO))
            (self.units / SOCKET).write_bytes(b'foreign')
            self.assertFalse(setup.managed(REPO))
            self.lib.mkdir()
            (self.lib / '.marketplace-owner').write_bytes(b'foreign\n')
            self.assertFalse(setup.managed(REPO))
            self.lib.parent.rename(self.lib.parent.with_name('other'))
            self.assertFalse(setup.managed(REPO))
        self.runner.assert_not_called()

    def test_managed_requires_own_intact_installation(self):
        self.apply()
        setup = self.client()
        self.runner.reset_mock()
        with patch.object(os, 'access', side_effect=AssertionError):
            self.assertTrue(setup.managed(REPO))
            with patch.object(os, 'getuid', return_value=5678), patch.object(os, 'geteuid', return_value=5678):
                self.assertFalse(setup.managed(REPO))
            self.drop.write_bytes(b'foreign')
            with self.assertRaises(SystemExit):
                setup.managed(REPO)
        self.runner.assert_not_called()

    def test_managed_ignores_untrusted_paths_without_opening_them(self):
        setup = self.client()
        (self.units / SERVICE).touch(mode=0o600)
        self.lib.symlink_to(self.units)
        self.assertFalse(setup.managed(REPO))
        self.lib.unlink()
        self.lib.mkdir()
        marker = self.lib / '.marketplace-owner'
        marker.symlink_to(self.units / SERVICE)
        self.assertFalse(setup.managed(REPO))
        marker.unlink()
        marker.touch(mode=0o600)
        self.assertFalse(setup.managed(REPO))
        self.runner.assert_not_called()

    def test_managed_pending_requires_intact_public_receipt_and_files(self):
        self.interrupt('install', self.admin, '_publish', self.units / SOCKET)
        deployment = self.admin.Deployment(str(UID))
        pending = deployment.pending
        original = pending.read_bytes()
        self.assertLessEqual(len(original), 1024)
        self.assertFalse(pending.stat().st_mode & 0o022)
        files = tuple((REPO / p).read_bytes() for p in SOURCES) + (deployment.config,)
        wrong = (*files[:3], b'foreign', *files[4:])
        forged = deployment.journal((b'-',) * (len(files) + 1), deployment.hashes((*wrong, deployment.receipt(wrong))))
        for data in (original + b'x', original[:-4], original + b'x' * 1024, forged):
            pending.write_bytes(data)
            self.refused()
        pending.write_bytes(original)
        self.drop.write_bytes(deployment.config)  # correct bytes but impossible order
        self.refused()
        self.drop.unlink()
        self.extra_drop = ' /foreign.conf'
        self.refused()
        self.extra_drop = ''
        pending.chmod(0o666)
        self.refused()
        pending.chmod(0o644)
        other = pending.with_name('foreign')
        pending.rename(other)
        pending.symlink_to(other)
        self.refused()
        pending.unlink()
        other.rename(pending)
        setup = self.client()
        self.runner.reset_mock()
        with patch.object(os, 'access', side_effect=AssertionError):
            self.assertTrue(setup.managed(REPO))
            with patch.object(os, 'getuid', return_value=5678), patch.object(os, 'geteuid', return_value=5678):
                self.assertFalse(setup.managed(REPO))
            (self.units / SERVICE).write_bytes(b'changed')
            with self.assertRaises(SystemExit):
                setup.managed(REPO)
        self.runner.assert_not_called()

    def test_managed_after_last_marker_disappears(self):
        self.apply()
        self.interrupt('remove', Path, 'rmdir', self.lib)
        setup = self.client()
        self.runner.reset_mock()
        self.assertTrue(setup.managed(REPO))
        setup.check(REPO)
        self.runner.assert_not_called()

    def test_check_and_absent_remove_are_read_only(self):
        setup = self.client()
        self.assertIsNone(setup.check(REPO))
        self.assertIsNone(setup.remove(REPO))
        self.runner.assert_not_called()
        self.assertFalse(self.lib.exists())

    def test_one_dialog_no_retry(self):
        setup = self.client()
        for status in (126, 127, 1):
            self.runner.reset_mock()
            self.runner.side_effect = [subprocess.CompletedProcess([], n) for n in (0, status)]
            with self.assertRaises(SystemExit) as failed:
                setup.install(REPO)
            if status in (126, 127):
                self.assertIn(f'({status})', str(failed.exception))
            expect, elevate = self.runner.call_args_list
            cmd = elevate.args[0]
            self.assertEqual(cmd[:5], ['/usr/bin/pkexec', '--disable-internal-agent',
                                      '/usr/bin/python3', '-IBS', '-c'])
            self.assertEqual(len(cmd), 6)
            self.assertNotIn(str(REPO), cmd[-1])
            self.assertEqual(expect.args[0][:-1], ['/usr/bin/omarchy-shell', '-q',
                             'omarchy.polkit', 'expect', ' '.join(cmd[2:])])
            self.assertIn('ZeroTier', expect.args[0][-1])
            self.assertEqual(elevate.kwargs['input'], (REPO / 'ops/helper_admin.py').read_bytes() + PAYLOAD)
        self.runner.reset_mock()
        self.runner.side_effect = [subprocess.CompletedProcess([], 1)]
        with self.assertRaises(SystemExit):
            setup.install(REPO)
        self.runner.assert_called_once()

    def test_pin_and_source_substitution_before_prompt(self):
        setup = self.client()
        repo = self.root / 'checkout'
        sources = ('ops/helper_admin.py', *SOURCES)
        for path in sources:
            (repo / path).parent.mkdir(exist_ok=True, parents=True)
            (repo / path).write_bytes((REPO / path).read_bytes())
        setup.check(repo)
        for path in sources:
            original = (repo / path).read_bytes()
            (repo / path).write_bytes(original[:-1] + b'x')
            with self.assertRaises(SystemExit):
                setup.install(repo)
            (repo / path).unlink()
            (repo / path).symlink_to(REPO / path)
            with self.assertRaises(SystemExit):
                setup.check(repo)
            (repo / path).unlink()
            (repo / path).write_bytes(original)
        self.runner.assert_not_called()

    def test_exact_bootstrap_roundtrip_and_stdin_tampering(self):
        import sys
        from types import SimpleNamespace
        setup = self.client()
        scripts = []
        def polkit(cmd, **opts):
            if cmd[0] == '/usr/bin/systemctl':
                return self.systemctl(cmd, **opts)
            if cmd[0] == '/usr/bin/pkexec':
                source = (REPO / 'ops/helper_admin.py').read_bytes()
                def load(code):
                    self.assertEqual(code, source)
                    exec(code, scope)
                    scope.update(ROOT=self.root, OWNER=self.admin.OWNER)
                scope = {'exec': load}
                data = opts['input']
                scripts.append(cmd[-1])
                for bad in (data[:1], b'!' + data[1:], data + b'!', data[:-1] + b'!'):
                    with patch.object(sys, 'stdin', SimpleNamespace(buffer=io.BytesIO(bad))), \
                            patch.object(os, 'geteuid', return_value=0), self.assertRaises(SystemExit):
                        exec(cmd[-1], scope)
                with patch.object(sys, 'stdin', SimpleNamespace(buffer=io.BytesIO(data))), \
                        patch.object(os, 'geteuid', return_value=0):
                    exec(cmd[-1], scope)
            else:
                self.assertEqual(cmd[0], '/usr/bin/omarchy-shell')
            return subprocess.CompletedProcess(cmd, 0)
        self.runner.side_effect = polkit
        setup.install(REPO)
        self.assertTrue(self.link.is_symlink())
        setup.remove(REPO)
        self.assertFalse(self.lib.exists())
        self.assertEqual(len(set(scripts)), 2)

    def test_removal_reload_failure_leaves_retryable_ownership(self):
        self.apply()
        self.fail_command = 'daemon-reload'
        with self.assertRaises(SystemExit):
            self.apply('remove')
        self.assertFalse(self.link.is_symlink())
        self.effects.clear()
        with patch.dict(os.environ, PKEXEC_UID='5678'), self.assertRaises(SystemExit):
            self.apply('remove')
        self.fail_command = ''
        self.apply('remove')
        self.assertEqual(self.effects, [('daemon-reload',)])
        self.assertFalse(self.lib.exists())

    def interrupt(self, action, obj, name, target):
        original = getattr(obj, name)
        failed = False
        def once(path, *args, **kwargs):
            nonlocal failed
            if path == target and not failed:
                failed = True
                raise OSError('injected')
            return original(path, *args, **kwargs)
        with patch.object(obj, name, once), self.assertRaisesRegex(OSError, 'injected'):
            self.apply(action)
        self.assertTrue(failed)
        self.assertFalse(self.active)
        self.assertFalse(os.path.lexists(self.link))
        self.effects.clear()
        with patch.dict(os.environ, PKEXEC_UID='5678'):
            self.refused()

    def test_retry_partial_install_and_remove_at_each_file(self):
        deployment = self.admin.Deployment(str(UID))
        for path in (*deployment.paths, deployment.marker):
            with self.subTest(path=path):
                self.interrupt('install', self.admin, '_publish', path)
                self.apply()
                self.assertTrue(self.active)
                self.interrupt('remove', Path, 'unlink', path)
                self.apply('remove')
                self.assertFalse(self.lib.exists())
                self.assertFalse(self.drop.parent.exists())

    def kill_at_publication(self, target, after):
        # Kill the writer at the syscall boundary, without running any finally blocks.
        def boundary(operation):
            def publish(src, dst, *args, **kwargs):
                if dst == target and not after:
                    os.kill(os.getpid(), signal.SIGKILL)
                result = operation(src, dst, *args, **kwargs)
                if dst == target and after:
                    os.kill(os.getpid(), signal.SIGKILL)
                return result
            return publish
        pid = os.fork()
        if not pid:
            try:
                with patch.object(os, 'link', boundary(os.link)), patch.object(Path, 'replace', boundary(Path.replace)):
                    self.apply()
            finally:
                os._exit(1)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), -signal.SIGKILL)
        self.active = self.node.exists()  # The child may have stopped the fake sockets.
        self.zt_active = self.zt_node.exists()

    def test_sigkill_first_publication_and_retry(self):
        deployment = self.admin.Deployment(str(UID))
        for target in (deployment.pending, deployment.paths[0], self.drop):
            for after in (False, True):
                with self.subTest(target=target, after=after):
                    self.kill_at_publication(target, after)
                    self.assertEqual(target.exists(), after)
                    if after:
                        self.assertEqual(target.stat().st_nlink, 1)
                    expected = None if target == deployment.pending and not after else ()
                    self.assertEqual(deployment.inspect(), expected)
                    self.apply()
                    self.assertTrue(self.active)
                    self.apply('remove')

    def test_sigkill_upgrade_and_retry(self):
        deployment = self.admin.Deployment(str(UID))
        module = deployment.paths[0]
        for after in (False, True):
            with self.subTest(after=after):
                self.apply()
                module.write_bytes(b'previous')
                deployment.marker.write_bytes(deployment.receipt(deployment.snapshot()[:-1]))
                self.kill_at_publication(module, after)
                self.assertEqual(self.admin._read(module), (REPO / SOURCES[0]).read_bytes() if after else b'previous')
                self.assertEqual(deployment.inspect(), ())
                self.apply()
                self.assertEqual(self.admin._read(module), (REPO / SOURCES[0]).read_bytes())
                self.apply('remove')

    def test_pending_and_partial_files_refuse_extra_links_and_foreign_temps(self):
        deployment = self.admin.Deployment(str(UID))
        self.interrupt('install', self.admin, '_publish', deployment.marker)
        extra = self.root / 'extra'
        for target in (deployment.pending, deployment.paths[0], self.drop):
            extra.hardlink_to(target)
            self.refused()
            self.assertTrue(extra.samefile(target))
            extra.unlink()
        for directory in (self.lib, self.drop.parent):
            foreign = directory / ('.reactor-' + 'a' * 24)
            foreign.write_bytes(b'foreign')
            self.refused()
            self.assertEqual(foreign.read_bytes(), b'foreign')
            foreign.unlink()
        self.apply()

    def test_publish_refuses_collision_and_changed_preimage(self):
        self.lib.mkdir()
        target = self.lib / 'network_helper.py'
        target.write_bytes(b'foreign')
        target.chmod(0o644)
        with self.assertRaises(FileExistsError):
            self.admin._publish(target, b'new')
        with self.assertRaises(SystemExit):
            self.admin._publish(target, b'new', b'old')
        self.assertEqual(target.read_bytes(), b'foreign')
        collision = self.lib.parent / ('.reactor-' + 'ab' * 12)
        collision.write_bytes(b'unrelated')
        with patch.object(os, 'urandom', return_value=b'\xab' * 12), self.assertRaises(FileExistsError):
            self.admin._publish(target, b'new', b'foreign')
        self.assertEqual(collision.read_bytes(), b'unrelated')
        other = self.root / 'other'
        other.hardlink_to(target)
        for data in (b'new', b'foreign'):
            with self.assertRaises(SystemExit):
                self.admin._publish(target, data, b'foreign')
        self.assertTrue(other.samefile(target))
        other.unlink()
        target.rename(other)
        target.symlink_to(other)
        with self.assertRaises(FileExistsError):
            self.admin._publish(target, b'new')
        with self.assertRaises(SystemExit):
            self.admin._publish(target, b'new', b'foreign')
        self.assertEqual(target.readlink(), other)
        self.assertEqual(other.read_bytes(), b'foreign')
        target.unlink()
        self.lib.chmod(0o777)
        with self.assertRaises(SystemExit):
            self.admin._publish(target, b'new')
        self.assertFalse(target.exists())

    def test_retry_after_last_marker_and_reverse_interrupted_operations(self):
        self.apply()
        self.interrupt('remove', Path, 'rmdir', self.lib)
        self.assertFalse(list(self.lib.iterdir()))
        self.apply('remove')
        self.interrupt('install', self.admin, '_publish', self.units / SOCKET)
        self.apply('remove')
        self.assertFalse(self.lib.exists())
        self.apply()
        self.interrupt('remove', Path, 'rmdir', self.drop.parent)
        self.apply()
        self.assertTrue(self.active)

    def test_retry_mixed_release_rejects_substitution(self):
        previous = (b'old helper', b'old tunnels')
        a, b, *rest = self.admin.PINS
        old = tuple((pin[0], len(data), sha256(data).hexdigest())
                    for pin, data in zip((a, b), previous))
        with patch.object(self.admin, 'PINS', (*old, *rest)):
            self.apply(data=b''.join(previous) + PAYLOAD[a[1] + b[1]:])
        self.interrupt('install', self.admin, '_publish', self.lib / 'tunnels.py')
        self.assertEqual((self.lib / 'network_helper.py').read_bytes(), (REPO / SOURCES[0]).read_bytes())
        self.assertEqual((self.lib / 'tunnels.py').read_bytes(), previous[1])
        for path in (self.lib / 'network_helper.py', self.lib / 'tunnels.py', self.lib / '.marketplace-owner'):
            original = path.read_bytes()
            path.write_bytes(b'foreign')
            self.refused()
            self.assertEqual(path.read_bytes(), b'foreign')
            path.write_bytes(original)
            path.chmod(0o664)
            self.refused()
            path.chmod(0o644)
        self.apply()
        self.assertEqual((self.lib / 'tunnels.py').read_bytes(), (REPO / SOURCES[1]).read_bytes())

    def test_pending_digest_does_not_override_foreign_marker_owner(self):
        self.apply()
        deployment = self.admin.Deployment(str(UID))
        self.interrupt('remove', Path, 'unlink', deployment.marker)
        foreign = self.admin.Deployment('5678').receipt(())
        deployment.marker.write_bytes(foreign)
        before = deployment.hashes(deployment.snapshot())
        deployment.pending.write_bytes(deployment.journal(before, (b'-',) * len(before)))
        self.refused()
        self.assertEqual(deployment.marker.read_bytes(), foreign)

    def test_retry_with_stale_manager_after_reload_error(self):
        cached = {}
        def stale(cmd, **kwargs):
            if cmd[1] == 'show' and cmd[-1] in cached:
                return cached[cmd[-1]]
            if cmd[1] == 'daemon-reload' and not self.fail_command:
                cached.clear()
            return self.systemctl(cmd, **kwargs)
        self.runner.side_effect = stale
        for action in ('install', 'remove'):
            self.fail_command = 'daemon-reload'
            with self.assertRaises(SystemExit):
                self.apply(action)
            self.fail_command = ''
            for name in (SERVICE, SOCKET, ZT_SOCKET, PROBE):
                fragment = ZT_TEMPLATE if name == PROBE else name
                unit = self.units / fragment if action == 'remove' else ''
                drop = self.drop if unit and name == SOCKET else ''
                data = (f'LoadState={"loaded" if unit else "not-found"}\n'
                        f'FragmentPath={unit}\nDropInPaths={drop}\nActiveState=inactive\n')
                cached[name] = subprocess.CompletedProcess([], 0 if unit else 4, stdout=data)
            self.apply(action)
            self.assertEqual(self.active, action == 'install')

    def test_declines_foreign_metadata_before_stopping(self):
        self.apply()
        self.effects.clear()
        original = Path.lstat
        for target in (self.lib / '.marketplace-owner', self.lib / 'network_helper.py', self.drop,
                       self.link, self.units, self.node, self.zt_node, self.units / ZT_SOCKET, self.units / ZT_TEMPLATE):
            def other(path):
                info = original(path)
                if path != target:
                    return info
                values = list(info)
                values[4] = 65432
                return os.stat_result(values)
            with patch.object(Path, 'lstat', other):
                self.refused()

    def test_upgrade_checks_previous_receipt_and_stops_old_code(self):
        path = self.lib / 'network_helper.py'
        previous = b'# previous release\n'
        first, *rest = self.admin.PINS
        old = (first[0], len(previous), sha256(previous).hexdigest())
        with patch.object(self.admin, 'PINS', (old, *rest)):
            self.apply(data=previous + PAYLOAD[first[1]:])
        self.assertEqual(path.read_bytes(), previous)
        self.effects.clear()
        self.apply()
        self.assertEqual(self.effects[0], STOP)
        self.assertEqual(path.read_bytes(), (REPO / SOURCES[0]).read_bytes())
        self.apply('remove')

    def test_preexisting_activation_dependencies(self):
        for name in (SERVICE + '.requires', SOCKET + '.wants'):
            directory = self.units / name
            directory.mkdir()
            with self.assertRaises(SystemExit):
                self.apply()
            self.assertFalse(self.effects)
            directory.rmdir()

    def test_failed_socket_can_be_retried_by_owner(self):
        self.apply()
        self.active = False
        self.node.unlink()
        def failure(cmd, **kwargs):
            result = self.systemctl(cmd, **kwargs)
            if cmd[1] == 'show' and cmd[-1] == SOCKET and self.effects[-1][0] == 'enable' and not self.active:
                result.stdout = result.stdout.replace('ActiveState=inactive', 'ActiveState=failed')
            return result
        self.runner.side_effect = failure
        self.apply()
        self.assertTrue(self.active)

    def test_maintains_scope_if_shared_parent_missing(self):
        self.lib.parent.rmdir()
        with self.assertRaises(SystemExit):
            self.apply()
        self.assertFalse(self.effects)
        self.assertFalse(self.lib.parent.exists())

    def test_refuses_substitution_during_stop(self):
        self.apply()
        def replace(cmd, **kwargs):
            result = self.systemctl(cmd, **kwargs)
            if cmd[1] == 'stop':
                self.drop.write_bytes(b'foreign')
            return result
        self.runner.side_effect = replace
        with self.assertRaises(SystemExit):
            self.apply('remove')
        self.assertEqual(self.drop.read_bytes(), b'foreign')
        self.assertTrue(self.link.is_symlink())

    def test_parent_writable_before_prompt_is_rejected(self):
        setup = self.client()
        self.units.chmod(0o777)
        for action in (setup.install, setup.check, setup.remove):
            with self.assertRaises(SystemExit):
                action(REPO)
        self.runner.assert_not_called()
