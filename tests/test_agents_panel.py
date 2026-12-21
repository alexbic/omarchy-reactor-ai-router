import json
import os
import runpy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from ops import agents_panel as panel


class PanelInstallationTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        local = root/'plugins'
        self.start_patch(mock.patch.dict(os.environ, XDG_STATE_HOME=str(root/'state'), XDG_DATA_HOME=str(root/'data')))
        self.start_patch(mock.patch.multiple(
            panel, LOCAL=local, CLONE=local/panel.CLONE_ID, REACTOR=local/panel.PLUGIN_ID,
            STOCK=root/'stock', PLUGINS=Path('/usr/share/omarchy/shell/plugins'),
            CTL=root/'reactorctl'))
        panel.CTL.touch()
        self.run = self.start_patch(mock.patch.object(panel.subprocess, 'run'))

    def start_patch(self, patch):
        self.addCleanup(patch.stop)
        return patch.start()

    def test_missing_agents_requires_separate_repair_without_commands(self):
        for present in ((), ('manifest.json',), ('Panel.qml',)):
            with self.subTest(present=present), TemporaryDirectory() as tmp, \
                 mock.patch.object(panel, 'STOCK', Path(tmp)):
                for name in present:
                    (panel.STOCK/name).touch()
                with self.assertRaisesRegex(SystemExit, 'Agents.*[Rr]estore Omarchy separately'):
                    panel.ensure_agents()
        panel.STOCK.mkdir()
        for name in ('manifest.json', 'Panel.qml'):
            (panel.STOCK/name).touch()
        panel.ensure_agents()
        self.run.assert_not_called()

    def test_settings_only_and_local_edits_are_preserved(self):
        self.assertTrue(panel.install_settings())
        self.assertFalse(panel.install_settings())
        self.assertFalse((panel.REACTOR/'BarWidget.qml').exists())
        target = panel.REACTOR/'Panel.qml'
        target.write_text('local edits')
        with self.assertRaisesRegex(ValueError, 'Local changes'):
            panel.install_settings()
        self.assertEqual(target.read_text(), 'local edits')
        self.run.assert_not_called()

    def test_legacy_id_upgrade(self):
        legacy=panel.LOCAL/panel.LEGACY_PLUGIN_ID
        with mock.patch.multiple(panel,REACTOR=legacy,PLUGIN_ID=panel.LEGACY_PLUGIN_ID), \
             mock.patch.object(panel,'stage_settings') as stage:
            def old(path):
                path.mkdir()
                (path/'manifest.json').write_text(json.dumps({'id':panel.LEGACY_PLUGIN_ID}))
            stage.side_effect=old
            panel.install_settings()
            panel.install_icons()
        self.run.reset_mock()
        self.assertTrue(panel.install_settings())
        self.assertTrue(panel.install_icons())
        self.assertFalse(legacy.exists())
        self.run.assert_any_call(('omarchy','plugin','disable',panel.LEGACY_PLUGIN_ID),check=True)
        self.assertEqual(json.loads((panel.REACTOR/'manifest.json').read_text())['id'],panel.PLUGIN_ID)
        self.assertTrue(list(panel.LOCAL.parent.glob('reactor-backup-*/'+panel.LEGACY_PLUGIN_ID)))
        self.assertFalse(panel.install_settings())

    def test_window_icons_use_installed_assets_and_preserve_local_edits(self):
        panel.install_settings()
        with mock.patch.object(panel.shutil, 'which', return_value='/usr/bin/gtk-update-icon-cache'):
            self.assertTrue(panel.install_icons())
            self.assertFalse(panel.install_icons())
        theme = Path(os.environ['XDG_DATA_HOME'])/'icons/hicolor'
        self.run.assert_called_once_with(('gtk-update-icon-cache','-f','-t',str(theme)),check=True)
        for suffix, variant in (('', 'dark'), ('-symbolic', 'symbolic')):
            icon = theme/'scalable/apps'/f'org.omarchy.reactor{suffix}.svg'
            self.assertTrue(icon.samefile(panel.REACTOR/'assets'/f'reactor-logo-{variant}.svg'))
        icon.unlink()
        icon.write_text('local icon')
        with self.assertRaisesRegex(ValueError, 'Local changes'):
            panel.install_icons()
        self.assertEqual(icon.read_text(),'local icon')

    def make_clone(self):
        panel.CLONE.mkdir(parents=True)
        (panel.CLONE/'manifest.json').write_text(json.dumps({
            'id': panel.CLONE_ID, 'omarchy': {'clonedFrom': 'omarchy.agents'}}))

    def test_activate_existing_clone_and_show_reactor(self):
        self.make_clone()
        (panel.CLONE/'Panel.qml').write_text('current')
        panel.install_settings()
        panel.install_icons()
        self.run.return_value.returncode = 1  # unlocked
        with mock.patch.object(panel.shutil, 'which', return_value='/usr/bin/pi'), \
             mock.patch.object(panel.subprocess, 'check_output', return_value=b'{"agentsPublished": true}'), \
             mock.patch.object(panel, 'wait_for') as wait:
            panel.deploy({'Panel.qml': 'current'})
        for plugin in (panel.PLUGIN_ID, panel.CLONE_ID):
            self.run.assert_any_call(('omarchy', 'plugin', 'enable', plugin), check=True)
        self.assertEqual(wait.call_args.args, ('omarchy-shell', 'omarchy.agents', 'showAgent', 'reactor', 'true'))
        self.assertNotIn(mock.call(('omarchy', 'restart', 'shell'), check=True), self.run.call_args_list)

    def test_device_summary_only_exports_display_fields(self):
        summary=runpy.run_path(str(panel.SETTINGS.parent/'reactorctl'))['device_summary']
        state=dict(tokens=['private'],active=[dict(model='demo',id='private')],devices=[
            dict(kind='eGPU',slot='private',name='AMD Radeon AI PRO R9700',total=32768,used=21000,
                 models=[dict(name='demo',used=16000,estimated=False,shared=2,command='private'),
                         dict(name='small',used=None,estimated=True)]),
            dict(kind='iGPU',name='AMD Radeon 890M',total=16384,used=0,models=[]),
            dict(kind='CPU',name='AMD Ryzen AI 9 HX 470',total=48000,used=14000,models=[])])
        devices=summary(state)
        self.assertNotIn('private',json.dumps(devices))
        self.assertEqual([d['shortName'] for d in devices],['R9700','890M','HX 470'])
        self.assertEqual([m['active'] for m in devices[0]['models']],[True,False])
        self.assertIsNone(devices[0]['models'][1]['used'])
        state['active']=[]
        self.assertFalse(summary(state)[0]['models'][0]['active'])
        state['devices']=state['devices'][-1:]
        self.assertEqual([d['kind'] for d in summary(state)],['CPU'])

    def test_agents_logo_upgrade_uses_native_theme_candidates(self):
        stock = panel.PLUGINS/'agents'
        if not (stock/'Panel.qml').is_file():
            self.skipTest('Requires local Omarchy Agents')
        self.make_clone()
        with mock.patch.object(panel, 'STOCK', stock):
            panel.install(panel.CLONE, panel.changes(with_logo=False))
            previous = panel.changes()
            for name, asset in panel.LEGACY_MARKS.items():
                previous[name] = (panel.SETTINGS/'assets'/asset).read_text()
            panel.install(panel.CLONE, previous)
            panel.install(panel.CLONE, panel.changes())
            installed = (panel.CLONE/'Panel.qml').read_text()
            self.assertIn('property var candidates: root.iconCandidatesForProvider(provider, root.surface)', installed)
            for name, ink in (('reactor','#fff'),('reactor-light','#111')):
                icon = panel.CLONE/'assets'/f'{name}.svg'
                self.assertIn(f'stroke="{ink}"', icon.read_text())
                self.assertIn('viewBox="92 92 328 328"', icon.read_text())
                self.assertNotIn('<rect', icon.read_text())
            icon.write_text('custom')
            with self.assertRaisesRegex(ValueError, 'Local changes'):
                panel.install(panel.CLONE, panel.changes())

    def test_upgrade_gear_target_only(self):
        self.make_clone()
        target=panel.CLONE/'Panel.qml'
        expected='"summon", "'+panel.PLUGIN_ID+'"'
        target.write_text('"summon", "'+panel.LEGACY_PLUGIN_ID+'"')
        panel.install(panel.CLONE,{'Panel.qml':expected})
        self.assertEqual(target.read_text(),expected)

    def test_upgrade_known_agents_version_preserves_custom_edits(self):
        self.make_clone()
        current={'Panel.qml':'new'}
        def previous(with_settings=True,with_devices=True,with_logo=True):
            return {'Panel.qml':'previous' if with_settings and not with_devices else 'older'}
        with mock.patch.object(panel,'changes',side_effect=previous):
            target=panel.CLONE/'Panel.qml'
            target.write_text('previous')
            panel.check_clone(panel.CLONE,current)
            target.write_text('previous + local edits')
            with self.assertRaisesRegex(ValueError,'Local changes'):
                panel.check_clone(panel.CLONE,current)
