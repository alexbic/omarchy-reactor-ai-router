"""Local GGUF library. A scan never starts a model or runs imported commands."""
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import yaml

from .native import atomic, safe_path, checked_link, valid_id
from .routing import Rejected


def read(path, yaml_file=False):
    try:
        if path.is_file() and path.stat().st_size <= 2**20:
            doc = (yaml.safe_load if yaml_file else json.loads)(path.read_bytes())
            if isinstance(doc, dict):
                return doc
    except (OSError, ValueError, yaml.YAMLError, RecursionError):
        pass
    return {}


def directory(value):
    if not isinstance(value, str) or not value.startswith(('/', '~/')) or not value.isprintable() or len(value)>4096:
        return None
    try:
        path = Path(value).expanduser().resolve(strict=True)
        if (path != Path.home() and path.parent != path and path.is_dir()
                and path.parts[1] not in ('proc','sys','dev')
                and os.access(path, os.R_OK | os.X_OK)):
            return path
    except (OSError, RuntimeError, ValueError):
        pass


def swap_paths(home, base):
    configs = [home/'.config/llama-swap/config.yaml', home/'.config/llama-swap/config.yml',
               Path('/etc/llama-swap/config.yaml'), Path('/etc/llama-swap.yaml')]
    if os.getenv('LLAMA_SWAP_CONFIG'):
        configs.append(Path(os.environ['LLAMA_SWAP_CONFIG']))
    legacy = list((home/'.reactor/reviews').glob('*/private/native-control/config.yaml'))[:8]
    for config in configs + legacy:
        models = read(config, True).get('models', {})
        if not isinstance(models, dict):
            continue
        for row in models.values():
            if not isinstance(row, dict) or not isinstance(row.get('cmd'), str):
                continue
            try:
                args = shlex.split(row['cmd'])
            except ValueError:
                continue
            for i, arg in enumerate(args):
                if arg in ('-m', '--model') and i+1 < len(args):
                    value = args[i+1]
                elif arg.startswith('--model='):
                    value = arg[8:]
                else:
                    continue
                if '..' in Path(value).parts:
                    continue
                if config in legacy and value.startswith('/models/'):
                    value = str(base/value[8:])
                if value.startswith(('/', '~/')) and value.endswith('.gguf'):
                    yield str(Path(value).parent)


def locations(config, workdir):
    home = Path.home()
    cache = Path(os.getenv('XDG_CACHE_HOME', home/'.cache'))
    data = Path(os.getenv('XDG_DATA_HOME', home/'.local/share'))
    base = Path(config['weights']).expanduser()
    yield 'Omarchy', data/'omarchy/agent-local/models'
    yield 'Reactor', Path(workdir)
    if Path(workdir) != home/'.models':
        yield 'GGUF', home/'.models'
    yield 'llama-swap', base
    yield 'LM Studio', home/'.lmstudio/models'
    yield 'LM Studio', read(home/'.lmstudio/settings.json').get('downloadsFolder')
    yield 'llama.cpp', cache/'llama.cpp'
    yield 'llama.cpp', os.getenv('LLAMA_CACHE')
    yield 'llama.cpp', os.getenv('LLAMA_ARG_MODELS_DIR')
    yield 'Hugging Face', os.getenv('HF_HUB_CACHE', Path(os.getenv('HF_HOME', cache/'huggingface'))/'hub')
    yield 'Ollama', os.getenv('OLLAMA_MODELS')
    for p in [home, Path('/var/lib/ollama'), Path('/usr/share/ollama')]:
        yield 'Ollama', p/'.ollama/models'
    yield 'Ollama', '/var/lib/ollama/models'
    for value in swap_paths(home, base):
        yield 'llama-swap', value


def walk(root):
    for path, dirs, files in os.walk(root):
        if len(Path(path).relative_to(root).parts) >= 10:
            dirs.clear()
        dirs[:] = sorted(d for d in dirs if d not in ('.git', 'node_modules'))
        for name in sorted(files):
            yield Path(path)/name


def ollama(root):
    manifests = root/'manifests'
    if manifests.is_symlink():
        return
    for path in walk(manifests):
        if path.is_symlink():
            continue
        layers = read(path).get('layers')
        if not isinstance(layers, list):
            continue
        for part in layers:
            if not isinstance(part, dict) or part.get('mediaType') != 'application/vnd.ollama.image.model':
                continue
            digest = part.get('digest')
            if isinstance(digest, str) and re.fullmatch('sha256:[a-f0-9]{64}', digest):
                yield root/'blobs'/digest.replace(':', '-'), path.parent.name + ':' + path.name


def metadata(path):
    # Only read the beginning of GGUF metadata. Never hash entire multi-GB files.
    with path.open('rb') as f:
        head = f.read(65536)
    if head[:4] != b'GGUF' or int.from_bytes(head[4:8], 'little') not in (2, 3):
        return False
    def field(key):
        match = re.search(rb'general\.'+key+rb'\x08\0{3}(.)\0{7}', head, re.S)
        if match:
            return head[match.end():match.end()+match[1][0]]
    arch = field(b'architecture')
    return (arch and field(b'type') in (None, b'model') and b'split.count' not in head
            and not arch.startswith((b'clip', b'flux', b'stable-diffusion', b'whisper', b'bert', b'nomic-bert')))


def source_label(file, root=None):
    """Only expose repository coordinates and filename to the user's panel."""
    if not file:
        return ''
    path=Path(file)
    if root and path.is_absolute() and path.is_relative_to(root):
        path=path.relative_to(root)
    if path.is_absolute():
        for index,part in enumerate(path.parts):
            if part=='models' and index and path.parts[index-1]=='.lmstudio':
                path=Path(*path.parts[index+1:])
                break
            if part.startswith('models--'):
                path=Path(*part[8:].split('--'),path.name)
                break
    parts=[path.name] if path.is_absolute() or len(path.parts)<3 else [*path.parts[:2],path.name]
    label='/'.join(parts)
    return label if len(label)<=512 and label.isprintable() and not any(c in label for c in '<>') else ''


def file_id(path):
    info = path.stat()
    return info.st_dev, info.st_ino


def inspect_file(root, file, label):
    try:
        if not file.is_file() or not label.isprintable():
            return
        path = Path(safe_path(file))
        if not path.is_relative_to(root) or not str(path).isprintable() or not metadata(path):
            return
        stat = path.stat()
        stamp = [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]
        stem = re.sub('[^a-z0-9]+','-', label.lower())[:54].strip('-') or 'model'
        key = hashlib.sha256(os.fsencode(path)).hexdigest()[:12]
        return dict(id=f'gguf-{stem}-{key}', file=str(path), stamp=stamp, label=label)
    except (OSError, RuntimeError, ValueError):
        return


class Library:
    def __init__(self, path, config):
        self.path, self.config = path, config
        self.root = Path.home()/'.models'
        self.workdir, self.saved, self.candidates = str(self.root), {}, {}
        self.disabled = set()
        self.detached = set()
        self.alias_stamps = {}

    def prepare(self):
        self.root.mkdir(mode=0o700, exist_ok=True)
        if self.root.is_symlink() or self.root.stat().st_uid != os.getuid():
            raise ValueError('invalid Reactor directory')
        # Approved native profiles keep their original file restrictions and IDs.
        base = Path(self.config['weights']).expanduser().resolve()
        aliases = self.config['aliases'] = {}
        for row in self.config['models']:
            if not valid_id(row['id']) or row['id'] in self.detached:
                continue
            for field, prefix in [('file',''), ('projector','mmproj-')]:
                if not row.get(field):
                    continue
                try:
                    target = Path(safe_path(base/row[field]))
                    if (not target.is_relative_to(base) or target.suffix.lower() != '.gguf'
                            or target.is_relative_to(self.root) or str(target) in aliases):
                        continue
                    alias = self.root/(prefix + row['id'] + '.gguf')
                    if not alias.is_symlink():
                        alias.symlink_to(target)
                    if alias.readlink() == target:
                        aliases[str(target)] = str(alias)
                        st=alias.lstat()
                        self.alias_stamps[str(alias)]=(st.st_ino,st.st_ctime_ns)
                except (OSError, ValueError, RuntimeError):
                    # Never replace existing user files, or prevent the original
                    # profile from working if its preferred name is occupied.
                    continue

    def release_aliases(self, previous):
        # CPU and GPU profiles can share the very same link.
        for target,alias in previous.items():
            if alias in self.config['aliases'].values():
                continue
            path=Path(alias)
            try:
                st=path.lstat()
                if (path.parent==self.root and not self.root.is_symlink() and path.is_symlink()
                        and str(path.readlink())==target
                        and self.alias_stamps.get(alias)==(st.st_ino,st.st_ctime_ns)):
                    path.unlink()
            except FileNotFoundError:
                pass

    def stage(self, model):
        target = Path(checked_link(model))
        folder = Path(self.workdir)
        if model.get("borrowed") or target.is_relative_to(folder):
            return
        if directory(self.workdir) != folder or not valid_id(model['id']):
            raise Rejected('invalid_directory')
        alias = folder/(model['id']+'.gguf')
        try:
            alias.symlink_to(target)
        except FileExistsError:
            raise Rejected('name_in_use',409)
        st = alias.lstat()
        model.update(alias=str(alias), owned=[st.st_ino, st.st_ctime_ns])

    def release(self, model):
        if not model.get('owned') or not valid_id(model['id']):
            return
        alias = Path(model['alias'])
        if alias.name != model['id']+'.gguf' or directory(str(alias.parent)) != alias.parent:
            return
        try:
            st = alias.lstat()
            if ([st.st_ino, st.st_ctime_ns] == model['owned'] and alias.is_symlink()
                    and str(alias.readlink()) == model['file']):
                alias.unlink()
        except FileNotFoundError:
            pass

    def load(self):
        if self.path.exists():
            doc = json.loads(self.path.read_text())
            self.workdir, self.saved = doc['workdir'], doc['models']
            disabled = doc.get('disabled', [])
            if not isinstance(disabled,list) or not all(valid_id(name) for name in disabled):
                raise ValueError('invalid disabled profiles')
            self.disabled = set(disabled)
            self.detached = self.disabled.intersection(doc.get('detached',[]))
        if self.config.get('loader') != 'omarchy' and 'weights' in self.config:
            self.prepare()

    def save(self, workdir, models, disabled=None):
        disabled = self.disabled if disabled is None else disabled
        doc = dict(workdir=workdir, models=models, disabled=sorted(disabled), detached=sorted(self.detached & disabled))
        atomic(self.path, json.dumps(doc)+'\n')
        self.workdir, self.saved, self.candidates = workdir, models, {}
        self.disabled = disabled
        self.detached.intersection_update(disabled)

    def set_enabled(self, name, enabled):
        if not valid_id(name) or (name in self.disabled) != enabled:
            raise Rejected('refresh_sources',409)
        disabled = self.disabled - {name} if enabled else self.disabled | {name}
        self.save(self.workdir, self.saved, disabled)

    def folder(self, value):
        path = directory(value or str(self.root))
        if (not path or not os.access(path,os.W_OK) or any(c in str(path) for c in '$'+chr(96))
                or ((path/'manifests').is_dir() and (path/'blobs').is_dir())
                or path.is_relative_to(Path.home()/'.local/share/omarchy/agent-local')):
            raise Rejected('invalid_directory')
        self.save(str(path), self.saved)

    def scan(self):
        roots = {}
        for source, value in locations(self.config, self.workdir):
            if not value or not (path := directory(str(value))):
                continue
            if source == 'llama-swap':
                path = next((r for r in roots if path.is_relative_to(r)), path)
            roots.setdefault(path, set()).add(source)
        known = {}
        for row in self.config['models']:
            try:
                known.setdefault(file_id(Path(self.config['weights']).expanduser()/row['file']), []).append(row['id'])
            except OSError:
                pass
        saved = set()
        for model in self.saved.values():
            try:
                saved.add(file_id(Path(checked_link(model))))
            except (OSError, RuntimeError, ValueError):
                continue
        seen, offers, dirs, candidates = set(), [], [], {}
        # A symlink placed by the user in the working folder remains theirs.
        borrowed = {}
        folder = Path(self.workdir)
        managed = set(self.config.get('aliases',{}).values())
        managed.update(m.get('alias') for m in self.saved.values())
        if directory(self.workdir) == folder:
            for link in sorted(folder.glob('*.gguf')):
                if (not link.is_symlink() or str(link) in managed or
                        re.search(r'mmproj|[-_]lora[-_]|-\d{5}-of-\d{5}',link.name,re.I)):
                    continue
                try:
                    target = Path(safe_path(link))
                    if target.suffix.lower()=='.gguf' and str(link).isprintable():
                        borrowed.setdefault(file_id(target), (link,target))
                except (OSError, ValueError, RuntimeError):
                    continue
        for root, owners in roots.items():
            try:
                free = shutil.disk_usage(root).free
            except OSError:
                continue
            desc = dict(path=str(root), owners=sorted(owners), free=free, count=0, size=0, links=0, broken=0)
            if root in (self.root, Path(self.workdir)):
                for entry in root.glob('*.gguf'):
                    if entry.is_symlink():
                        desc['links'] += 1
                        if not entry.is_file():
                            desc['broken'] += 1
            if 'Ollama' in owners or ((root/'manifests').is_dir() and (root/'blobs').is_dir()):
                entries = ollama(root)
            else:
                entries = ((p,p.stem) for p in walk(root) if p.suffix.lower()=='.gguf'
                           and not re.search(r'mmproj|[-_]lora[-_]|-\d{5}-of-\d{5}', p.name, re.I))
            for file, label in entries:
                if root in (self.root, Path(self.workdir)) and file.is_symlink():
                    continue
                try:
                    key = file_id(file)
                    if key in seen:
                        continue
                    if 'Omarchy' in owners:
                        seen.add(key)
                        desc['count'] += 1
                        desc['size'] += file.stat().st_size
                        continue
                except (OSError, RuntimeError):
                    continue
                model = inspect_file(root, file, label)
                if not model:
                    continue
                seen.add(key)
                desc['count'] += 1
                desc['size'] += model['stamp'][2]
                if key in saved or model['id'] in self.saved:
                    continue
                if key in borrowed:
                    model['borrowed'] = str(borrowed[key][0])
                if key not in known:
                    candidates[model['id']] = model
                # Count the file once, but allow individual CPU/GPU profiles to be toggled.
                for name in known.get(key, [model['id']]):
                    item = self.offer(model, name, owners, key in known)
                    if key in known and len(known[key]) > 1:
                        item['model'] = name
                    if not item['alias'] and name not in self.detached:
                        item['alias'] = self.config.get('aliases',{}).get(model['file'],'')
                    offers.append(item)
            if desc['count'] or 'Hugging Face' not in owners or len(owners)>1:
                dirs.append(desc)
        for key,(link,target) in borrowed.items():
            if key in seen or key in saved:
                continue
            model = inspect_file(target.parent,target,link.stem)
            if model and model['id'] not in self.saved:
                model['borrowed'] = str(link)
                candidates[model['id']] = model
                offers.append(self.offer(model,model['id'],['Reactor'],False))
        for name, model in self.saved.items():
            item = self.offer(model, name, ['Reactor'], False)
            try:
                checked_link(model)
            except (OSError, RuntimeError, ValueError):
                item['missing'] = True
            offers.append(item)
        dirs.sort(key=lambda d: d['path'] != self.workdir)
        offers.sort(key=lambda r:(r['fixed'],r['added'],r['model'].lower()))
        return dict(directories=dirs, workdir=self.workdir, offers=offers), candidates

    def offer(self, model, name, owners, fixed):
        return dict(id=name, model=model['label'], provider=' · '.join(sorted(owners)),
                    source=source_label(model['file'],Path(self.config['weights']).expanduser()),
                    path=model['file'], size=model['stamp'][2], fixed=fixed,
                    own=bool(model.get('borrowed')) or Path(model['file']).is_relative_to(self.workdir),
                    alias=model.get('alias') or model.get('borrowed',''), managed=bool(model.get('owned')),
                    added=(fixed or name in self.saved) and name not in self.disabled,
                    attached=name in self.saved or (fixed and name not in self.detached),
                    external=False, install=False, ctx=0)

    def changed(self, action, name):
        models = dict(self.saved)
        if action == 'source-unlink' and name in models:
            del models[name]
        elif action == 'source-link' and name in self.candidates:
            model = self.candidates[name]
            if self.scan()[1].get(name) != model:
                raise Rejected('refresh_sources',409)
            models[name] = dict(model)
        else:
            raise Rejected('unknown_source')
        return models
