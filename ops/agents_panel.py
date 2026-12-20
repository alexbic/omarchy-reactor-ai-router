"""Install Reactor settings and both actions in the local Omarchy Agents panel."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from reactor.paths import PLUGIN_ID, LEGACY_PLUGIN_ID

PLUGINS = Path(os.environ.get('OMARCHY_PATH', '/usr/share/omarchy')) / 'shell/plugins'
STOCK = PLUGINS / 'agents'
USER = os.environ['USER']
CLONE_ID = USER + '.agents'
LOCAL = Path.home() / '.config/omarchy/plugins'
CLONE = LOCAL / CLONE_ID
SETTINGS = Path(__file__).resolve().parents[1] / 'plugin'
REACTOR = LOCAL / PLUGIN_ID
CTL = Path.home()/'.local/bin/reactorctl'
# Only the unmodified local 0.4 release may be replaced automatically.
LEGACY_WIDGET = '6d59d695b32dbb4951f00e3ece26685f4330ee2436f48716aeeeb88eb3b5bb18'


def once(text, old, new):
    if text.count(old) != 1:
        raise ValueError('Incompatible Omarchy Agents source: ' + old[:70])
    return text.replace(old, new)


# Recognize only the unmodified full-color icons from the previous installation.
LEGACY_MARKS = {'assets/reactor.svg': 'reactor-logo-dark.svg',
                'assets/reactor-light.svg': 'reactor-logo-light.svg'}


def provider_marks():
    """Use the same foreground pair and surface selection as Codex and Local AI."""
    symbol = (SETTINGS/'assets/reactor-logo-symbolic.svg').read_text()
    # The orbits span 320 units including their strokes. Keep a 4-unit inset
    # in the stock square slot so the drag target and text alignment stay intact.
    mark = once(symbol, 'viewBox="0 0 512 512"', 'viewBox="92 92 328 328"')
    return {'assets/reactor.svg': once(mark, 'currentColor', '#fff'),
            'assets/reactor-light.svg': once(mark, 'currentColor', '#111')}


def changes(with_settings=True, with_devices=True, with_logo=True):
    """Keep command selection in reactorctl. No commands come from usage JSON."""
    panel = (STOCK/'Panel.qml').read_text()
    # Omarchy's clone contains only the agents directory. Make its sibling
    # imports local and retain the local model catalog using the same files.
    panel = once(panel, '../panels/elsewhen/Model.js', 'Reorder.js')
    panel = once(panel, 'import "../panels/tailscale" as Tailscale\n', '')
    panel = once(panel, 'Tailscale.TailscaleIcon {', 'TailscaleIcon {')
    panel = once(panel, '  readonly property var localModelsService: bar && bar.shell ? bar.shell.firstPartyServiceFor("omarchy.local-models") : null',
                 '  readonly property PanelModels localModelsService: PanelModels {}')
    models = (PLUGINS/'local-models/Models.qml').read_text()
    # Leave startup refresh, launcher updates and notifications to the stock
    # background service. Only the panel handles its own interactive actions.
    for line in ('  Component.onCompleted: refreshLocal()', '      root.noteReadyModels(parsed.models)',
                 '      root.noteLaunchableModels(parsed.models)'):
        models = once(models, line+'\n', '')
    panel = once(panel, '  function launches(provider) {', '''  function isReactor(line) {
    return !!line && line.providerId === "reactor"
  }

  function launches(provider) {
    if (isReactor(provider)) return provider.ready === true''')
    panel = once(panel, '    if (!launches(line)) return', '''    if (!launches(line)) return
    if (isReactor(line)) {
      if (kind) return
      Util.execArgv(["omarchy-launch-tui", "--title=Pi · Reactor", "--app-id=org.omarchy.reactor",
                     Quickshell.env("HOME") + "/.local/bin/reactorctl", "pi"])
      root.close()
      return
    }''')
    panel = once(panel, 'else if (launches(providers[p]))',
                 'else if (launches(providers[p]) && !isReactor(providers[p]))')
    panel = once(panel, 'visible: root.launches(section.provider) && section.engaged',
                 'visible: !root.isReactor(section.provider) && root.launches(section.provider) && section.engaged')
    panel = once(panel, 'tooltipText: Commons.I18n.t("agents.launchHarness").arg(root.lineName(section.provider))',
                 '''tooltipText: Commons.I18n.t("agents.launchHarness").arg(root.isReactor(section.provider)
            ? "Pi · Reactor" : root.lineName(section.provider))''')
    if not with_logo:  # Recognize the previous clone, which forced the letter R.
        panel = once(panel, 'property var candidates: root.iconCandidatesForProvider(provider, root.surface)',
                     'property var candidates: root.isReactor(provider) ? [] : root.iconCandidatesForProvider(provider, root.surface)')
    panel = once(panel, '      text: button.text\n      color: root.foreground',
                 '      text: root.isReactor(mark.provider) ? "R" : button.text\n      color: root.foreground')
    if with_settings:
        panel = settings_action(panel)
        if with_devices:
            meter = '  component Meter: Item {'
            devices = Path(__file__).with_name('agents_devices.qml.inc').read_text()
            panel = once(panel, meter, devices + '\n' + meter)
            marker = "    // The machine a local model runs on when that isn't this one, then its"
            panel = once(panel, marker, '''    Loader {
      active: root.isReactor(section.provider)
      visible: active
      width: section.width
      sourceComponent: Component { ReactorDevices {} }
    }

''' + marker)
    # Use the stock provider icon resolver, including live light/dark surface changes.
    logos = provider_marks() if with_logo else {}
    return {**logos, 'Reorder.js': (PLUGINS/'panels/elsewhen/Model.js').read_text(),
            'TailscaleIcon.qml': (PLUGINS/'panels/tailscale/TailscaleIcon.qml').read_text(),
            'PanelModels.qml': models, 'Panel.qml': panel}


def settings_action(panel):
    # Keep the only entry to Reactor settings reachable. Enter still launches Pi.
    panel = once(panel, '  function removable(line) {', """  function removable(line) {
    if (isReactor(line)) return false""")
    panel = once(panel, '  function runLine(line, kind) {', """  function openReactorSettings() {
    root.close()
    Util.execArgv(["omarchy-shell", "shell", "summon", "%s", "{}"])
  }

  function runLine(line, kind) {""" % PLUGIN_ID)
    panel = once(panel, '        line.push({ kind: stop, index: p })', """        if (isReactor(providers[p])) line.push({ kind: "reactorSettings", index: p })
        line.push({ kind: stop, index: p })""")
    panel = once(panel, '"providerLaunch", "providerStar"', '"providerLaunch", "reactorSettings", "providerStar"')
    panel = once(panel, '    else if (target.kind === "providerLaunch")', """    else if (target.kind === "reactorSettings" && isReactor(providers[target.index])) openReactorSettings()
    else if (target.kind === "providerLaunch")""")
    marker = "          // The subscription's desktop app, when it's installed."
    return once(panel, marker, """        PanelActionButton {
          outlined: true
          anchors.verticalCenter: parent.verticalCenter
          visible: root.isReactor(section.provider)
          iconText: "󰒓"
          tooltipText: Commons.I18n.language === "ru" ? "Настройки Reactor" : "Reactor settings"
          foreground: root.foreground
          fontFamily: root.fontFamily
          hasCursor: root.hasKey("reactorSettings", section.providerIndex)
          onHovered: function(isHovered) { if (isHovered) root.hoverAt("reactorSettings", section.providerIndex) }
          onClicked: root.openReactorSettings()
        }

""" + marker)


def check_clone(directory, files):
    if directory.is_symlink() or directory.resolve() == STOCK.resolve():
        raise ValueError('Expected a local plugin directory')
    manifest = json.loads((directory/'manifest.json').read_text())
    if manifest['id'] != CLONE_ID or manifest['omarchy']['clonedFrom'] != 'omarchy.agents':
        raise ValueError('Expected an Omarchy Agents clone')
    for name, text in files.items():
        dst = directory/name
        if dst.parent.is_symlink() or dst.is_symlink():
            raise ValueError('Unexpected symlink ' + str(dst))
        if not dst.exists() or dst.read_text() == text:
            continue
        if (STOCK/name).exists() and dst.read_bytes() == (STOCK/name).read_bytes():
            continue
        if name in LEGACY_MARKS and dst.read_bytes() == (SETTINGS/'assets'/LEGACY_MARKS[name]).read_bytes():
            continue
        if name == 'Panel.qml':
            existing = dst.read_text().replace('"summon", "'+LEGACY_PLUGIN_ID+'"', '"summon", "'+PLUGIN_ID+'"')
            if existing == text or any(existing == changes(with_settings=settings, with_devices=devices, with_logo=False)[name]
                   for settings, devices in ((True, True), (True, False), (False, False))):
                continue
        raise ValueError('Local changes in ' + str(dst))


def install(directory, files):
    check_clone(directory, files)
    for name, text in files.items():
        dst = directory/name
        if not dst.exists() or dst.read_text() != text:
            dst.parent.mkdir(exist_ok=True)
            with tempfile.NamedTemporaryFile(mode='w',dir=directory,delete=False) as temp:
                temp.write(text)
            os.replace(temp.name,dst)
    subprocess.run(['omarchy','plugin','validate',str(directory)],check=True)


def ensure_agents():
    def available():
        return all((STOCK/name).is_file() for name in ('manifest.json', 'Panel.qml'))
    if available():
        return
    if PLUGINS.resolve() != Path('/usr/share/omarchy/shell/plugins'):
        raise SystemExit('Missing Agents in custom OMARCHY_PATH')
    # Agents ships in omarchy itself. A damaged install needs a reinstall,
    # so do not use --needed. Let pacman present the transaction to the user.
    subprocess.run(['sudo', 'pacman', '-S', 'omarchy'], check=True)
    if not available():
        raise SystemExit('This Omarchy release does not provide Agents')


def fingerprint(directory):
    digest = hashlib.sha256()
    for f in sorted(directory.rglob('*')):
        if f.is_symlink():
            raise ValueError('Unexpected symlink ' + str(f))
        if f.is_file():
            digest.update(str(f.relative_to(directory)).encode() + b'\0' + hashlib.sha256(f.read_bytes()).digest())
    return digest.hexdigest()


def run(*args):
    subprocess.run(args, check=True)


def stage_settings(stage):
    """Generate the flat standalone panel used by pre-marketplace installations."""
    manifest = json.loads((SETTINGS.parent/'manifest.json').read_text())
    if manifest['id'] != PLUGIN_ID or manifest['entryPoints'] != {'panel':'plugin/Panel.qml'}:
        raise ValueError('Unexpected Reactor manifest')
    manifest['entryPoints']['panel'] = 'Panel.qml'
    shutil.copytree(SETTINGS, stage)
    (stage/'manifest.json').write_text(json.dumps(manifest, indent=2)+'\n')


def install_settings():
    if SETTINGS.parent == REACTOR:
        # The marketplace owns this checkout. Never replace it with a flat copy.
        return False
    LOCAL.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=LOCAL.parent) as tmp:
        stage = Path(tmp)/PLUGIN_ID
        stage_settings(stage)
        return replace_settings(stage)


def replace_settings(stage):
    state = Path(os.getenv('XDG_STATE_HOME') or Path.home()/'.local/state') / 'omarchy-reactor-ai-router'
    state.mkdir(parents=True, exist_ok=True)
    checksum = state/'panel.sha256'
    expected = fingerprint(stage)
    if checksum.is_symlink() or REACTOR.is_symlink():
        raise ValueError('Unexpected symlink ' + str(REACTOR))
    legacy = LOCAL/LEGACY_PLUGIN_ID
    if legacy.is_symlink():
        raise ValueError('Unexpected symlink ' + str(legacy))
    if legacy.exists() and REACTOR.exists():
        raise ValueError('Both Reactor plugin IDs are installed. Check the migration guide.')
    installed = legacy if legacy.exists() else REACTOR
    if installed.exists():
        current = fingerprint(installed)
        if installed == REACTOR and current == expected:
            if not checksum.exists() or checksum.read_text().strip() != current:
                checksum.write_text(current + '\n')
            return False
        if current != LEGACY_WIDGET and (not checksum.is_file() or checksum.read_text().strip() != current):
            raise ValueError('Local changes in ' + str(installed))
    previous = None
    if installed.exists():
        if installed == legacy or current == LEGACY_WIDGET:
            run('omarchy', 'plugin', 'disable', installed.name)
        previous = Path(tempfile.mkdtemp(prefix='reactor-backup-', dir=LOCAL.parent))/installed.name
        installed.rename(previous)
        print('Previous widget saved in', previous)
    try:
        stage.rename(REACTOR)
    except OSError:
        if previous:
            previous.rename(installed)
        raise
    checksum.write_text(expected + '\n')
    return True


def wait_for(*args, matches):
    for _ in range(60):
        result = subprocess.run(args, capture_output=True, text=True, timeout=5)
        if result.returncode == 0 and matches(result.stdout.strip()):
            return
        time.sleep(0.2)
    raise RuntimeError('Omarchy did not confirm ' + ' '.join(args))


def install_icons():
    """Use the Pi window app ID for dock lookup, without adding another launcher."""
    data = Path(os.environ.get('XDG_DATA_HOME') or Path.home()/'.local/share')
    theme = data/'icons/hicolor'
    apps = theme/'scalable/apps'
    apps.mkdir(parents=True, exist_ok=True)
    changed = False
    for suffix, variant in (('', 'dark'), ('-symbolic', 'symbolic')):
        icon = apps/f'org.omarchy.reactor{suffix}.svg'
        panel = SETTINGS if SETTINGS.parent == REACTOR else REACTOR
        source = panel/'assets'/f'reactor-logo-{variant}.svg'
        if icon.is_symlink() and icon.readlink() == source:
            continue
        if icon.is_symlink() and icon.readlink() == LOCAL/LEGACY_PLUGIN_ID/'assets'/source.name:
            icon.unlink()
        if icon.is_symlink() or icon.exists():
            raise ValueError('Local changes in ' + str(icon))
        icon.symlink_to(source)
        changed = True
    if changed and shutil.which('gtk-update-icon-cache'):
        run('gtk-update-icon-cache', '-f', '-t', str(theme))
    return changed


def deploy(files):
    if not CTL.is_file() or not shutil.which('pi'):
        raise SystemExit('Install reactorctl and Pi first')
    if not json.loads(subprocess.check_output([CTL, 'status'])).get('agentsPublished'):
        raise SystemExit('Reactor could not publish its Agents record')
    fresh = not CLONE.exists()
    if not fresh:
        check_clone(CLONE, files)
    changed = fresh or any(not (CLONE/k).exists() or (CLONE/k).read_text() != v for k,v in files.items())
    if subprocess.run(['omarchy-hyprland-session-locked']).returncode != 1:
        raise SystemExit('Install in an unlocked Omarchy session')
    changed = install_settings() or changed
    changed = install_icons() or changed
    run('omarchy-shell', 'shell', 'rescanPlugins')
    wait_for('omarchy', 'plugin', 'list', '--json',
             matches=lambda data: any(p['id'] == PLUGIN_ID and p['kinds'] == ['panel'] for p in json.loads(data)))
    run('omarchy', 'plugin', 'enable', PLUGIN_ID)
    if fresh:
        run('omarchy', 'plugin', 'clone', 'omarchy.agents')
    try:
        install(CLONE, files)
        # Enabling a clone replaces the existing entry in place or creates
        # one in the default section if the original widget was disabled.
        if not fresh:
            run('omarchy', 'plugin', 'enable', CLONE_ID)
        if changed:
            run('omarchy', 'restart', 'shell')
        wait_for('omarchy-shell', 'omarchy.agents', 'showAgent', 'reactor', 'true',
                 matches=lambda reply: reply == 'ok')
    except Exception:
        if fresh:
            subprocess.run(['omarchy', 'plugin', 'disable', CLONE_ID], check=False)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['check','install'])
    action = parser.parse_args().action
    if action == 'install':
        ensure_agents()
    files = changes()
    with tempfile.TemporaryDirectory() as work:
        if SETTINGS.parent == REACTOR:
            run('omarchy', 'plugin', 'validate', str(REACTOR))
        else:
            flat = Path(work)/PLUGIN_ID
            stage_settings(flat)
            run('omarchy', 'plugin', 'validate', str(flat))
        stage = Path(work)/CLONE_ID
        shutil.copytree(STOCK,stage)
        manifest = json.loads((stage/'manifest.json').read_text())
        manifest.update(id=CLONE_ID,omarchy={'clonedFrom':'omarchy.agents'})
        (stage/'manifest.json').write_text(json.dumps(manifest))
        install(stage,files)
    if action == 'install':
        deploy(files)


if __name__=='__main__':
    main()
