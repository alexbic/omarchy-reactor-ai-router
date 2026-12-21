"""Explicit setup for an Omarchy marketplace checkout. No shell-start install hooks."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import secrets
import shutil
import stat
import subprocess
import sys
import time

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO/'src'))
from ops import helper_setup
from reactor.access import read_profile, write_profile
from reactor.paths import CHECKOUT, DATA, PLUGIN_ID, LEGACY_PLUGIN_ID

HOME = Path.home()
UNIT = 'omarchy-reactor-ai-router.service'
SERVICE = HOME/'.config/systemd/user'/UNIT
CLI = HOME/'.local/bin/reactorctl'
HELPER_RECOVERY = ('Network Helper may remain installed. Run python3 -B ops/marketplace.py '
                   'with install --network to finish, install --local to clean up the Helper, '
                   'or remove to uninstall.')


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


def check_dir(folder):
    info = folder.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise SystemExit('Expected a private directory: '+str(folder))


def owned_dir(folder):
    folder.mkdir(exist_ok=True, parents=True, mode=0o700)
    check_dir(folder)


def check_private(private):
    try:
        check_dir(DATA)
        check_dir(private)
    except FileNotFoundError:
        return False
    return True


def current_profile(private):
    if not check_private(private):
        return 'local'
    try:
        check_file(private/'network.json')
        return read_profile(private)
    except (ValueError, OSError):
        raise SystemExit('Unsafe or invalid access profile') from None


def revoke_grant(private):
    # Stopping the service may itself issue a one-use restart grant.
    grant = private/'network.json'
    if check_private(private) and check_file(grant):
        try:
            grant.unlink()
        except OSError:
            raise SystemExit('Cannot revoke network restart permission') from None
        if check_file(grant):
            raise SystemExit('Network restart permission reappeared during setup')


def verify_profile(private, expected, updating_network=False):
    if current_profile(private) != expected:
        raise SystemExit('Access profile changed during setup')
    if not updating_network and check_file(private/'network.json'):
        raise SystemExit('Network restart permission reappeared during setup')


def publish_profile(private, previous, profile, *, removing=False, updating_network=False):
    # Recheck the private paths after authorization, before publishing the choice.
    verify_profile(private, previous, updating_network)
    if updating_network or (removing and previous == 'local'):
        return
    if not check_private(private):
        raise SystemExit('Missing private directory')
    try:
        write_profile(private, profile, expected_previous=previous)
    except (ValueError, OSError):
        raise SystemExit('Cannot save access profile') from None


def select_local(private, previous, *, removing=False, helper_only=False):
    verify_profile(private, previous)
    # Authorization may have succeeded before an earlier marker write failed.
    if helper_only or previous == 'network' or helper_setup.managed(REPO):
        helper_setup.remove(REPO)
    publish_profile(private, previous, 'local', removing=removing)


def check_file(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
        raise SystemExit('Expected an owned file: '+str(path))
    return True


def write_new(path, value):
    with path.open('x') as out:
        os.fchmod(out.fileno(),0o600)
        out.write(value)


def write_once(path, value):
    if not check_file(path):
        write_new(path, value)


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
    if not shutil.which('systemctl'):
        raise SystemExit('Missing required command: systemctl. Verify remote access manually.')


def marketplace_service():
    if not check_file(SERVICE):
        return False
    if SERVICE.read_bytes() != unit_text().encode():
        raise SystemExit('Existing service differs. Not managing it; verify remote access manually.')
    return True


def verify_service(*, stopped=False):
    # The file on disk is not necessarily the unit the user manager would operate on.
    expected = dict(Id=UNIT, LoadState='loaded', FragmentPath=str(SERVICE),
                    DropInPaths='', NeedDaemonReload='no')
    properties = ','.join(expected) + ',ActiveState'
    try:
        result = subprocess.run(('systemctl', '--user', 'show', '--all', '--property='+properties, UNIT),
                                check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, timeout=10)
        lines = (result.stdout or '').splitlines()
        fields = dict(line.split('=', 1) for line in lines)
        state = fields.pop('ActiveState', None)
        if (len(lines) == len(expected) + 1 and fields == expected and marketplace_service()
                and state in ('active', 'activating', 'deactivating', 'failed', 'inactive')):
            if stopped and state != 'inactive':
                raise SystemExit('Could not confirm Marketplace service stop; verify remote access manually.')
            return
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    raise SystemExit('Cannot verify the loaded Marketplace service. Not managing it; verify remote access manually.')


def stop_service(private, *, removing=False):
    action = ('disable', '--now') if removing else ('stop',)
    verify_service()
    try:
        run('systemctl', '--user', *action, UNIT)
    except (OSError, subprocess.SubprocessError):
        raise SystemExit('Marketplace service stop failed; verify remote access manually.') from None
    finally:
        # Even an unsuccessful stop may have written a restart grant.
        revoke_grant(private)
    verify_service(stopped=True)


def cli_reports(action, field, expected):
    try:
        result = subprocess.run([CLI, action], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10)
        if result.returncode:
            return False
        body = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return False
    return isinstance(body, dict) and body.get(field) == expected


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('action', choices=['check','install','remove'])
    parser.add_argument('--native',action='store_true', help='Use native GGUF engines on first install')
    parser.add_argument('--server')
    parser.add_argument('--swap')
    access = parser.add_mutually_exclusive_group()
    access.add_argument('--local', action='store_const', dest='profile', const='local',
                        help='Allow only local access (default on first install)')
    access.add_argument('--network', action='store_const', dest='profile', const='network',
                        help='Install Network Helper without opening remote access')
    args = parser.parse_args()
    if args.action == 'remove' and (args.native or args.server is not None or args.swap is not None or args.profile):
        parser.error('remove does not accept installation options')
    if args.action == 'check':
        return setup(args)
    # HOME exists even before first install and outlives removal. No lock file.
    try:
        directory = os.open(HOME, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        raise SystemExit('Cannot open home directory for setup') from None
    try:
        info = os.fstat(directory)
        if info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise SystemExit('Unsafe home directory for setup')
        try:
            fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit('Reactor setup is already running') from None
        setup(args)
    finally:
        os.close(directory)


def run(*cmd):
    subprocess.run(cmd, check=True)


def setup(args):
    if args.action == 'install':
        os.umask(0o077)
    private = DATA/'private'
    if args.action=='remove':
        if REPO != CHECKOUT or os.getuid() == 0:
            raise SystemExit('Run as the desktop user in the marketplace checkout')
        installed = marketplace_service()
        previous = current_profile(private)
        if installed:
            stop_service(private, removing=True)
        elif helper_setup.managed(REPO):
            revoke_grant(private)
        else:
            raise SystemExit('No matching marketplace service or managed Network Helper')
        select_local(private, previous, removing=True, helper_only=not installed)
        if not installed:
            print('Network Helper removed. No marketplace service found. Data retained.')
            return
        verify_service(stopped=True)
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
    installed = marketplace_service()
    previous = current_profile(private)
    profile = args.profile or previous
    env = DATA/'.venv'
    if env.is_symlink() or (env.exists() and not env.is_dir()):
        raise SystemExit('Unexpected environment path')
    for name in ('api.key', 'pair.key'):
        check_file(private/name)
    existing = check_file(private/'config.json')
    # A running pre-profile router may still listen on LAN even without a grant.
    # Quiesce only that installation before any optional desktop/Helper checks.
    legacy = installed and previous == 'local' and not check_file(private/'access-profile')
    if legacy:
        if args.action == 'install':
            stop_service(private)
        else:
            print('Legacy service: updating the checkout or running check does not stop it; '
                  'remote access may still be open. Run install to migrate.')
    elif installed and args.action == 'install':
        # A saved profile is not proof of which unit the manager loaded.
        verify_service()
    for name in ('omarchy', 'omarchy-shell', 'pi'):
        if not shutil.which(name):
            raise SystemExit('Missing required command: '+name)
    if existing:
        print('Keeping existing configuration. Loader flags only apply on first install.')
        config = {}
    else:
        config = first_config('native' if args.native else 'omarchy',
                              args.server if args.server is not None else 'llama-server',
                              args.swap if args.swap is not None else 'llama-swap')
    if profile == 'network':
        helper_setup.check(REPO)
    panel = [sys.executable,'-B',str(REPO/'ops/agents_panel.py')]
    run(*panel,'check')
    if args.action=='check':
        print('Compatible panel and paths. No changes made.')
        return
    from ops import agents_panel
    if agents_panel.CLONE.exists():
        agents_panel.check_clone(agents_panel.CLONE,agents_panel.changes())
    # Creating config.json must not turn stale permission into an upgrade on retry.
    updating_network = existing and installed and previous == profile == 'network'
    stopped = installed and not updating_network
    if legacy:
        verify_service(stopped=True)
        verify_profile(private, previous)
    elif updating_network:
        verify_service()
    elif installed:
        stop_service(private)
    else:
        if marketplace_service():
            raise SystemExit('Marketplace service changed during setup')
        revoke_grant(private)
    prepare(DATA,config)
    run(sys.executable,'-m','venv',str(env))
    run(str(env/'bin/python'),'-m','pip','install','-r',str(REPO/'requirements.txt'))
    if installed:
        verify_service(stopped=stopped)
    if profile == 'local':
        select_local(private, previous)
    else:
        verify_profile(private, previous, updating_network)
        helper_setup.install(REPO)
        try:
            publish_profile(private, previous, profile, updating_network=updating_network)
        except SystemExit as exc:
            raise SystemExit(f'{exc}. {HELPER_RECOVERY}') from None
    starting = False
    try:
        CLI.parent.mkdir(parents=True,exist_ok=True)
        if not CLI.is_symlink():
            CLI.symlink_to(REPO/'reactorctl')
        if installed:
            verify_service(stopped=stopped)
        else:
            # A first install has no loaded unit to verify until daemon-reload.
            SERVICE.parent.mkdir(parents=True,exist_ok=True)
            try:
                write_new(SERVICE, unit_text())
            except FileExistsError:
                raise SystemExit('Marketplace service appeared during setup; verify remote access manually.') from None
        run('systemctl','--user','daemon-reload')
        verify_service(stopped=stopped)
        run('systemctl','--user','enable',UNIT)
        verify_profile(private, profile, updating_network)
        verify_service(stopped=stopped)
        starting = True
        run('systemctl','--user','restart',UNIT)
        wait_ready(profile)
        verify_service()
    except (SystemExit, KeyboardInterrupt, OSError, subprocess.SubprocessError) as exc:
        if profile != 'network' or updating_network:
            raise
        reason = str(exc) if isinstance(exc, SystemExit) else 'Network setup failed.'
        abort_network(private, starting, reason)
    run(*panel,'install')


def abort_network(private, starting, reason):
    # Never repeat authorization on an error path. Attempt each user-side guard
    # independently: an uncertain stop must not prevent revoking a saved grant.
    failures = []
    if starting:
        try:
            verify_service()
            run('systemctl', '--user', 'stop', UNIT)
        except (SystemExit, OSError, subprocess.SubprocessError):
            failures.append('service stop')
    try:
        revoke_grant(private)
    except (SystemExit, OSError):
        failures.append('grant revocation')
    try:
        if not check_private(private):
            raise SystemExit('Missing private directory')
        write_profile(private, 'local', expected_previous='network')
    except (SystemExit, ValueError, OSError):
        failures.append('Local profile restoration')
    if failures:
        reason += ' Could not confirm: ' + ', '.join(failures) + '.'
    raise SystemExit(f'{reason} {HELPER_RECOVERY}') from None


def wait_ready(profile):
    deadline = time.monotonic() + 30
    for _ in range(60):
        if (cli_reports('status', 'accessProfile', profile) and
                (profile == 'local' or cli_reports('network-info', 'helper', 'ready'))):
            break
        if time.monotonic() >= deadline:
            raise SystemExit('Service readiness check timed out.')
        time.sleep(.25)
    else:
        raise SystemExit('Could not verify the service access profile or Network Helper readiness.')


if __name__=='__main__':
    main()
