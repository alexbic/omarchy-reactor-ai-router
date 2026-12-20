"""Read provider status and publish only Reactor’s own Omarchy Agents record."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path

from .native import atomic, valid_id
from .paths import PLUGIN_ID as OWNER, LEGACY_PLUGIN_ID

MODES = {'auto': 'AUTO', 'codex': 'Codex'}


def record(snapshot):
    # Pi and Codex may be counted by their own collectors. Never count a
    # gateway call as another human prompt or invent an allowance.
    data = dict(schemaVersion=1, id='reactor', name='Reactor', source=OWNER,
                ready=False, tierLabel='', hasLocalStats=False, hasPromptStats=False)
    if snapshot is None:
        return data
    mode = snapshot['mode']
    active = snapshot['active']
    title = MODES.get(mode, mode)
    if active:
        title = '▶ ' + active[0]['model']
        if len(active) > 1:
            title += ' +{}'.format(len(active)-1)
    elif mode == 'auto' and snapshot.get('jevEnabled') and snapshot['jev'] != 'ready':
        title = 'AUTO · JEV → Local'
    models = snapshot['models']
    data.update(ready=True, tierLabel=title,
                accountName='{}  ·  󰈙 {}  ·  ◆ {}  ·  ✓ {}'.format(
                    mode, sum(m.get('role')!='media' for m in models), sum(bool(m['tools']) for m in models), snapshot['total']))
    return data


class AgentLine:
    def __init__(self, state=None):
        base = state or Path(os.getenv('XDG_STATE_HOME') or Path.home()/'.local/state')
        self.path = base/'omarchy/agents/usage/reactor.json'
        self.previous = None
        self.failed = False

    def connected(self, provider):
        """A collector may retain usage history after sign-out."""
        if not valid_id(provider) or provider in ('reactor','local','omarchy-local'):
            return False
        try:
            data = json.loads(self.path.with_name(provider+'.json').read_text())
        except (OSError, ValueError, RecursionError):
            return False
        return (isinstance(data, dict) and data.get('id',provider)==provider and
                data.get('ready') is True and
                data.get('usageStatusText') not in ('Waiting for auth','Sign-in expired'))

    def publish(self, snapshot):
        data = record(snapshot)
        try:
            if self.path.is_symlink():
                raise ValueError
            if self.path.exists():
                if data == self.previous and not self.failed:
                    return True
                current = json.loads(self.path.read_text())
                if not isinstance(current, dict) or current.get('source') not in (OWNER, LEGACY_PLUGIN_ID) or current.get('id') != 'reactor':
                    raise ValueError
            elif snapshot is None:
                return True
            else:
                self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            # An empty record keeps the file watcher alive across a restart.
            stamped = dict(data, updatedAt=datetime.now(timezone.utc).isoformat())
            atomic(self.path, json.dumps(stamped, ensure_ascii=False)+'\n')
            self.previous = data
            self.failed = False
            return True
        except (OSError, ValueError, RecursionError):
            if not self.failed:
                print('Cannot publish Reactor to Omarchy Agents', flush=True)
            self.failed = True
            return False
