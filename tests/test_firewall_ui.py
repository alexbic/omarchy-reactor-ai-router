"""Offscreen Quickshell, synthetic snapshots and a private, scripted reactorctl."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


PLUGIN = Path(__file__).resolve().parents[1] / "plugin"
GEN = "0123456789abcdef"
INFO = ["firewall-info", "vpn:wg0:10.42.0.7", "--generation", GEN]
ALLOW = ["firewall-allow", *INFO[1:], "--subnet", "10.42.0.0/24", "--port", "19032"]
CHECK = ["firewall-check", *ALLOW[1:]]


def reply(state, subnet="10.42.0.0/24", port=19032):
    return json.dumps(dict(state=state, subnet=subnet, port=port))


# Only the shell's theme, button base and translation loader are stand-ins. Exercise
# the real ReactorButton, State.js, layouts, Process and stdout/exit ordering.
SHELL = '''
import QtQuick
import Quickshell
import Quickshell.Io

FloatingWindow {
  implicitWidth: 280; implicitHeight: 230; visible: true
  Item {
  id: panel
  anchors.fill: parent
  property bool connected: true
  property bool opened: true
  property bool pending: false
  property var tr: QtObject {
    property var messages: (MESSAGES)
    function t(key) {
      if (messages) return messages[key] || ("MISSING_" + key)
      return key.startsWith("ufwConfirm") && key !== "ufwConfirm" ? key + " %1 %2 %3 Polkit" : key
    }
  }
  property var vpn: ({name:"wg0",ip:"10.42.0.7",kind:"WireGuard",url:"http://10.42.0.7:19032/v1"})
  function status(v, gen="0123456789abcdef") {
    return {accessProfile:"network",generation:gen,network:{mode:"vpn",active:true,port:19032,
      interface:v.name,bind:v.ip,url:v.url,suffix:"abcdef",bindings:[v]}}
  }
  property var snapshot: status(vpn)
  FileView {
    id: calls
    path: "/case/calls"; watchChanges: true; preload: true
    onFileChanged: reload()
  }
  function started(n) { return calls.text().trim().split("\\n").filter(Boolean).length >= n }
  property var ui: loader.item
  Loader {
    id: loader; width: parent.width
    sourceComponent: FirewallSettings { host: panel; row: panel.vpn }
  }
  function find(name, item=ui) {
    if (item.objectName === name) return item
    for (const child of item.children) {
      const result = find(name, child)
      if (result) return result
    }
    return null
  }
  function shown(name) { const b = find(name); return b && b.visible && b.enabled }
  function click(name) { check(shown(name), name); find(name).clicked() }
  function displays(text, item=ui) {
    if (!item.visible) return false
    if (item.text && item.text.includes(text)) return true
    return Array.from(item.children).some(child => displays(text, child))
  }
  function check(ok, why) { if (!ok) throw Error(why) }
  function fits(item=ui) {
    if (!item.visible) return
    check(ui.width <= panel.width && ui.height <= panel.height, "panel overflow")
    if (item.text) {
      const pos = item.mapToItem(ui, 0, 0)
      check(pos.x >= 0 && pos.x + item.width <= ui.width && pos.y + item.height <= panel.height,
            "overflow: " + item.text)
      check(!item.text.includes("MISSING_") && !item.truncated, item.text)
      if (item.textFormat !== undefined)
        check(item.textFormat === Text.PlainText && item.contentWidth <= item.width + 1 &&
              item.contentHeight <= item.height + 1, "unsafe or clipped")
      else check(item.width >= item.implicitWidth, "short button: " + item.text)
    }
    for (const child of item.children) fits(child)
  }
  property var steps: [STEPS]
  property int step: 0
  Timer {
    interval: 20; repeat: true; running: true
    onTriggered: {
      try {
        if (panel.steps[panel.step]() === false) return
        if (++panel.step < panel.steps.length) return
        console.log("UFW_PASS")
      } catch (e) { console.error("UFW_FAIL", panel.step, e) }
      Qt.quit()
    }
  }
  Timer {
    interval: 5000; running: true
    onTriggered: { console.error("UFW_TIMEOUT", panel.step); Qt.quit() }
  }
  }
}
'''


@unittest.skipUnless(shutil.which("qs") and shutil.which("bwrap"), "requires Quickshell and bubblewrap")
class FirewallUI(unittest.TestCase):
    def run_ui(self, steps, replies, *, expect_aborted=False, lang=None):
        self.assertTrue((PLUGIN / "FirewallSettings.qml").is_file(), "missing FirewallSettings.qml")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "calls").touch()
            for name in ("FirewallSettings.qml", "ReactorButton.qml", "State.js"):
                shutil.copyfile(PLUGIN / name, root / name)
            (root / "Commons").mkdir()
            (root / "Ui").mkdir()
            (root / "Commons/Style.qml").write_text('''pragma Singleton
import QtQuick
QtObject {
  function space(x) { return x }
  property var font: ({family:"sans-serif",caption:12,body:14})
}''')
            (root / "Commons/Color.qml").write_text('''pragma Singleton
import QtQuick
QtObject { property var popups: ({text:"white"}) }''')
            (root / "Ui/Button.qml").write_text('''import QtQuick
Item {
  property bool focusable; property bool bordered; property int fontSize
  property string text; property string tooltipText; signal clicked()
  implicitWidth: text.length * 7 + 10; implicitHeight: 24
}''')
            messages = (PLUGIN / "i18n" / f"{lang}.json").read_text() if lang else "null"
            (root / "shell.qml").write_text(SHELL.replace("MESSAGES", messages).replace("STEPS", steps))
            client = root / ".local/bin/reactorctl"
            client.parent.mkdir(parents=True)
            client.write_text('''#!/usr/bin/python -B
import json, sys, time
from pathlib import Path
log = Path('/case/calls')
i = len(log.read_text().splitlines())
with log.open('a') as f:
    print(json.dumps(sys.argv[1:]), file=f)
text, code, delay = ''' + repr(replies) + '''[i]
time.sleep(delay)
if sys.argv[1] != 'firewall-info':
    Path('/case/change-finished').touch()
print(text)
sys.exit(code)
''')
            if replies is None:
                client.unlink()
            else:
                client.chmod(0o700)
            result = subprocess.run([
                "bwrap", "--unshare-all", "--die-with-parent", "--new-session",
                "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib64",
                "--symlink", "usr/lib", "/lib", "--ro-bind", "/etc/fonts", "/etc/fonts",
                "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
                "--bind", tmp, "/case", "--chdir", "/case", "--", "qs", "--no-color", "-p", "/case/shell.qml",
            ], env={"HOME": "/case", "PATH": "/usr/bin", "XDG_RUNTIME_DIR": "/case", "LANG": "C.UTF-8",
                    "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertIn("UFW_PASS", result.stdout)
            logs = result.stdout.replace("WARN: This plugin does not support setting window masks", "")
            if replies is None:
                logs = logs.replace("WARN: Process failed to start, likely because the binary could not be found.", "")
            self.assertNotRegex(logs, r"UFW_FAIL|ERROR|WARN")
            if expect_aborted:
                self.assertFalse((root / "change-finished").exists(), "orphaned client")
            return [json.loads(line) for line in (root / "calls").read_text().splitlines()]

    def test_read_once_on_open_not_on_routine_snapshot(self):
        calls = self.run_ui('''
          () => { if (!displays("ufwMissing")) return false; panel.snapshot = status(vpn) },
          () => { check(displays("ufwTitle") && shown("ufwAction") && displays("ufwAllow"), "allow") }
        ''', [(reply("missing"), 0, 0)])
        self.assertEqual(calls, [INFO])

    def test_check_is_explicit_scoped_and_distinct_from_saved_info(self):
        for lang, label, saved, present, absent in (
            ("ru", "Проверить обе стороны", "Ядро не проверялось", "есть в ядре и в файле", "нет ни в ядре, ни в файле"),
            ("en", "Check both", "Kernel not checked", "in the kernel and the file", "neither the kernel nor the file"),
        ):
            with self.subTest(lang=lang):
                calls = self.run_ui('''
                  () => {
                    if (!shown("ufwAction")) return false
                    check(shown("ufwCheck") && displays("LABEL") && displays("SAVED"), "saved only")
                  },
                  () => { fits(); click("ufwCheck") },
                  () => {
                    fits()
                    for (const s of ["10.42.0.0/24", "wg0", "10.42.0.7:19032", "TCP", "Polkit"])
                      check(displays(s), s)
                    click("ufwCancel"); find("ufwConfirm").clicked()
                    panel.opened = false; panel.opened = true
                  },
                  () => {
                    if (!shown("ufwCheck")) return false
                    check(displays("SAVED"), "auto read must not claim live")
                    click("ufwCheck"); find("ufwAction").clicked(); find("ufwRefresh").clicked()
                    click("ufwConfirm"); find("ufwConfirm").clicked()
                    check(!shown("ufwCheck") && !shown("ufwAction"), "duplicate")
                  },
                  () => {
                    if (!shown("ufwCheck")) return false
                    check(displays("PRESENT") && !displays("SAVED"), "checked present")
                    click("ufwCheck"); click("ufwConfirm")
                  },
                  () => {
                    if (!shown("ufwCheck")) return false
                    check(displays("ABSENT") && !displays("SAVED"), "checked absent")
                  }
                '''.replace("LABEL", label).replace("SAVED", saved).replace("PRESENT", present).replace("ABSENT", absent),
                    [(reply(s), 0, 0) for s in ("missing", "configured", "configured", "missing")], lang=lang)
                self.assertEqual(calls, [INFO, INFO, CHECK, CHECK])

    def test_partial_change_and_check_offer_only_the_matching_file_repair(self):
        for lang, add, remove, live, saved, file_only in (
            ("ru", "Завершить добавление", "Завершить удаление", "может действовать",
             "может вернуться при перезагрузке", "только файл UFW"),
            ("en", "Finish adding", "Finish removing", "may still allow traffic",
             "may return on reboot", "only the UFW file"),
        ):
            for verb, initial, partial, result, label, consequence in (
                ("allow", "missing", "live-only", "configured", add, live),
                ("remove", "configured", "saved-only", "missing", remove, saved),
            ):
                with self.subTest(lang=lang, verb=verb):
                    calls = self.run_ui('''
                      () => {
                        if (!shown("ufwAction")) return false
                        click("ufwAction"); click("ufwConfirm")
                      },
                      () => {
                        if (!shown("ufwRefresh")) return false
                        check(displays("CONSEQUENCE") && displays("LABEL"), "partial change")
                        panel.snapshot = status(vpn)
                      },
                      () => {
                        fits(); click("ufwAction"); click("ufwCancel")
                        click("ufwCheck"); click("ufwConfirm")
                      },
                      () => {
                        if (!shown("ufwRefresh")) return false
                        check(displays("CONSEQUENCE") && displays("LABEL"), "partial check")
                        click("ufwAction")
                      },
                      () => {
                        fits()
                        for (const s of ["10.42.0.0/24", "wg0", "10.42.0.7:19032", "TCP", "Polkit", "FILE_ONLY"])
                          check(displays(s), s)
                        click("ufwConfirm"); find("ufwConfirm").clicked(); find("ufwCheck").clicked()
                      },
                      () => {
                        if (!shown("ufwRefresh")) return false
                        check(shown("ufwAction") && !displays("LABEL") && !displays("CONSEQUENCE"), "repair")
                      }
                    '''.replace("CONSEQUENCE", consequence).replace("LABEL", label).replace("FILE_ONLY", file_only),
                        [(reply(initial), 0, 0), (reply(partial), 1, 0), (reply(partial), 1, 0),
                         (reply(result), 0, 0)], lang=lang)
                    self.assertEqual(calls, [INFO, [f"firewall-{verb}", *ALLOW[1:]], CHECK,
                                             [f"firewall-reconcile-{verb}", *ALLOW[1:]]])

    def test_failed_changes_do_not_report_success_or_enable_blind_retries(self):
        for lang, present, absent, unknown, durability in (
            ("ru", "есть в ядре и в файле", "нет ни в ядре, ни в файле", "Состояние неизвестно", "не подтверждено"),
            ("en", "in the kernel and the file", "neither the kernel nor the file", "State unknown", "not confirmed"),
        ):
            for state, expected in (("both-present", present), ("both-absent", absent), ("uncertain", unknown),
                                    (None, unknown)):
                with self.subTest(lang=lang, state=state):
                    remove = state == "both-absent"
                    calls = self.run_ui('''
                      () => {
                        if (!shown("ufwAction")) return false
                        click("ufwAction"); click("ufwConfirm")
                      },
                      () => {
                        if (!shown("ufwRefresh")) return false
                        check(displays("EXPECTED") && displays("WARNING"), "failure details")
                        check(!shown("ufwAction") && shown("ufwCheck"), "check only")
                        find("ufwAction").clicked(); find("ufwConfirm").clicked()
                        panel.snapshot = status(vpn)
                      },
                      () => { fits(); click("ufwCheck"); click("ufwConfirm") },
                      () => {
                        if (!shown("ufwRefresh")) return false
                        check(!shown("ufwAction") && shown("ufwCheck"), "cancelled check")
                      }
                    '''.replace("EXPECTED", expected).replace("WARNING", unknown if expected == unknown else durability),
                        [(reply("configured" if remove else "missing"), 0, 0), (reply(state) if state else "", 1, 0),
                         (reply("cancelled"), 1, 0)], lang=lang)
                    self.assertEqual(calls, [INFO, ["firewall-remove", *ALLOW[1:]] if remove else ALLOW, CHECK])

    def test_repair_refusal_or_untrusted_result_only_allows_another_check(self):
        errors = [(reply("conflict"), 1, "ufwConflict"), (reply("cancelled"), 1, "ufwCancelled"),
                  (reply("failed"), 1, "ufwFailed"), (reply("unavailable", "", 0), 1, "ufwUnavailable"),
                  (reply("live-only", "10.42.0.0/25"), 1, "ufwUncertain"),
                  (reply("saved-only", port=19031), 1, "ufwUncertain"),
                  (reply("saved-only"), 0, "ufwUncertain"), (reply("configured"), 1, "ufwUncertain"),
                  (reply("live-only")[:-1] + ', "extra": "<img>"}', 1, "ufwUncertain"),
                  (reply("missing")[:-1] + ', "state": "live-only"}', 1, "ufwUncertain"),
                  ("", 0, "ufwUncertain")]
        steps = ['''() => {
          if (!shown("ufwRefresh")) return false
          check(!shown("ufwAction"), "conflict")
          click("ufwCheck"); click("ufwConfirm")
        }''', '''() => {
          if (!shown("ufwRefresh")) return false
          click("ufwAction"); click("ufwConfirm")
        }''']
        for _, _, label in errors:
            steps.append('''() => {
              if (!shown("ufwRefresh")) return false
              check(displays("LABEL") && !displays("<img") && !shown("ufwAction"), "expected LABEL")
              click("ufwCheck"); click("ufwConfirm")
            }'''.replace("LABEL", label))
        steps.append('() => displays("ufwCheckedPresent") && shown("ufwAction")')
        replies = [(reply("conflict"), 1, 0), (reply("live-only"), 1, 0),
                   *((value, code, 0) for value, code, _ in errors), (reply("configured"), 0, 0)]
        calls = self.run_ui(",".join(steps), replies)
        self.assertEqual(calls, [INFO, CHECK, ["firewall-reconcile-allow", *ALLOW[1:]], *([CHECK] * len(errors))])

    def test_explicit_confirmation_only_then_fresh_info(self):
        calls = self.run_ui('''
          () => {
            if (!shown("ufwAction")) return false
            check(!shown("ufwConfirm"), "premature confirm")
            click("ufwAction")
            check(displays("ufwConfirmAllow 10.42.0.0/24 wg0 10.42.0.7:19032 Polkit"), "scope")
            click("ufwCancel")
            find("ufwConfirm").clicked()
            check(!shown("ufwConfirm"), "cancel")
          },
          () => {
            click("ufwAction"); click("ufwConfirm"); find("ufwConfirm").clicked()
            check(!shown("ufwAction") && !shown("ufwRefresh") && !shown("ufwConfirm"), "busy")
            check(displays("ufwApplying"), "change in progress is not a check")
          },
          () => {
            if (!displays("ufwConfigured")) return false
            check(displays("ufwRemove"), "remove")
            click("ufwAction")
            check(displays("ufwConfirmRemove 10.42.0.0/25 wg0 10.42.0.7:19032 Polkit"), "scope")
            click("ufwConfirm")
          },
          () => displays("ufwMissing") && shown("ufwAction")
        ''', [(reply("missing"), 0, 0), (reply("configured"), 0, 0),
              (reply("configured", "10.42.0.0/25"), 0, 0), (reply("missing", "10.42.0.0/25"), 0, 0),
              (reply("missing", "10.42.0.0/25"), 0, 0)])
        remove = ["firewall-remove", *INFO[1:], "--subnet", "10.42.0.0/25", "--port", "19032"]
        self.assertEqual(calls, [INFO, ALLOW, INFO, remove, INFO])

    def test_failed_or_untrusted_output_cannot_authorize(self):
        invalid = ["", "null", "not json", reply("unknown"), reply("missing", port="19032"),
                   reply("missing", port=19031), reply("configured", "<img src='x'>"),
                   reply("missing", "10.42.0.7/24"), reply("missing", "10.42.1.0/24"),
                   reply("configured", "0.0.0.0/0"), reply("missing", "10.42.0.0/33"),
                   reply("missing") + " " * 4096]
        errors = [(reply("missing"), 1, 0), (reply("live-only"), 1, 0), (reply("saved-only"), 1, 0),
                  *((value, 0, 0) for value in invalid)]
        replies = [(reply("configured"), 0, 0), *errors, (reply("conflict"), 1, 0),
                   (reply("unavailable", "", 0), 1, 0), (reply("cancelled"), 1, 0),
                   (reply("failed"), 1, 0), (reply("missing"), 0, 0)]
        expected = ["ufwFailed"] * len(errors) + ["ufwConflict", "ufwUnavailable", "ufwCancelled", "ufwFailed"]
        steps = ['() => { if (!shown("ufwAction")) return false; click("ufwRefresh") }']
        for label in expected:
            steps.append('''() => {
                check(!shown("ufwAction"), "unexpected permission")
                if (displays("ufwChecking")) return false
                check(displays("LABEL") && !displays("<img"), "expected LABEL")
                find("ufwAction").clicked(); find("ufwConfirm").clicked()
                click("ufwRefresh"); find("ufwRefresh").clicked()
            }'''.replace("LABEL", label))
        steps.append('() => displays("ufwMissing") && shown("ufwAction")')
        self.assertEqual(self.run_ui(",".join(steps), replies), [INFO] * len(replies))

    def test_close_reopen_during_read_cannot_restore_old_result(self):
        calls = self.run_ui('''
          () => {
            if (!started(1)) return false
            panel.opened = false; panel.opened = true
            check(!shown("ufwAction"), "no inherited permission")
          },
          () => {
            check(!displays("ufwConfigured"), "stale read")
            return displays("ufwMissing") && shown("ufwAction")
          }
        ''', [(reply("configured"), 0, 0.25), (reply("missing"), 0, 0)])
        self.assertEqual(calls, [INFO, INFO])

    def test_missing_client_fails_closed_and_releases_refresh(self):
        calls = self.run_ui('''
          () => {
            if (displays("ufwChecking")) return false
            check(displays("ufwFailed") && !shown("ufwAction") && shown("ufwRefresh"), "start failure")
          }
        ''', None)
        self.assertEqual(calls, [])

    def test_only_visible_current_network_ipv4_and_no_stale_confirmation(self):
        calls = self.run_ui('''
          () => {
            if (!shown("ufwAction")) return false
            click("ufwAction"); loader.visible = false; find("ufwConfirm").clicked()
          },
          () => { panel.opened = false; loader.visible = true },
          () => { panel.connected = false; panel.opened = true },
          () => { panel.snapshot = {accessProfile:"local"}; panel.connected = true },
          () => { panel.snapshot = status(vpn, "invalid") },
          () => { const s = status(vpn); s.network.active = false; panel.snapshot = s },
          () => { ui.row = null; panel.snapshot = status(vpn) },
          () => { ui.row = Object.assign({}, vpn, {kind:"ZeroTier"}) },
          () => { ui.row = Object.assign({}, vpn, {url:"http://10.42.0.7:19031/v1"}) },
          () => {
            ui.row = {name:"wg0",ip:"fd00::7",kind:"WireGuard",url:"http://[fd00::7]:19032/v1"}
            panel.snapshot = status(ui.row)
          },
          () => { check(!ui.visible, "IPv6"); ui.row = vpn; panel.snapshot = status(vpn) },
          () => {
            check(!shown("ufwConfirm"), "hide did not invalidate confirmation")
            if (!shown("ufwAction")) return false
            click("ufwAction"); panel.snapshot = status(vpn, "fedcba9876543210")
            find("ufwConfirm").clicked()
          },
          () => {
            check(!shown("ufwConfirm"), "generation")
            if (!shown("ufwAction")) return false
            click("ufwAction")
            ui.row = Object.assign({}, vpn, {ip:"10.42.0.8",url:"http://10.42.0.8:19032/v1"})
            const s = status(vpn, "fedcba9876543210"); s.network.bindings.push(ui.row); panel.snapshot = s
            find("ufwConfirm").clicked()
          },
          () => {
            check(!shown("ufwConfirm"), "address")
            if (!shown("ufwAction")) return false
            click("ufwAction"); check(displays("10.42.0.8:19032"), "non-primary address")
            panel.connected = false; find("ufwConfirm").clicked()
          }
        ''', [(reply("missing"), 0, 0)] * 4)
        changed = [*INFO[:-1], "fedcba9876543210"]
        self.assertEqual(calls, [INFO, INFO, changed, [INFO[0], "vpn:wg0:10.42.0.8", *changed[2:]]])

    def test_late_change_result_and_destroyed_view_do_not_trigger_writes(self):
        calls = self.run_ui('''
          () => {
            if (!shown("ufwAction")) return false
            click("ufwAction"); click("ufwConfirm")
          },
          () => {
            if (!started(2)) return false
            panel.snapshot = status(vpn, "fedcba9876543210")
          },
          () => {
            check(!displays("ufwCancelled"), "late result")
            if (!started(3)) return false
            loader.active = false
          },
          () => { loader.active = true },
          () => displays("ufwConfigured") && shown("ufwAction")
        ''', [(reply("missing"), 0, 0), (reply("cancelled"), 1, 0.15),
              (reply("missing"), 0, 0.3), (reply("configured"), 0, 0)])
        changed = [*INFO[:-1], "fedcba9876543210"]
        self.assertEqual(calls, [INFO, ALLOW, changed, changed])

    def test_disconnect_and_refresh_cannot_turn_a_lost_change_into_a_retry(self):
        calls = self.run_ui('''
          () => {
            if (!shown("ufwAction")) return false
            click("ufwAction"); click("ufwConfirm")
          },
          () => {
            if (!started(2)) return false
            panel.connected = false; panel.connected = true
          },
          () => {
            if (!shown("ufwRefresh")) return false
            check(displays("ufwUncertain") && !shown("ufwAction"), "lost change")
            click("ufwRefresh")
          },
          () => {
            if (!shown("ufwRefresh")) return false
            check(!shown("ufwAction") && displays("ufwUncertain"), "file read is not a check")
            click("ufwCheck"); click("ufwConfirm")
          },
          () => {
            if (!shown("ufwRefresh")) return false
            check(displays("ufwLiveOnly"), "not reconciled")
            click("ufwAction"); panel.pending = true; panel.pending = false
            find("ufwConfirm").clicked()
            check(!shown("ufwConfirm"), "stale confirmation")
            click("ufwCheck"); click("ufwConfirm")
          },
          () => {
            if (!started(6)) return false
            panel.opened = false; panel.opened = true
          },
          () => {
            if (!shown("ufwRefresh")) return false
            check(!shown("ufwAction") && !displays("ufwSavedOnly"), "stale check")
            click("ufwCheck"); click("ufwConfirm")
          },
          () => displays("ufwCheckedAbsent") && shown("ufwAction")
        ''', [(reply("missing"), 0, 0), (reply("configured"), 0, 0.15), (reply("missing"), 0, 0),
              (reply("missing"), 0, 0), (reply("live-only"), 1, 0), (reply("saved-only"), 1, 0.15),
              (reply("missing"), 0, 0), (reply("missing"), 0, 0)])
        self.assertEqual(calls, [INFO, ALLOW, INFO, INFO, CHECK, CHECK, INFO, CHECK])

    def test_destroy_during_change_does_not_leave_client_running(self):
        calls = self.run_ui('''
          () => {
            if (!shown("ufwAction")) return false
            click("ufwAction"); click("ufwConfirm")
          },
          () => { if (!started(2)) return false; loader.active = false },
          () => { loader.active = true },
          () => {
            if (!shown("ufwRefresh")) return false
            check(displays("ufwMissing") && displays("ufwUncertain"), "saved only after interruption")
            check(!shown("ufwAction") && shown("ufwCheck"), "check before retry")
          }
        ''', [(reply("missing"), 0, 0), (reply("configured"), 0, 0.3),
              (reply("missing"), 0, 0.5)], expect_aborted=True)
        self.assertEqual(calls, [INFO, ALLOW, INFO])
