"""Explicit setup for an Omarchy marketplace checkout. No shell-start install hooks."""
import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import time

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO/'src'))
from reactor.paths import CHECKOUT, DATA, PLUGIN_ID, LEGACY_PLUGIN_ID

HOME = Path.home()
UNIT = 'omarchy-reactor-ai-router.service'
SERVICE = HOME/'.config/systemd/user'/UNIT
CLI = HOME/'.local/bin/reactorctl'


def unit_text():
    source = (REPO/'ops'/UNIT).read_text()
    base = '%h/Projects/omarchy-reactor-ai-router'
    return source.replace(base+'/.venv', '%h/.local/share/omarchy-reactor-ai-router/.venv').replace(
        base, '%h/.config/omarchy/plugins/'+PLUGIN_ID)


def first_config(mode, server, swap):
    if mode == 'omarchy':
        return dict(loader='omarchy', autoInstalled=True)
    paths = [shutil.which(item) for item in (server, swap)]
    if not all(paths):
        raise SystemExit('Native mode needs executable llama-server and llama-swap')
    return dict(loader='native', weights='~/.models', devices={}, autoDevices=True, models=[],
                server=str(Path(paths[0]).resolve()), swap=str(Path(paths[1]).resolve()))


def owned_dir(folder):
    folder.mkdir(exist_ok=True,parents=True,mode=0o700)
    if folder.is_symlink() or folder.stat().st_uid != os.getuid() or folder.stat().st_mode & 0o077:
        raise SystemExit('Expected a private directory: '+str(folder))


def write_once(path, value):
    if path.is_symlink():
        raise SystemExit('Refusing symlink: '+str(path))
    if path.exists():
        if not path.is_file():
            raise SystemExit('Expected a file: '+str(path))
        return
    with path.open('x') as out:
        os.fchmod(out.fileno(),0o600)
        out.write(value)


def prepare(data, config):
    owned_dir(data)
    private = data/'private'
    owned_dir(private)
    write_once(private/'config.json',json.dumps(config,indent=2)+'\n')
    for key in ('api.key','pair.key'):
        write_once(private/key,secrets.token_hex(32)+'\n')


def preflight():
    if REPO != CHECKOUT or os.getuid()==0:
        raise SystemExit('Run as the desktop user in the checkout created by omarchy plugin add')
    legacy = CHECKOUT.with_name(LEGACY_PLUGIN_ID)
    if legacy.exists() or legacy.is_symlink():
        raise SystemExit('Previous Reactor ID found. Follow the README migration instructions.')
    if CLI.is_symlink() and CLI.readlink()==REPO/'reactorctl':
        pass
    elif CLI.exists() or CLI.is_symlink():
        raise SystemExit('Existing reactorctl belongs to a different installation')
    if SERVICE.is_symlink() or (SERVICE.exists() and SERVICE.read_text()!=unit_text()):
        raise SystemExit('Existing service differs. Keep the existing installation.')
    for name in ('omarchy','omarchy-shell','pi','systemctl'):
        if not shutil.which(name):
            raise SystemExit('Missing required command: '+name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['check','install','remove'])
    parser.add_argument('--native',action='store_true', help='Use native GGUF engines on first install')
    parser.add_argument('--server',default='llama-server')
    parser.add_argument('--swap',default='llama-swap')
    args = parser.parse_args()
    os.umask(0o077)
    run = lambda *cmd: subprocess.run(cmd,check=True)
    if args.action=='remove':
        if REPO!=CHECKOUT or SERVICE.is_symlink() or not SERVICE.is_file() or SERVICE.read_text()!=unit_text():
            raise SystemExit('No matching marketplace service')
        run('systemctl','--user','disable','--now',UNIT)
        SERVICE.unlink()
        run('systemctl','--user','daemon-reload')
        icons = Path(os.getenv('XDG_DATA_HOME') or HOME/'.local/share')/'icons/hicolor/scalable/apps'
        for link,target in [(CLI,REPO/'reactorctl'),(icons/'org.omarchy.reactor.svg',REPO/'plugin/assets/reactor-logo-dark.svg'),
                            (icons/'org.omarchy.reactor-symbolic.svg',REPO/'plugin/assets/reactor-logo-symbolic.svg')]:
            if link.is_symlink() and link.readlink()==target:
                link.unlink()
        print('Service removed. Data retained. Follow README to restore Agents and remove the plugin.')
        return
    preflight()
    existing = DATA/'private/config.json'
    if existing.is_file():
        print('Keeping existing configuration. Loader flags only apply on first install.')
        config = {}
    else:
        config = first_config('native' if args.native else 'omarchy',args.server,args.swap)
    panel = [sys.executable,'-B',str(REPO/'ops/agents_panel.py')]
    if args.action=='install':
        from ops import agents_panel
        agents_panel.ensure_agents()
        if agents_panel.CLONE.exists():
            agents_panel.check_clone(agents_panel.CLONE,agents_panel.changes())
    run(*panel,'check')
    if args.action=='check':
        print('Compatible panel and paths. No changes made.')
        return
    prepare(DATA,config)
    env = DATA/'.venv'
    if env.is_symlink():
        raise SystemExit('Unexpected environment symlink')
    run(sys.executable,'-m','venv',str(env))
    run(str(env/'bin/python'),'-m','pip','install','-r',str(REPO/'requirements.txt'))
    CLI.parent.mkdir(parents=True,exist_ok=True)
    if not CLI.is_symlink():
        CLI.symlink_to(REPO/'reactorctl')
    SERVICE.parent.mkdir(parents=True,exist_ok=True)
    write_once(SERVICE,unit_text())
    run('systemctl','--user','daemon-reload')
    run('systemctl','--user','enable',UNIT)
    run('systemctl','--user','restart',UNIT)
    for _ in range(60):
        if subprocess.run([CLI,'status'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10).returncode==0:
            break
        time.sleep(.25)
    else:
        raise SystemExit('Service did not become ready. Check local ports and engine availability.')
    run(*panel,'install')


if __name__=='__main__':
    main()
