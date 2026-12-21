import contextlib
import fcntl
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
from unittest import TestCase, mock

from ops import agents_panel, marketplace
from reactor import hardware, native, routing


def loaded_service(unit):
    return dict(Id=marketplace.UNIT, LoadState='loaded', FragmentPath=str(unit),
                DropInPaths='', NeedDaemonReload='no', ActiveState='active')


def desktop_service(cmd, loaded):
    if cmd[:3] == ('systemctl', '--user', 'show'):
        text = ''.join(f'{k}={v}\n' for k, v in loaded.items())
        return subprocess.CompletedProcess(cmd, 0, text)
    if cmd[:3] in (('systemctl', '--user', 'stop'), ('systemctl', '--user', 'disable')):
        loaded['ActiveState'] = 'inactive'
    elif cmd[:3] == ('systemctl', '--user', 'restart'):
        loaded['ActiveState'] = 'active'
    return subprocess.CompletedProcess(cmd, 0)


class InstallTests(TestCase):
    def test_access_flags_are_exact_exclusive_and_never_for_remove(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(marketplace, 'HOME', home))
        accepted = (['--local'], ['--network'], ['--native'], ['--server', 's'], ['--swap', 'w'])
        refused = (['--local', '--network'], ['--net'], ['--loc'], ['--nat'])
        with mock.patch.object(marketplace, 'preflight', side_effect=SystemExit('preflight')), \
             mock.patch.object(marketplace.os, 'umask'), contextlib.redirect_stderr(io.StringIO()):
            for action in ('check', 'install', 'remove'):
                for flags in accepted + refused:
                    with self.subTest(action=action, flags=flags):
                        argv = ['setup', action, *flags]
                        with mock.patch.object(marketplace.sys, 'argv', argv), self.assertRaises(SystemExit) as error:
                            marketplace.main()
                        valid = action != 'remove' and flags in accepted
                        self.assertEqual(error.exception.code, 'preflight' if valid else 2)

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
            self.enterContext(mock.patch.object(marketplace.helper_setup, 'managed', return_value=False))
            self.enterContext(mock.patch.object(marketplace.shutil,'which',return_value='/usr/bin/true'))
            self.enterContext(mock.patch.object(marketplace.os,'umask'))
            self.enterContext(mock.patch.dict(marketplace.os.environ, XDG_DATA_HOME=str(data)))
            run=self.enterContext(mock.patch.object(marketplace.subprocess,'run'))
            loaded = loaded_service(unit)
            def desktop(cmd, **kwargs):
                if cmd == [cli, 'status']:
                    return subprocess.CompletedProcess(cmd, 0, b'{"accessProfile":"local"}')
                return desktop_service(cmd, loaded)
            run.side_effect = desktop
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


class AccessTests(TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.data = home/'data'
        self.private = self.data/'private'
        self.marker = self.private/'access-profile'
        self.grant = self.private/'network.json'
        self.cli = home/'.local/bin/reactorctl'
        self.unit = home/'.config/systemd/user'/marketplace.UNIT
        self.repo = home/'checkout'
        (self.repo/'ops').mkdir(parents=True)
        (self.repo/'ops'/marketplace.UNIT).write_text(marketplace.unit_text())
        self.enterContext(mock.patch.multiple(marketplace, HOME=home, CHECKOUT=self.repo, REPO=self.repo,
                                              DATA=self.data, CLI=self.cli, SERVICE=self.unit))
        self.enterContext(mock.patch.dict(marketplace.os.environ, HOME=str(home), XDG_DATA_HOME=str(self.data)))
        self.which = self.enterContext(mock.patch.object(marketplace.shutil, 'which', return_value='/usr/bin/true'))
        self.enterContext(mock.patch.object(marketplace.os, 'umask'))
        self.enterContext(mock.patch.object(marketplace.time, 'sleep'))
        self.enterContext(mock.patch.object(agents_panel, 'CLONE', home/'clone'))
        self.ensure = self.enterContext(mock.patch.object(agents_panel, 'ensure_agents'))
        self.helper = self.enterContext(mock.patch.object(marketplace, 'helper_setup', autospec=True))
        self.helper.managed.return_value = False
        self.desktop_run = self.enterContext(mock.patch.object(subprocess, 'run', side_effect=self.desktop))
        self.output = self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.status = b'{"accessProfile":"local"}'
        self.info = b'{"helper":"ready"}'
        self.loaded = loaded_service(self.unit)

    def desktop(self, cmd, **kwargs):
        if cmd[:3] == ('systemctl', '--user', 'show'):
            self.assertEqual(cmd[-1], marketplace.UNIT)
            self.assertIn('--all', cmd)
            self.assertIn('--property=' + ','.join(self.loaded), cmd)
        if cmd[0] == self.cli:
            self.assertEqual(kwargs['stdout'], subprocess.PIPE)
            self.assertEqual(kwargs['stderr'], subprocess.DEVNULL)
            self.assertGreater(kwargs['timeout'], 0)
            return subprocess.CompletedProcess(cmd, 0, {'status': self.status, 'network-info': self.info}[cmd[1]])
        return desktop_service(cmd, self.loaded)

    def setup_command(self, *argv):
        with mock.patch.object(marketplace.sys, 'argv', ['setup', *argv]):
            marketplace.main()

    def test_busy_setup_refuses_both_writers_before_read_but_check_is_read_only(self):
        self.existing_network()
        fd = os.open(marketplace.HOME, os.O_DIRECTORY)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        before = set(marketplace.HOME.rglob('*'))
        with mock.patch.object(marketplace, 'current_profile', wraps=marketplace.current_profile) as read:
            for action in ('install', 'remove'):
                with self.subTest(action=action), self.assertRaisesRegex(SystemExit, 'already running'):
                    self.setup_command(action)
            read.assert_not_called()
        self.desktop_run.assert_not_called()
        self.assertEqual(self.helper.mock_calls, [])
        self.setup_command('check')
        self.assertEqual(set(marketplace.HOME.rglob('*')), before)

    def test_lock_covers_readiness_panel_and_removal_then_releases(self):
        fd = os.open(marketplace.HOME, os.O_DIRECTORY)
        self.addCleanup(os.close, fd)
        def locked(cmd, **kwargs):
            with self.assertRaises(BlockingIOError):
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return self.desktop(cmd, **kwargs)
        self.desktop_run.side_effect = locked
        self.setup_command('install')
        self.setup_command('remove')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_untrusted_lock_directory_refused_before_effects(self):
        marketplace.HOME.chmod(0o777)
        with self.assertRaises(SystemExit):
            self.setup_command('install')
        self.desktop_run.assert_not_called()

    def test_last_moment_profile_change_is_not_overwritten(self):
        self.existing_network()
        original = marketplace.write_profile
        def changed(*args, **kwargs):
            self.marker.unlink()
            original(*args, **kwargs)
        with mock.patch.object(marketplace, 'write_profile', side_effect=changed), self.assertRaises(SystemExit):
            self.setup_command('install', '--local')
        self.assertFalse(self.marker.exists())
        self.assertFalse(any('restart' in c.args[0] for c in self.desktop_run.call_args_list))

    def test_check_network_is_read_only_and_uses_saved_selection(self):
        self.setup_command('check', '--network', '--native', '--server', 'llama', '--swap', 'swap')
        self.assertEqual(self.helper.mock_calls, [mock.call.check(self.repo)])
        self.assertFalse(self.data.exists())
        self.assertFalse(self.cli.is_symlink())
        self.assertFalse(self.unit.exists())
        marketplace.prepare(self.data, {'loader': 'native'})
        self.marker.write_bytes(b'network\n')
        self.marker.chmod(0o600)
        self.grant.write_text('preserve')
        before = {p: p.read_bytes() for p in self.private.iterdir()}
        self.setup_command('check')
        self.setup_command('check', '--local')
        self.assertEqual(self.helper.mock_calls, [mock.call.check(self.repo)] * 2)
        self.ensure.assert_not_called()
        self.assertTrue(all(c.args[0][-1] == 'check' for c in self.desktop_run.call_args_list))
        self.assertEqual(before, {p: p.read_bytes() for p in self.private.iterdir()})

    def test_unsafe_paths_and_invalid_profile_fail_before_effects(self):
        marketplace.prepare(self.data, {})
        outside = self.repo/'outside'
        outside.write_bytes(b'network\n')
        outside.chmod(0o600)
        for path in (self.marker, self.grant, self.private/'config.json', self.private/'api.key',
                     self.data/'.venv', self.private, self.data):
            with self.subTest(path=path):
                backup = path.with_suffix('.saved')
                if path.exists():
                    path.rename(backup)
                path.symlink_to(outside)
                try:
                    for action in ('check', 'install'):
                        with self.assertRaises(SystemExit):
                            self.setup_command(action, '--network')
                finally:
                    path.unlink()
                    if backup.exists():
                        backup.rename(path)
        self.marker.write_bytes(b'network')
        self.marker.chmod(0o600)
        with self.assertRaises(SystemExit):
            self.setup_command('install', '--local')
        self.assertEqual(outside.read_bytes(), b'network\n')
        self.desktop_run.assert_not_called()
        self.ensure.assert_not_called()
        self.assertEqual(self.helper.mock_calls, [])

    def test_new_and_legacy_local_revoke_after_stop_without_privileges(self):
        self.private.mkdir(parents=True, mode=0o700)
        self.data.chmod(0o700)
        self.grant.write_text('stale')
        self.setup_command('install')
        self.assertFalse(self.grant.exists())
        self.assertEqual(self.marker.read_bytes(), b'local\n')
        self.assertEqual(self.marker.stat().st_mode & 0o7777, 0o600)
        self.assertEqual(self.marker.stat().st_nlink, 1)
        self.assertEqual(self.marker.stat().st_uid, marketplace.os.getuid())
        self.marker.unlink()  # Existing service and config, before profiles were introduced.
        (self.private/'history.db').write_bytes(b'history')
        (self.private/'models.json').write_bytes(b'models')
        saved = {p: p.read_bytes() for p in self.private.iterdir()}
        stop = ('systemctl', '--user', 'stop', marketplace.UNIT)

        def stopping(cmd, **kwargs):
            if cmd == stop:
                self.grant.write_text('issued during shutdown')
            if 'restart' in cmd:
                self.assertFalse(self.grant.exists())
            return self.desktop(cmd, **kwargs)

        self.desktop_run.side_effect = stopping
        for opts in ([], ['--local', '--native']):
            self.desktop_run.reset_mock()
            self.setup_command('install', *opts)
            self.desktop_run.assert_any_call(stop, check=True)
            self.assertFalse(self.grant.exists())
            self.assertEqual(self.marker.read_bytes(), b'local\n')
            self.assertEqual(saved, {p: p.read_bytes() for p in saved})
        self.assertEqual(self.helper.mock_calls, [mock.call.managed(self.repo)] * 3)
        self.ensure.assert_not_called()

    def test_missing_config_revokes_before_prepare_even_if_environment_fails(self):
        self.existing_network()
        config = self.private/'config.json'
        for stage in ('venv', 'pip'):
            with self.subTest(stage=stage):
                config.unlink()
                self.grant.write_text('stale')
                self.desktop_run.reset_mock()
                def fail(cmd, **kwargs):
                    if 'stop' in cmd:
                        self.assertFalse(config.exists())
                    if stage in cmd:
                        raise subprocess.CalledProcessError(1, cmd)
                    return self.issue_on_stop(cmd, **kwargs)
                self.desktop_run.side_effect = fail
                with self.assertRaises(subprocess.CalledProcessError):
                    self.setup_command('install')
                self.assertTrue(config.exists())
                self.assertFalse(self.grant.exists())
                self.desktop_run.assert_any_call(('systemctl', '--user', 'stop', marketplace.UNIT), check=True)
                self.helper.install.assert_not_called()
        self.desktop_run.side_effect = self.desktop
        self.status = b'{"accessProfile":"network"}'
        self.setup_command('install')
        self.assertFalse(self.grant.exists())

    def test_local_removal_refuses_reissued_grant_before_unlinking_service(self):
        self.setup_command('install')
        self.desktop_run.side_effect = self.issue_on_stop
        unlink = Path.unlink
        def reissue(path, *args, **kwargs):
            unlink(path, *args, **kwargs)
            if path == self.grant:
                self.grant.write_text('reissued')
        with mock.patch.object(Path, 'unlink', reissue), self.assertRaisesRegex(SystemExit, 'reappeared'):
            self.setup_command('remove')
        self.assertTrue(self.unit.exists())
        self.assertTrue(self.cli.is_symlink())
        self.assertNotIn('Service removed', self.output.getvalue())

    def test_network_first_install_and_update_keep_loader_and_only_current_grant(self):
        self.status = b'{"accessProfile":"network"}'
        self.private.mkdir(parents=True, mode=0o700)
        self.data.chmod(0o700)
        self.grant.write_text('legacy')
        self.setup_command('install', '--network', '--native', '--server', 'llama', '--swap', 'swap')
        self.assertFalse(self.grant.exists())
        self.assertEqual(self.marker.read_bytes(), b'network\n')
        config = (self.private/'config.json').read_bytes()
        self.assertEqual(json.loads(config)['loader'], 'native')
        self.grant.write_text('current')
        self.setup_command('install')
        self.assertEqual(self.marker.read_bytes(), b'network\n')
        self.assertEqual((self.private/'config.json').read_bytes(), config)
        self.assertEqual(self.grant.read_text(), 'current')
        self.assertEqual(self.helper.mock_calls, [mock.call.check(self.repo), mock.call.install(self.repo)] * 2)
        commands = [c.args[0] for c in self.desktop_run.call_args_list]
        self.assertEqual(commands.count([self.cli, 'network-info']), 2)

    def test_network_local_network_preserves_all_private_data_except_access(self):
        self.existing_network()
        for name, data in {
            'config.json': b'{ "loader":"native", "models":[{"id":"tiny"}] }\n',
            'library.json': b'[{"id":"tiny"}]\n', 'selection': b'tiny\n',
            'sources.json': b'{"providers":["synthetic"]}\n',
            'cloud-models.json': b'[{"id":"cloud","enabled":false}]\n',
            'auto.json': b'{"tiny":true}\n', 'jev-enabled': b'on\n', 'jev.key': b'j' * 40,
            'tokens.json': b'[]\n', 'history.db': b'\x00history\xff',
        }.items():
            (self.private/name).write_bytes(data)
        def saved():
            return {p.name: p.read_bytes() for p in self.private.iterdir() if p not in (self.marker, self.grant)}
        before = saved()  # Includes both keys generated by prepare().
        self.grant.write_text('old route')
        self.desktop_run.side_effect = self.issue_on_stop
        for profile in ('local', 'network'):
            self.status = json.dumps({'accessProfile': profile}).encode()
            self.setup_command('install', '--' + profile)
            self.assertEqual(self.marker.read_bytes(), (profile+'\n').encode())
            self.assertFalse(self.grant.exists())
            self.assertEqual(saved(), before)
        self.helper.remove.assert_called_once_with(self.repo)
        self.helper.install.assert_called_once_with(self.repo)
        self.ensure.assert_not_called()

    def test_reissued_grant_after_publication_cannot_start_new_network_service(self):
        self.status = b'{"accessProfile":"network"}'
        def reissue(cmd, **kwargs):
            if 'enable' in cmd:
                self.grant.write_text('late permission')
            return self.desktop(cmd, **kwargs)
        self.desktop_run.side_effect = reissue
        with self.assertRaisesRegex(SystemExit, 'reappeared'):
            self.setup_command('install', '--network')
        self.assertFalse(any('restart' in c.args[0] for c in self.desktop_run.call_args_list))
        self.assertFalse(self.grant.exists())
        self.assertEqual(self.marker.read_bytes(), b'local\n')
        self.helper.remove.assert_not_called()

    def test_network_refuses_unready_helper_without_reinstall_or_status_dump(self):
        self.status = b'{"accessProfile":"network"}'
        self.info = b'{"helper":"unavailable","detail":"sensitive"}'
        self.desktop_run.side_effect = self.issue_on_stop
        with self.assertRaises(SystemExit) as error:
            self.setup_command('install', '--network')
        self.assertNotIn('sensitive', self.output.getvalue()+str(error.exception))
        commands = [c.args[0] for c in self.desktop_run.call_args_list]
        self.assertGreater(commands.count([self.cli, 'network-info']), 1)
        self.assertLessEqual(commands.count([self.cli, 'network-info']), 60)
        self.assertFalse(any(c[-1] == 'install' for c in commands))
        self.helper.install.assert_called_once_with(self.repo)
        self.helper.remove.assert_not_called()
        self.assertEqual(commands[-1], ('systemctl', '--user', 'stop', marketplace.UNIT))
        self.assertFalse(self.grant.exists())
        self.assertEqual(self.marker.read_bytes(), b'local\n')
        self.assertIn('install --local', str(error.exception))
        self.assertIn('install --network', str(error.exception))

    def test_failed_promotion_timeout_stops_again_and_clears_shutdown_grant(self):
        self.setup_command('install')
        self.desktop_run.reset_mock()
        self.desktop_run.side_effect = self.issue_on_stop
        with mock.patch.object(marketplace.time, 'monotonic', side_effect=[0, 31]), \
                self.assertRaisesRegex(SystemExit, 'timed out'):
            self.setup_command('install', '--network')
        commands = [c.args[0] for c in self.desktop_run.call_args_list]
        self.assertEqual([cmd[2] for cmd in commands if cmd[0] == 'systemctl' and cmd[-1] == marketplace.UNIT
                          and cmd[2] != 'show'],
                         ['stop', 'enable', 'restart', 'stop'])
        self.assertEqual(self.marker.read_bytes(), b'local\n')
        self.assertFalse(self.grant.exists())
        self.helper.remove.assert_not_called()

    def test_failed_restart_and_failed_stop_report_uncertainty_without_escalation(self):
        def failed(cmd, **kwargs):
            if 'restart' in cmd or 'stop' in cmd:
                self.grant.write_text('unsafe')
                raise subprocess.CalledProcessError(1, cmd)
            return self.desktop(cmd, **kwargs)
        self.desktop_run.side_effect = failed
        with self.assertRaisesRegex(SystemExit, 'stop'):
            self.setup_command('install', '--network')
        self.assertEqual(self.marker.read_bytes(), b'local\n')
        self.assertFalse(self.grant.exists())
        self.helper.install.assert_called_once_with(self.repo)
        self.helper.remove.assert_not_called()

    def test_first_install_rejects_unit_created_during_authorization_before_reload(self):
        def replace(repo):
            self.unit.parent.mkdir(parents=True)
            self.unit.write_text('other unit')

        self.helper.install.side_effect = replace
        with self.assertRaisesRegex(SystemExit, 'verify remote access manually'):
            self.setup_command('install', '--network')
        self.assertEqual(self.service_changes(), [])
        self.assertEqual(self.unit.read_text(), 'other unit')
        self.assertEqual(self.marker.read_bytes(), b'local\n')

    def test_network_abort_never_stops_replaced_unit_but_revokes_grant(self):
        def failed_restart(cmd, **kwargs):
            if 'restart' in cmd:
                self.loaded['DropInPaths'] = '/other/override.conf'
                self.grant.write_text('unsafe')
                raise subprocess.CalledProcessError(1, cmd)
            return self.desktop(cmd, **kwargs)

        self.desktop_run.side_effect = failed_restart
        with self.assertRaisesRegex(SystemExit, 'Could not confirm: service stop'):
            self.setup_command('install', '--network')
        self.assertEqual(self.service_changes(), ['daemon-reload', 'enable', 'restart'])
        self.assertEqual(self.marker.read_bytes(), b'local\n')
        self.assertFalse(self.grant.exists())
        self.helper.remove.assert_not_called()

    def test_failed_network_upgrade_readiness_preserves_active_profile_and_grant(self):
        self.existing_network()
        self.grant.write_bytes(b'current')
        self.status = b'{"accessProfile":"network"}'
        self.info = b'{"helper":"unavailable"}'
        with self.assertRaises(SystemExit):
            self.setup_command('install')
        self.assertEqual(self.marker.read_bytes(), b'network\n')
        self.assertEqual(self.grant.read_bytes(), b'current')
        self.assertFalse(any('stop' in c.args[0] for c in self.desktop_run.call_args_list))
        self.helper.remove.assert_not_called()

    def fail_network_publication(self):
        with mock.patch.object(marketplace, 'write_profile', side_effect=OSError), self.assertRaises(SystemExit) as err:
            self.setup_command('install', '--network')
        self.helper.install.assert_called_once_with(self.repo)
        self.helper.remove.assert_not_called()
        self.assertFalse(any('restart' in c.args[0] for c in self.desktop_run.call_args_list))
        self.assertFalse(self.grant.exists())
        self.helper.managed.return_value = True
        self.desktop_run.reset_mock()
        return str(err.exception)

    def test_failed_promotion_leaves_helper_for_explicit_local_cleanup(self):
        self.setup_command('install', '--local')
        self.desktop_run.reset_mock()
        self.helper.reset_mock()
        message = self.fail_network_publication()
        self.assertEqual(self.marker.read_bytes(), b'local\n')
        self.setup_command('install', '--local')
        self.helper.managed.assert_called_once_with(self.repo)
        self.helper.remove.assert_called_once_with(self.repo)
        self.assertIn('Helper', message)
        self.assertIn('install --local', message)

    def test_remove_with_local_marker_handles_interrupted_helper_and_cancel(self):
        self.setup_command('install')
        self.desktop_run.reset_mock()
        self.helper.reset_mock()
        self.fail_network_publication()
        self.desktop_run.side_effect = self.issue_on_stop
        self.helper.remove.side_effect = SystemExit('cancelled')
        with self.assertRaisesRegex(SystemExit, 'cancelled'):
            self.setup_command('remove')
        self.helper.remove.assert_called_once_with(self.repo)
        self.assertTrue(self.unit.exists())
        self.assertFalse(self.grant.exists())
        self.assertEqual(self.marker.read_bytes(), b'local\n')
        self.assertNotIn('Service removed', self.output.getvalue())
        self.helper.remove.side_effect = None
        self.setup_command('remove')
        self.assertFalse(self.unit.exists())
        self.assertEqual(self.helper.remove.call_count, 2)

    def test_first_failed_install_cleanup_requires_ownership_and_never_removes_foreign_files(self):
        message = self.fail_network_publication()
        self.assertFalse(self.unit.exists())
        self.assertFalse(self.marker.exists())
        self.cli.parent.mkdir(parents=True)
        self.cli.write_bytes(b'unrelated')
        self.helper.managed.return_value = False
        with self.assertRaises(SystemExit):
            self.setup_command('remove')
        self.helper.remove.assert_not_called()
        self.helper.managed.return_value = True
        self.setup_command('remove')
        self.helper.remove.assert_called_once_with(self.repo)
        self.desktop_run.assert_not_called()
        self.assertEqual(self.cli.read_bytes(), b'unrelated')
        self.assertNotIn('Service removed', self.output.getvalue())
        self.assertIn('remove', message)

    def test_cancel_network_install_after_stop_never_promotes_local_or_replays(self):
        self.setup_command('install')
        self.desktop_run.reset_mock()
        stop = ('systemctl', '--user', 'stop', marketplace.UNIT)

        def cancel(repo):
            self.assertFalse(self.grant.exists())
            self.assertEqual(self.marker.read_bytes(), b'local\n')
            raise SystemExit('cancelled')

        self.desktop_run.side_effect = self.issue_on_stop
        self.helper.install.side_effect = cancel
        with self.assertRaisesRegex(SystemExit, 'cancelled'):
            self.setup_command('install', '--network')
        self.desktop_run.assert_any_call(stop, check=True)
        self.helper.install.assert_called_once_with(self.repo)
        self.assertEqual(self.marker.read_bytes(), b'local\n')
        self.assertFalse(self.grant.exists())
        self.assertFalse(any('restart' in c.args[0] for c in self.desktop_run.call_args_list))

    def existing_network(self):
        marketplace.prepare(self.data, {'loader': 'omarchy'})
        self.marker.write_bytes(b'network\n')
        self.marker.chmod(0o600)
        self.unit.parent.mkdir(parents=True)
        self.unit.write_text(marketplace.unit_text())
        self.cli.parent.mkdir(parents=True)
        self.cli.symlink_to(self.repo/'reactorctl')

    def issue_on_stop(self, cmd, **kwargs):
        if cmd in (('systemctl', '--user', 'stop', marketplace.UNIT),
                   ('systemctl', '--user', 'disable', '--now', marketplace.UNIT)):
            self.grant.write_text('saved on shutdown')
        return self.desktop(cmd, **kwargs)

    def test_local_downgrade_and_removal_keep_retryable_network_marker_on_cancel(self):
        self.existing_network()
        self.desktop_run.side_effect = self.issue_on_stop
        key = (self.private/'api.key').read_bytes()
        for args, stop in ((('install', '--local'), 'stop'), (('remove',), 'disable')):
            self.desktop_run.reset_mock()
            self.helper.reset_mock()
            self.grant.write_text('old')

            def cancel(repo):
                self.assertTrue(any(stop in c.args[0] for c in self.desktop_run.call_args_list))
                self.assertFalse(self.grant.exists())
                self.assertEqual(self.marker.read_bytes(), b'network\n')
                raise SystemExit('cancelled')

            self.helper.remove.side_effect = cancel
            with self.assertRaisesRegex(SystemExit, 'cancelled'):
                self.setup_command(*args)
            self.assertEqual(self.helper.mock_calls, [mock.call.remove(self.repo)])
            self.assertEqual(self.marker.read_bytes(), b'network\n')
            self.assertEqual(self.unit.read_text(), marketplace.unit_text())
            self.assertTrue(self.cli.is_symlink())
            self.assertFalse(self.grant.exists())
            self.assertFalse(any('restart' in c.args[0] for c in self.desktop_run.call_args_list))
            self.assertNotIn('Service removed', self.output.getvalue())
        self.helper.remove.side_effect = None
        self.setup_command('remove')
        self.assertEqual(self.marker.read_bytes(), b'local\n')
        self.assertFalse(self.grant.exists())
        self.assertFalse(self.unit.exists())
        self.assertFalse(self.cli.is_symlink())
        self.assertEqual((self.private/'api.key').read_bytes(), key)

    def test_downgrade_removes_helper_once_and_local_remove_revokes_again(self):
        self.existing_network()
        self.desktop_run.side_effect = self.issue_on_stop
        self.setup_command('install', '--local')
        self.assertEqual(self.marker.read_bytes(), b'local\n')
        self.assertFalse(self.grant.exists())
        self.assertEqual(self.helper.mock_calls, [mock.call.remove(self.repo)])
        self.setup_command('remove')
        self.assertFalse(self.grant.exists())
        self.assertEqual(self.helper.mock_calls, [mock.call.remove(self.repo), mock.call.managed(self.repo)])

    def test_downgrade_refuses_marker_replaced_during_stop_before_helper(self):
        self.existing_network()

        def changed(cmd, **kwargs):
            if 'stop' in cmd:
                self.marker.unlink()
                self.marker.symlink_to(self.private/'api.key')
            return self.issue_on_stop(cmd, **kwargs)

        self.desktop_run.side_effect = changed
        with self.assertRaises(SystemExit):
            self.setup_command('install', '--local')
        self.assertFalse(self.grant.exists())
        self.assertTrue(self.marker.is_symlink())
        self.assertEqual(self.helper.mock_calls, [])
        self.assertFalse(any('restart' in c.args[0] for c in self.desktop_run.call_args_list))

    def test_network_update_refuses_grant_symlink_after_authorization(self):
        self.existing_network()
        self.status = b'{"accessProfile":"network"}'
        self.helper.install.side_effect = lambda repo: self.grant.symlink_to(self.private/'api.key')
        key = (self.private/'api.key').read_bytes()
        with self.assertRaises(SystemExit):
            self.setup_command('install')
        self.helper.install.assert_called_once_with(self.repo)
        self.assertEqual((self.private/'api.key').read_bytes(), key)
        self.assertFalse(any('restart' in c.args[0] for c in self.desktop_run.call_args_list))

    def test_remove_rechecks_loaded_unit_before_disable_and_unlink(self):
        self.existing_network()
        self.grant.write_text('current')
        with mock.patch.dict(self.loaded, DropInPaths='/other/override.conf'):
            with self.assertRaisesRegex(SystemExit, 'verify remote access manually'):
                self.setup_command('remove')
        self.assertEqual(self.service_changes(), [])
        self.assertEqual(self.helper.mock_calls, [])
        self.assertEqual(self.grant.read_text(), 'current')
        self.helper.remove.side_effect = lambda repo: self.loaded.update(DropInPaths='/other/override.conf')
        with self.assertRaisesRegex(SystemExit, 'verify remote access manually'):
            self.setup_command('remove')
        self.assertEqual(self.service_changes(), ['disable'])
        self.assertTrue(self.cli.is_symlink())
        self.assertEqual(self.unit.read_text(), marketplace.unit_text())
        self.assertFalse(self.grant.exists())

    def test_grant_unlink_error_stops_before_helper_and_keeps_service(self):
        self.existing_network()
        self.desktop_run.side_effect = self.issue_on_stop
        with mock.patch.object(Path, 'unlink', side_effect=PermissionError), self.assertRaises(SystemExit):
            self.setup_command('remove')
        self.assertEqual(self.marker.read_bytes(), b'network\n')
        self.assertTrue(self.unit.exists())
        self.assertEqual(self.helper.mock_calls, [])
        self.assertNotIn('Service removed', self.output.getvalue())

    def test_legacy_check_warns_without_changing_state_and_install_needs_lock(self):
        self.existing_network()
        self.marker.unlink()
        self.grant.write_text('legacy')
        fd = os.open(marketplace.HOME, os.O_DIRECTORY)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with self.assertRaisesRegex(SystemExit, 'already running'):
            self.setup_command('install', '--network')
        self.desktop_run.assert_not_called()
        self.assertEqual(self.helper.mock_calls, [])
        self.setup_command('check')
        self.assertEqual([c.args[0][-1] for c in self.desktop_run.call_args_list], ['check'])
        self.assertEqual(self.grant.read_text(), 'legacy')
        self.assertFalse(self.marker.exists())
        self.assertIn('remote access may still be open', self.output.getvalue())

    def test_legacy_install_rejects_manual_checkout_other_unit_and_unsafe_paths(self):
        self.existing_network()
        self.marker.unlink()
        self.grant.write_text('legacy')
        with mock.patch.object(marketplace, 'CHECKOUT', self.repo/'other'), self.assertRaises(SystemExit):
            self.setup_command('install')
        stock = marketplace.unit_text()
        for other in (stock.replace(marketplace.PLUGIN_ID, marketplace.LEGACY_PLUGIN_ID),
                      stock.replace('.config/omarchy/plugins/'+marketplace.PLUGIN_ID, 'Projects/manual'),
                      stock + 'ExecStop=other\n'):
            self.unit.write_text(other)
            with self.assertRaisesRegex(SystemExit, 'verify remote access manually'):
                self.setup_command('install')
            self.assertEqual(self.unit.read_text(), other)
        self.unit.write_text(stock)
        (self.data/'.venv').symlink_to(self.repo)
        with self.assertRaisesRegex(SystemExit, 'environment path'):
            self.setup_command('install')
        self.desktop_run.assert_not_called()
        self.assertEqual(self.helper.mock_calls, [])
        self.assertEqual(self.grant.read_text(), 'legacy')

    def test_legacy_install_closes_access_before_fallible_preflight(self):
        self.existing_network()
        self.marker.unlink()
        stop = ('systemctl', '--user', 'stop', marketplace.UNIT)
        for stage, flags in [('panel', []), ('helper', ['--network']), ('pi', ['--local'])]:
            with self.subTest(stage=stage):
                self.loaded['ActiveState'] = 'active'
                self.grant.write_text('legacy')
                self.desktop_run.reset_mock()

                def desktop(cmd, **kwargs):
                    if cmd[-1] == 'check':
                        raise subprocess.CalledProcessError(1, cmd)
                    return self.issue_on_stop(cmd, **kwargs)

                self.desktop_run.side_effect = desktop
                self.helper.check.side_effect = SystemExit('helper unavailable')
                self.which.side_effect = lambda name: None if name == stage else '/usr/bin/true'
                error = subprocess.CalledProcessError if stage == 'panel' else SystemExit
                with self.assertRaisesRegex(error, stage):
                    self.setup_command('install', *flags)
                self.assertEqual([c.args[0] for c in self.desktop_run.call_args_list if 'stop' in c.args[0]], [stop])
                self.assertFalse(self.grant.exists())
                self.assertFalse(self.marker.exists())
                self.assertFalse(any('restart' in c.args[0] for c in self.desktop_run.call_args_list))
                self.helper.install.assert_not_called()
                self.helper.remove.assert_not_called()

    def test_legacy_install_refuses_unverified_loaded_unit_without_stop_or_revocation(self):
        self.existing_network()
        self.status = b'{"accessProfile":"network"}'
        self.marker.unlink()
        self.grant.write_text('original')
        for change in (dict(FragmentPath='/other/unit'), dict(DropInPaths='/other/override.conf'),
                       dict(Id='alias.service'), dict(LoadState='not-found'), dict(NeedDaemonReload='yes')):
            with self.subTest(change=change), mock.patch.dict(self.loaded, change):
                self.desktop_run.reset_mock()
                with self.assertRaisesRegex(SystemExit, 'verify remote access manually'):
                    self.setup_command('install', '--network')
                self.assertEqual([c.args[0][2] for c in self.desktop_run.call_args_list], ['show'])
                self.assertEqual(self.grant.read_text(), 'original')
                self.assertFalse(self.marker.exists())
                self.assertEqual(self.helper.mock_calls, [])

    def test_legacy_migration_never_restarts_service_replaced_during_authorization(self):
        self.existing_network()
        self.marker.unlink()
        self.status = b'{"accessProfile":"network"}'
        self.helper.install.side_effect = lambda repo: self.unit.write_text('replacement')
        with self.assertRaisesRegex(SystemExit, 'verify remote access manually'):
            self.setup_command('install', '--network')
        self.assertEqual(self.unit.read_text(), 'replacement')
        self.assertEqual(self.marker.read_bytes(), b'local\n')
        self.assertEqual([c.args[0][2] for c in self.desktop_run.call_args_list
                          if c.args[0][0] == 'systemctl' and 'show' not in c.args[0]], ['stop'])

    def service_changes(self):
        return [c.args[0][2] for c in self.desktop_run.call_args_list
                if c.args[0][0] == 'systemctl' and c.args[0][2] != 'show']

    def test_legacy_drop_in_during_authorization_blocks_retry_with_local_marker(self):
        self.existing_network()
        self.marker.unlink()
        self.status = b'{"accessProfile":"network"}'
        self.helper.install.side_effect = lambda repo: self.loaded.update(DropInPaths='/other/override.conf')
        with self.assertRaisesRegex(SystemExit, 'verify remote access manually'):
            self.setup_command('install', '--network')
        self.assertEqual(self.service_changes(), ['stop'])
        self.assertEqual(self.unit.read_text(), marketplace.unit_text())
        self.assertEqual(self.marker.read_bytes(), b'local\n')
        self.desktop_run.reset_mock()
        self.helper.reset_mock()
        with self.assertRaisesRegex(SystemExit, 'verify remote access manually'):
            self.setup_command('install', '--network')
        self.assertEqual(self.service_changes(), [])
        self.assertEqual(self.helper.mock_calls, [])
        self.assertEqual(self.marker.read_bytes(), b'local\n')

    def test_network_update_rechecks_loaded_unit_at_each_change(self):
        self.existing_network()
        self.grant.write_text('current')
        for stage, expected in [('entry', []), ('pip', []), ('authorization', []),
                                ('daemon-reload', ['daemon-reload']), ('enable', ['daemon-reload', 'enable']),
                                ('network-info', ['daemon-reload', 'enable', 'restart']),
                                ('check', [])]:
            with self.subTest(stage=stage):
                self.loaded = loaded_service(self.unit)
                self.desktop_run.reset_mock()
                self.helper.reset_mock()
                local = stage == 'check'  # Exercise the stop path after panel preflight.
                self.status = b'{"accessProfile":"local"}' if local else b'{"accessProfile":"network"}'

                def change(when):
                    if when == stage:
                        self.loaded['DropInPaths'] = '/other/override.conf'

                def desktop(cmd, **kwargs):
                    result = self.desktop(cmd, **kwargs)
                    if stage in cmd:
                        change(stage)
                    return result

                change('entry')
                self.desktop_run.side_effect = desktop
                self.helper.install.side_effect = lambda repo: change('authorization')
                with self.assertRaisesRegex(SystemExit, 'verify remote access manually'):
                    self.setup_command('install', '--local' if local else '--network')
                self.assertEqual(self.service_changes(), expected)
                if stage in ('entry', 'check', 'pip'):
                    self.helper.install.assert_not_called()
                    self.helper.remove.assert_not_called()
                self.assertEqual(self.grant.read_text(), 'current')
                self.assertEqual(self.marker.read_bytes(), b'network\n')
                self.assertEqual(self.unit.read_text(), marketplace.unit_text())

    def test_legacy_uncertain_stop_revokes_shutdown_grant_but_never_continues(self):
        self.existing_network()
        self.marker.unlink()
        for failure in ('command', 'still-active'):
            with self.subTest(failure=failure):
                self.desktop_run.reset_mock()

                def uncertain(cmd, **kwargs):
                    if 'stop' in cmd:
                        self.grant.write_text('issued during stop')
                        if failure == 'command':
                            raise subprocess.CalledProcessError(1, cmd)
                        return subprocess.CompletedProcess(cmd, 0)
                    return self.desktop(cmd, **kwargs)

                self.desktop_run.side_effect = uncertain
                with self.assertRaisesRegex(SystemExit, 'verify remote access manually'):
                    self.setup_command('install', '--network')
                self.assertFalse(self.grant.exists())
                self.assertFalse(self.marker.exists())
                self.assertEqual(self.helper.mock_calls, [])
                self.assertEqual([c.args[0][2] for c in self.desktop_run.call_args_list if 'show' not in c.args[0]],
                                 ['stop'])

    def test_agents_check_failure_never_attempts_package_repair_or_changes(self):
        self.existing_network()
        self.grant.write_text('current')
        before = {p: p.read_bytes() for p in self.private.iterdir()}
        panel = (marketplace.sys.executable, '-B', str(self.repo/'ops/agents_panel.py'), 'check')
        def fail_panel(cmd, **kwargs):
            if cmd == panel:
                raise subprocess.CalledProcessError(1, panel)
            return self.desktop(cmd, **kwargs)
        self.desktop_run.side_effect = fail_panel
        for flag in ('--local', '--network'):
            self.desktop_run.reset_mock()
            with self.subTest(flag=flag), self.assertRaises(subprocess.CalledProcessError):
                self.setup_command('install', flag)
            self.assertEqual([c for c in self.desktop_run.call_args_list if 'show' not in c.args[0]],
                             [mock.call(panel, check=True)])
        self.ensure.assert_not_called()
        self.helper.install.assert_not_called()
        self.helper.remove.assert_not_called()
        self.assertEqual(before, {p: p.read_bytes() for p in self.private.iterdir()})

    def test_network_preflight_failure_precedes_desktop_or_private_changes(self):
        self.helper.check.side_effect = SystemExit('not available')
        with self.assertRaisesRegex(SystemExit, 'not available'):
            self.setup_command('install', '--network')
        self.assertEqual(self.helper.mock_calls, [mock.call.check(self.repo)])
        self.desktop_run.assert_not_called()
        self.ensure.assert_not_called()
        self.assertFalse(self.data.exists())

    def test_nonexclusive_service_refused_before_helper_or_stop(self):
        self.existing_network()
        (self.repo/'alias').hardlink_to(self.unit)
        for action in ('check', 'install', 'remove'):
            with self.subTest(action=action), self.assertRaises(SystemExit):
                self.setup_command(action)
        self.desktop_run.assert_not_called()
        self.assertEqual(self.helper.mock_calls, [])

    def test_status_retries_reads_not_restart(self):
        attempts = iter([subprocess.TimeoutExpired('status', 10),
                         subprocess.CompletedProcess([], 1, self.status),
                         subprocess.CompletedProcess([], 0, self.status)])

        def starting(cmd, **kwargs):
            if cmd == [self.cli, 'status']:
                status = next(attempts)
                if isinstance(status, Exception):
                    raise status
                return status
            return self.desktop(cmd, **kwargs)

        self.desktop_run.side_effect = starting
        self.setup_command('install')
        commands = [c.args[0] for c in self.desktop_run.call_args_list]
        self.assertEqual(commands.count([self.cli, 'status']), 3)
        self.assertEqual(commands.count(('systemctl', '--user', 'restart', marketplace.UNIT)), 1)

    def test_status_requires_exact_profile_before_panel_install(self):
        for payload in (b'private junk', b'[]', b'{"other":{"accessProfile":"local"}}',
                        b'{"accessProfile":"network","detail":"private"}'):
            with self.subTest(payload=payload):
                self.desktop_run.reset_mock()
                self.status = payload
                with self.assertRaises(SystemExit) as error:
                    self.setup_command('install')
                self.assertNotIn('private', str(error.exception)+self.output.getvalue())
                commands = [c.args[0] for c in self.desktop_run.call_args_list]
                self.assertIn([self.cli, 'status'], commands)
                self.assertLessEqual(commands.count([self.cli, 'status']), 60)
                self.assertFalse(any(c[-1] == 'install' for c in commands))
                self.assertNotIn([self.cli, 'network-info'], commands)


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
