"""Structural contracts for the main Reactor panel (no running shell needed)."""
import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path


PLUGIN = Path(__file__).resolve().parents[1] / "plugin"
VIEW = (PLUGIN / "ReactorView.qml").read_text()


class ReactorLayoutTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('qml6') and hasattr(os, 'memfd_create'), 'requires Linux and Qt 6')
    def test_legacy_status_reaches_a_visible_wrapped_warning_in_both_languages(self):
        panel = (PLUGIN / 'Panel.qml').read_text()
        logic = panel[panel.index('  property var snapshot:'):panel.index('  property bool failed:')]
        card = VIEW.split('objectName: "accessCard"', 1)[1].split('\n      }', 1)[0]
        warning = re.search(r'Label \{\s+id: accessWarningLabel\s+[^{}]*\}', card)
        if warning is None:
            self.fail('missing warning in the access card')
        self.assertIn('visible: view.mainScreen || !view.s', card)
        self.assertIn('visible: !!view.s && view.mainScreen', card)
        self.assertIn('visible: !view.s && !view.host.accessWarning', card)
        self.assertIn('visible: !view.host.accessWarning && (!view.s || host.failed)', VIEW)
        messages = [json.loads((PLUGIN / 'i18n' / f'{lang}.json').read_text()) for lang in ('en', 'ru')]
        for catalog, stop, update in zip(messages, ('stop the old service', 'остановите старую службу'),
                                         ('complete the update', 'завершите обновление')):
            for key in ('legacyNetworkActive', 'accessUnconfirmed'):
                self.assertIn(stop, catalog[key].lower())
                self.assertIn(update, catalog[key].lower())
        # Exercise the actual decoder, status acceptance and Text bindings without Quickshell or IPC.
        source = f'''import QtQuick
        import QtQuick.Layouts
        import "{(PLUGIN / 'State.js').as_uri()}" as State
        Item {{
          id: view
          property var host: view
          property var s: snapshot
          property bool connected: snapshot !== null
          property bool failed: false
          property var messages: {json.dumps(messages, ensure_ascii=False)}
          property int language: 0
          property var t: QtObject {{ function t(key) {{ return view.messages[view.language][key] }} }}
          {logic}
          component Label: Text {{ textFormat: Text.PlainText; elide: Text.ElideRight; width: 320 }}
          {warning[0].replace('Commons.Color.warning', '"orange"')}
        ''' + '''
          Component.onCompleted: {
            try {
              const status = {schema:1, generation:"0123456789abcdef", port:19480, mode:"auto", cloud:"off",
                jev:"missing", tokens:[], active:[], last:{}, models:[], gpus:[], devices:[],
                network:{active:true, bind:"0.0.0.0", lastBind:"0.0.0.0", port:19482, suffix:"abcdef"}}
              for (const key of ["legacyNetworkActive", "accessUnconfirmed"]) {
                acceptSnapshot(JSON.stringify(status))
                for (const index of [0,1]) {
                  language = index
                  const label = accessWarningLabel
                  if (s || !label.visible || label.text !== messages[language][key] ||
                      label.lineCount < 2 || label.truncated) throw Error(key + ": " + language)
                }
                delete status.network
              }
              status.accessProfile = "local"
              acceptSnapshot(JSON.stringify(status))
              if (!s || accessWarningLabel.visible) throw Error("local recovery")
              Qt.quit()
            } catch (e) { console.error(e); Qt.exit(1) }
          }
        }'''
        with os.fdopen(os.memfd_create('warning.qml'), 'w') as script:
            script.write(source)
            script.flush()
            subprocess.run(['qml6', '-a', 'gui', '-f', f'/proc/self/fd/{script.fileno()}'],
                           pass_fds=(script.fileno(),), timeout=10, check=True,
                           env=dict(os.environ, QML_DISABLE_DISK_CACHE='1', QT_QPA_PLATFORM='offscreen'))

    def test_main_cards_keep_the_access_switch_and_lists_together(self):
        cards = re.findall(r'^      SectionCard \{\n(.*?)^      \}', VIEW, re.M | re.S)
        self.assertEqual(len(cards), 3)
        access, devices, models = cards
        for card, name in zip(cards, ("accessCard", "devicesCard", "modelsCard")):
            self.assertIn(f'objectName: "{name}"', card)
        self.assertEqual(VIEW.count("AccessTabs {"), 1)
        self.assertRegex(access, r'(?s)text: "Reactor".*AccessTabs \{.*settings: network.*'
                                 r'text: "×".*NetworkSettings \{.*id: network')
        self.assertIn("!!view.s && network.networkProfile", access)
        self.assertNotIn('t("cloudOn")', access)
        # Parent visibility also changes during a cURL round trip. The close
        # button must never claim the tabs' cell while both are hidden.
        self.assertNotIn("Layout.column: accessTabs.visible", access)
        self.assertRegex(devices, r'(?s)t\("devicesHeading"\).*DeviceList \{')
        self.assertRegex(models, r'(?s)t\("modelsHeading"\).*t\("cloudOn"\).*'
                                 r'ListView \{.*objectName: "modelsList"')

    def test_model_space_tracks_frame_and_controls(self):
        panel = (PLUGIN / "Panel.qml").read_text()
        self.assertIn('nameMetrics.advanceWidth("0".repeat(25))', panel)
        self.assertIn('2 * view.cardPadding', panel)
        self.assertIn('accessTabs.implicitWidth', VIEW)
        self.assertIn('Layout.row: header.stacked ? 1 : 0', VIEW)
        for measured in ('accessCard', 'devicesCard', 'modelTools'):
            self.assertIn(f'{measured}.implicitHeight', VIEW)

    @unittest.skipUnless(shutil.which("node"), "requires node like tests/view.mjs")
    def test_curl_does_not_switch_to_another_target_when_an_address_disappears(self):
        subprocess.run(["node", "-e", r"""
            const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict')
            const qml = fs.readFileSync('CurlSettings.qml', 'utf8')
            const State = {}
            vm.runInNewContext(fs.readFileSync('State.js','utf8'), State)
            const snapshot = {port: 4321, accessProfile: 'network', network: {
              active: true, mode: 'proxy', bind: '127.0.0.1', port: 8443, interface: '',
              suffix: '123456', url: 'https://proxy.example.org/v1'
            }}
            const ctx = {State, snapshot, selectedUrl: snapshot.network.url, chat: false,
                         modelId: 'auto', prompt: {text: ''}, stream: false}
            function update() {
              for (const key of ['targets', 'address', 'commandText']) {
                const line = qml.split('\n').find(s => s.includes(' ' + key + ': '))
                ctx[key] = vm.runInNewContext(line.split(': ').slice(1).join(': '), ctx)
              }
            }
            update()
            assert.equal(ctx.address, snapshot.network.url)
            assert.ok(ctx.commandText.includes(ctx.address + '/models'))
            snapshot.accessProfile = 'local'
            update()
            assert.equal(ctx.address, '')
            assert.equal(ctx.commandText, '')
            ctx.selectedUrl = State.localEndpoint(snapshot)
            update()
            assert.ok(ctx.commandText.includes(ctx.selectedUrl + '/models'))
            snapshot.port++
            update()
            assert.equal(ctx.address, '')
            assert.equal(ctx.commandText, '')
        """], cwd=PLUGIN, check=True)

    @unittest.skipUnless(shutil.which('qml6') and hasattr(os, 'memfd_create'), 'requires Linux and Qt 6')
    def test_curl_selection_expires_permanently_on_target_or_generation_change(self):
        # Run the real bindings and change signals, without loading the shell or a service.
        qml = (PLUGIN / 'CurlSettings.qml').read_text()
        logic = qml[qml.index('  readonly property var snapshot:'):qml.index('  spacing:')]
        picker = qml.split('id: targetPicker', 1)[1].split('\n  }', 1)[0]
        bindings = picker[picker.index('    value:'):]
        source = f'''import QtQml
        import "{(PLUGIN / 'State.js').as_uri()}" as State
        QtObject {{
          id: settings
          property var host: ({{snapshot:null}})
          property var prompt: ({{text:"edited"}})
          {logic}
          property QtObject picker: QtObject {{
            id: targetPicker
            signal changed(string url)
            property var options
            property string value
            {bindings}
          }}
        ''' + '''
          function check(url, step, post = true) {
            const expected = url ? State.curlCommand(snapshot, url, post, "custom", "edited", true) : ""
            if (selectedUrl !== url || address !== url || picker.value !== url ||
                commandText !== expected || (url && !expected) || modelId !== "custom" ||
                prompt.text !== "edited" || chat !== post || !stream) throw Error(step)
          }
          function pick(url) {
            if (!picker.options.some(row => row.value === url)) throw Error("missing option")
            picker.value = url // Dropdown writes its value before emitting changed.
            picker.changed(url)
            check(url, "manual selection")
          }
          Component.onCompleted: {
            try {
              const vpn = n => ({name:"wg" + n, ip:"192.0.2." + n, kind:"WireGuard",
                                 url:State.vpnUrl("192.0.2." + n, 8443)})
              const a = vpn(1), b = vpn(2)
              const s = {port:4321, generation:"1234567890abcdef", accessProfile:"network",
                models:[{id:"custom", role:"local"}], network:{mode:"vpn", active:true,
                port:8443, suffix:"123456", interface:a.name, bind:a.ip, url:a.url, bindings:[a,b]}}
              function refresh(changes, bindings) {
                const data = JSON.parse(JSON.stringify(s))
                Object.assign(data, changes)
                if (bindings) {
                  data.network.bindings = bindings
                  data.network.interface = bindings[0].name
                }
                host = {snapshot:data}
              }
              refresh()
              modelId = "custom"
              stream = true
              selectTarget(a.url)
              check(a.url, "preselection")
              refresh({generation:"fedcba0987654321"})
              check("", "generation changed")
              refresh()
              check("", "generation returned")
              for (const change of [{name:"wgNew"}, {kind:"NetBird"}, {ip:"192.0.2.3"}, null]) {
                selectTarget(a.url)
                pick(b.url)
                refresh({snapshotRevision:"2"})
                check(b.url, "ordinary refresh")
                refresh({}, [Object.assign(vpn(1), {name:"wgOther"}), b])
                check(b.url, "unselected interface changed")
                refresh({}, change ? [a, Object.assign(vpn(2), change)] : [a])
                check("", "selected binding changed: " + JSON.stringify(change))
                refresh()
                check("", "binding returned")
                pick(b.url)
              }
              const local = State.localEndpoint(s)
              pick(local)
              chat = false
              refresh({}, [a])
              check(local, "local GET unaffected by VPN removal", false)
              refresh({generation:""})
              check("", "missing generation", false)
              refresh()
              check("", "local GET must not return", false)
              Qt.quit()
            } catch (error) { console.error(error); Qt.exit(1) }
          }
        }'''
        with os.fdopen(os.memfd_create('curl.qml'), 'w') as script:
            script.write(source)
            script.flush()
            subprocess.run(['qml6', '-a', 'core', '-f', f'/proc/self/fd/{script.fileno()}'],
                           pass_fds=(script.fileno(),), timeout=10, check=True,
                           env=dict(os.environ, QML_DISABLE_DISK_CACHE='1', QT_FORCE_STDERR_LOGGING='1'))

    def test_curl_round_trip_keeps_the_browsed_tab_not_the_listener_mode(self):
        self.assertRegex(VIEW, r'(?s)onCurlRequested:.*network.currentTab.*'
                               r'view.section\("curl"\).*curl.selectTarget\(url\)')
        self.assertRegex(VIEW, r'(?s)host.section === "curl".*section\(""\).*network.showTab\(')
        self.assertRegex(VIEW, r'(?s)onSChanged\(\).*if \(!view.s\).*view.host.editing = false.*'
                               r'view.section\(""\).*view.resetFilters\(\)')

    @unittest.skipUnless(shutil.which("node"), "requires node like tests/view.mjs")
    def test_curl_back_restores_only_a_continuously_active_vpn_binding(self):
        subprocess.run(["node", "-e", r"""
            const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict')
            const viewQml = fs.readFileSync('ReactorView.qml', 'utf8')
            const netQml = fs.readFileSync('NetworkSettings.qml', 'utf8')
            const State = {}
            vm.runInNewContext(fs.readFileSync('State.js', 'utf8'), State)
            const bindings = Array.from({length:16}, (_, i) => {
              const ip = '192.0.2.' + (i+1)
              return {ip, name:'wg'+i, kind:'WireGuard', url:State.vpnUrl(ip, 8443)}
            })
            const first = bindings[0], last = bindings.at(-1)
            const s = {accessProfile:'network', generation:'1234567890abcdef', port:4321,
              network:{mode:'vpn', active:true, port:8443, suffix:'123456', bindings,
                interface:first.name, bind:first.ip, url:first.url}}
            const host = {snapshot:s, section:'', opened:true, connected:true}
            const network = vm.createContext({State, host, pickedUrl:'', editor:'', scanEpoch:0,
              secretEpoch:0, proxy:{clear(){}}, scan:null, readKey:null, hideTimer:null,
              get visible() { return !host.section }})
            for (const name of ['networkProfile','networkAvailable','net','endpoint','mode','currentTab',
                                'activeRows','selectedVpn','address','proxyAddress','generation']) {
              const expr = netQml.match(new RegExp(`readonly property \\w+ ${name}: (.+)`))[1]
              Object.defineProperty(network, name, {get: () => vm.runInContext(expr, network)})
            }
            const view = vm.createContext({State, host, network, curlTab:'', page:{}, models:{refresh(){}},
              curl:{targets:State.curlTargets(s), selectTarget(url){this.selectedUrl=url}},
              get s() { return host.snapshot }, get mainScreen() { return !host.section },
              forceActiveFocus(){}})
            view.view = view
            for (const [qml, ctx] of [[netQml, network], [viewQml, view]])
              for (const fn of qml.matchAll(/^  function \w+\(.*?\) \{.*?^  \}/gms))
                vm.runInContext(fn[0], ctx)
            const open = vm.runInContext(viewQml.match(/onCurlRequested: (url => \{.*?\n          \})/s)[1], view)
            const update = vm.runInContext('(' + viewQml.match(/function onSChanged\(\) \{.*?\n            \}/s)[0] + ')', view)
            const hidden = netQml.match(/onNetworkAvailableChanged: (.+)/)[1]
            function roundTrip(intermediate, expected) {
              network.pickVpn(last.url)
              assert.equal(network.address, last.url)
              open(network.address)
              vm.runInContext(hidden, network)
              assert.equal(network.pickedUrl, '')
              assert.equal(view.curl.selectedUrl, last.url)
              view.curl.selectTarget(first.url) // cURL has its own independent target picker
              host.snapshot = intermediate; update()
              host.snapshot = s; update()
              view.goBack()
              assert.equal(network.address, expected.url)
              assert.equal(network.pickedUrl, expected === last ? last.url : '')
            }
            const withRows = rows => ({...s, network:{...s.network, bindings:rows}})
            roundTrip(withRows(bindings.filter(r => r !== bindings[1])), last)
            // Even reappearing before Back cannot undo a gap or a replacement.
            roundTrip(withRows(bindings.slice(0,-1)), first)
            roundTrip(withRows([...bindings.slice(0,-1), {...last, name:'wgNew'}]), first)
            roundTrip(withRows([...bindings.slice(0,-1), {...last, kind:'NetBird'}]), first)
            roundTrip({...s, generation:'fedcba0987654321'}, first)
            roundTrip({...s, generation:''}, first)
            roundTrip({...s, accessProfile:'local'}, first)
        """], cwd=PLUGIN, check=True)

    def test_active_tab_has_an_inset_non_interactive_accent(self):
        tabs = (PLUGIN / "AccessTabs.qml").read_text()
        indicator = re.search(r'component TabIndicator: Rectangle \{([^{}]+)\}', tabs)
        self.assertIsNotNone(indicator)
        for prop in ('visible: parent.selected', 'anchors.bottom: parent.bottom',
                     'anchors.bottomMargin:', 'height: 2', 'color: Commons.Color.accent'):
            self.assertIn(prop, indicator[1])
        for tab in ('Local', 'Vpn', 'Proxy'):
            button = tabs.split(f'objectName: "tab{tab}"')[1].split('}')[0]
            self.assertIn('TabIndicator {', button)

    def test_address_actions_share_a_size_independent_of_copy_feedback(self):
        settings = (PLUGIN / "NetworkSettings.qml").read_text()
        action = re.search(r'component AddressAction: Action \{([^{}]+)\}', settings)
        self.assertIsNotNone(action)
        for prop in ('Layout.preferredWidth:', 'Layout.preferredHeight:'):
            self.assertIn(prop, action[1])
        for key in ('accessCopy', 'accessCurl', 'copied'):
            self.assertIn(f'advanceWidth(settings.tr.t("{key}"))', settings)
        for key in ('accessCopy', 'accessCurl'):
            self.assertRegex(settings, rf'AddressAction \{{\s+(?:id: \w+\s+)?objectName: "{key}"')

    def test_url_field_can_grow_for_wrapped_text(self):
        settings = (PLUGIN / "NetworkSettings.qml").read_text()
        field = re.search(r'    Rectangle \{([^{}]*Caption \{[^{}]*"accessUrl"[^{}]*\})', settings)
        self.assertIsNotNone(field)
        for prop in ('Layout.fillWidth: true', 'Layout.minimumWidth: 0', 'radius: Style.cornerRadius',
                     'Qt.alpha(Commons.Color.popups.text,', 'urlText.implicitHeight', 'leftPadding:',
                     'rightPadding:', 'topPadding:', 'bottomPadding:', 'wrapMode: Text.WrapAnywhere'):
            self.assertIn(prop, field[1])

    def test_shared_tooltips_receive_no_markup(self):
        devices = (PLUGIN / "DeviceList.qml").read_text()
        for qml in (VIEW, devices):
            tips = re.findall(r'PanelToolTip \{[^{}]*?\n\s*text: (.*)', qml)
            self.assertTrue(tips)
            for text in tips:
                self.assertIn('plainTip(', text)
        self.assertIn('function plainTip(', VIEW)
        if shutil.which("node"):
            subprocess.run(["node", "-e", r"""
                const view = require('node:fs').readFileSync('ReactorView.qml', 'utf8')
                const tip = view.match(/function plainTip\(value\) \{[^}]+\}/)[0]
                const plain = require('node:vm').runInNewContext('(' + tip + ')')
                const assert = require('node:assert/strict')
                assert.doesNotMatch(plain('<img src="test">\n<b>GPU</b>'), /[<>]/)
                assert.equal(plain('GPU 1\nWorker'), 'GPU 1\nWorker')
            """], cwd=PLUGIN, check=True)

    def test_narrow_names_keep_search_and_model_actions_accessible(self):
        self.assertIn('readonly property bool compactColumns:', VIEW)
        self.assertIn('parent: view.compactColumns ? searchDock : heading.nameArea', VIEW)
        self.assertRegex(VIEW, r'(?s)id: settings.*view.compactColumns.*Accessible.name:')
