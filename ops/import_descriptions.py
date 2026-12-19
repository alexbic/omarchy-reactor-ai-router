"""Copy only nonempty legacy JEV descriptions into matching local profiles."""
import argparse
import json
from pathlib import Path
import sys

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from reactor.native import PRIVATE, atomic
from reactor.preferences import checked


def merge(rows, legacy, overrides):
    imported = []
    for row in rows:
        name = row['id']
        if name in overrides or row.get('description', '').strip():
            continue
        desc = legacy.get(name, {}).get('description')
        if not isinstance(desc, str) or not desc.strip():
            continue
        desc = desc.strip()
        checked(dict(description=desc, enabled=True, priority=50, tasks=['chat'], keywords=''))
        row['description'] = desc
        imported.append(name)
    return imported


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    config = PRIVATE/'config.json'
    prefs = PRIVATE/'auto.json'
    initial = config.read_text()
    data = json.loads(initial)
    overrides = json.loads(prefs.read_text()) if prefs.exists() else {}
    legacy = yaml.safe_load(args.source.read_text())['models']
    imported = merge(data['models'], legacy, overrides)
    print('Matching descriptions:', len(imported), *imported)
    if imported and args.apply:
        if config.read_text() != initial:
            raise SystemExit('Configuration changed during import')
        atomic(config, json.dumps(data, ensure_ascii=False, indent=2)+'\n')


if __name__ == '__main__':
    main()
