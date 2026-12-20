"""Generate a closed local pool. Never execute commands imported from old YAML."""
import asyncio
import json
import os
from pathlib import Path
import re
import shlex
import signal
import secrets
import yaml

from .paths import ROOT, atomic

PRIVATE = ROOT / 'private'
RUN = Path(os.getenv('XDG_RUNTIME_DIR', ROOT / 'runtime')) / 'omarchy-reactor-ai-router'
MODEL_ID = re.compile(r'[a-z0-9]+(?:[.-][a-z0-9]+)*')
RESERVED = {'auto', 'auto-local', 'auto-jev', 'codex', 'default'}
OM_STATE = Path.home()/'.local/state/omarchy/agent-local'


def valid_id(value):
    return isinstance(value, str) and len(value) <= 80 and bool(MODEL_ID.fullmatch(value))


def gpus():
    rows = []
    for entry in sorted(Path('/sys/class/drm').glob('renderD[0-9]*')):
        dev = entry/'device'
        try:
            chip = (dev/'device').read_text().strip().lower()
            vendor = (dev/'vendor').read_text().strip().lower()
            name = {'0x7551': 'R9700', '0x150e': '890M'}.get(chip, dev.resolve().name)
            def mb(prop):
                try:
                    return int((dev/('mem_info_vram_'+prop)).read_text()) // 1048576
                except OSError:
                    return 0
            rows.append(dict(name=name, pci=dev.resolve().name, chip=vendor+':'+chip,
                             node=entry.name, total=mb('total'), used=mb('used')))
        except OSError:
            continue
    return rows


def topology():
    return [(g['pci'],g['node'],g['chip']) for g in gpus()]


async def run(*args, timeout=15):
    proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE,
                                               stderr=asyncio.subprocess.STDOUT)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
        return proc.returncode, out.decode(errors='replace')
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


def device_map(output, devices, rules):
    found = re.findall(r'^\s*(Vulkan\d+|ROCm\d+|CUDA\d+):[ \t]+(.+)$', output, re.M)
    result = {'cpu':'none'}
    for role, rule in rules.items():
        if role == 'cpu':
            continue
        targets = [dev for dev, desc in found if dev.startswith(rule['backend'])
                   and any(s.lower() in desc.lower() for s in rule['match'])]
        cards = [g for g in devices if g['chip']==rule['chip']]
        if len(cards)==len(targets)==1:
            result[role] = targets[0]
    return result


def automatic_rules(output, devices):
    """Map only unambiguous DRM cards to accelerators reported by llama.cpp."""
    from . import hardware
    engines = re.findall(r'^\s*((CUDA|ROCm|Vulkan)\d+):\s+([^\n]+)', output, re.M)
    candidates = []
    for card in devices:
        chip = card['chip']
        if sum(g['chip']==chip for g in devices) != 1:
            continue
        vendor = chip.split(':')[0]
        dev = hardware.DRM/card['node']/'device'
        kind = hardware.gpu_kind(dev.resolve(),card,{})
        name = hardware.gpu_name(chip,hardware.read(dev/'revision'),card['name'])
        labels = [s for s in (card['pci'],name,card['name']) if s and len(s)>=4]
        for key,backend,description in sorted(engines,key=lambda e:e[1]=='Vulkan'):
            if backend in ('CUDA','ROCm') and vendor != {'CUDA':'0x10de','ROCm':'0x1002'}[backend]:
                continue
            if any(s.lower() in description.lower() for s in labels):
                matches = [g for g in devices if g['name'].lower() in description.lower() or
                           g['pci'].lower() in description.lower()]
                if matches and matches != [card]:
                    continue
            else:
                # Never infer a device by its enumeration index.
                prefix = {'0x10de':r'nvidia|geforce|quadro','0x1002':r'amd|radeon','0x8086':r'intel'}.get(vendor)
                if not prefix or not re.search(prefix,description,re.I):
                    continue
                if sum(g['chip'].split(':')[0]==vendor for g in devices)!=1:
                    continue
                if sum(b==backend and bool(re.search(prefix,d,re.I)) for _,b,d in engines)!=1:
                    continue
            if sum(e[1]==backend and description.lower() in e[2].lower() for e in engines)!=1:
                continue
            rule = dict(chip=chip,backend=backend,match=[description],unified=kind=='iGPU',external=kind=='eGPU')
            candidates.append((kind=='iGPU', -card['total'], card['pci'],key,rule))
            break
    rules = {}
    for unified,_,_,key,rule in sorted(candidates):
        if sum(c[3]==key for c in candidates)!=1:
            continue
        role = 'igpu' if unified else 'gpu'
        if role in rules:
            role += str(len(rules)+1)
        rules[role] = rule
    return rules


def omarchy_weight_bytes(name):
    """Only count the main model in the installed recipe, excluding draft and projector."""
    if not valid_id(name):
        return None
    try:
        path=OM_STATE/'models'/(name+'.json')
        if path.stat().st_size > 2**20:
            return None
        doc=json.loads(path.read_bytes())
        model=doc['roles']['model']
        if doc['recipe_id']!=name or not isinstance(model,str) or not model:
            return None
        for item in doc['files']:
            if item['dest']==model:
                size=item['size']
                return size if type(size) is int and 0<size<2**53 else None
    except (OSError,ValueError,TypeError,KeyError,RecursionError):
        return None


def omarchy_rows():
    try:
        models = json.loads((OM_STATE/'status.json').read_text())['models']
    except (OSError, ValueError, KeyError):
        return {}
    rows = {}
    if not isinstance(models,dict):
        return rows
    for name, record in models.items():
        if not isinstance(record,dict) or not valid_id(name) or name in RESERVED or record.get('kind')!='text':
            continue
        port = record.get('port')
        if type(port)!=int or not 1024<=port<=65535 or record.get('recipe')!=name:
            continue
        ctx=record.get('ctx')
        if type(ctx)!=int or not 512<=ctx<=1048576 or record.get('unit') in ('installing','removing'):
            continue
        # Enable function calls only for verified Omarchy recipe/runtime pairs.
        tools = name == 'inkling-2-mini-llamacpp' and record.get('runtime') == 'llamacpp-inkling2'
        rows[name] = dict(id=name,ctx=ctx,role='omarchy',port=port,fileBytes=omarchy_weight_bytes(name),
                          tools=tools,rank=50,fits=record.get('fits') is True,active=record.get('unit')=='active')
    return rows


def safe_path(path):
    path = Path(path).expanduser().resolve(strict=True)
    if not path.is_file() or any(c in str(path) for c in '\n\r\x00$' + chr(96)):
        raise ValueError('invalid path')
    return str(path)


def checked_link(link):
    file = safe_path(link['file'])
    st = Path(file).stat()
    # Device numbers may change on reboot. The canonical path must still
    # point at the same inode, size and timestamp.
    if file != link['file'] or [st.st_ino,st.st_size,st.st_mtime_ns] != link['stamp'][1:]:
        raise ValueError('changed weights')
    if link.get('borrowed') and safe_path(link['borrowed']) != file:
        raise ValueError('changed user link')
    if link.get('alias'):
        alias = Path(link['alias'])
        if (not alias.is_absolute() or alias.parent.resolve() != alias.parent or
                alias.name != link['id']+'.gguf' or
                not alias.is_symlink() or str(alias.readlink()) != file):
            raise ValueError('changed alias')
        return str(alias)
    return file


def build(config, mapping, secret, linked=None):
    rows, skipped, models, groups = {}, {}, {}, {}
    binary = safe_path(config['server'])
    base = Path(config['weights']).expanduser().resolve()
    linked = linked or {}
    profiles = list(config['models'])
    for key in linked:
        profiles.append(dict(id=key, role=next((r for r in ('gpu','igpu') if r in mapping),'cpu'),
                             ctx=8192, manual=True, tools=False, rank=50))
    for row in profiles:
        name, role = row['id'], row['role']
        if not valid_id(name) or name in RESERVED or name in models or name in skipped:
            raise ValueError('duplicate or invalid model')
        if role not in mapping:
            skipped[name] = 'device'
            continue
        ctx = row['ctx']
        if not 512 <= ctx <= 1048576 or not valid_id(role):
            raise ValueError('invalid profile')
        def weight(file):
            path = (base/file).resolve()
            if not path.is_relative_to(base) or path.suffix.lower() != '.gguf':
                raise ValueError('invalid weight')
            target = safe_path(path)
            alias = config.get('aliases',{}).get(target)
            if alias and safe_path(alias) == target:
                return alias
            return target
        try:
            if name in linked:
                file = checked_link(linked[name])
                row['link'] = linked[name]
            else:
                file = weight(row['file'])
            projector = weight(row['projector']) if row.get('projector') else None
        except (ValueError, RuntimeError):
            if name not in linked:
                raise
            skipped[name] = 'changed'
            continue
        except OSError:
            skipped[name] = 'weights'
            continue
        args = [binary,'--model',file,'--alias',name,'--host','127.0.0.1',
                '--port','PORT_PLACEHOLDER','--ctx-size',str(ctx),'--parallel','1',
                '--threads',str(config.get('threads',8)), '--jinja','--no-webui',
                '--offline','--api-key-file',str(RUN/'worker.key'),'--device',mapping[role],'--split-mode','none',
                '--n-gpu-layers','0' if role=='cpu' else '999']
        if projector:
            args += ['--mmproj',projector]
        if role=='cpu':
            args += ['--no-op-offload','--no-kv-offload']
        cmd = shlex.join(args).replace('--port PORT_PLACEHOLDER','--port $'+'{PORT}')
        models[name] = dict(cmd=cmd,ttl=config.get('ttl',180),
                            proxy='http://127.0.0.1:$'+'{PORT}',checkEndpoint='/health')
        groups.setdefault(role,dict(swap=True,exclusive=False,members=[]))['members'].append(name)
        file_bytes = Path(file).stat().st_size
        rows[name] = dict(row, size=file_bytes//1048576, fileBytes=file_bytes, device=mapping[role])
    doc = dict(startPort=config.get('startPort',19500),healthCheckTimeout=360,
               apiKeys=[secret],logLevel='error',models=models,groups=groups)
    return rows, skipped, doc


class Pool:
    def __init__(self, config):
        self.config = config
        self.omarchy = config.get('loader')=='omarchy'
        self.rows, self.skipped = {}, {}
        self.process = None
        self.secret = secrets.token_hex(32)
        self.initial = topology()
        self.auto_devices = config.get('autoDevices') is True and not config.get('devices')
        self.url = 'http://127.0.0.1:'+str(config.get('swapPort',19481))

    def installed(self):
        rows = omarchy_rows()
        if self.config.get('autoInstalled'):
            for name, row in rows.items():
                row['description'] = 'Local text, writing and questions. ' + name
                if row['tools']:
                    row.update(description='Local agent tasks and tool calls. ' + name,rank=60)
        return rows

    async def start(self, session, linked=None):
        if self.omarchy:
            self.rows = self.installed()
            return
        code, out = await run(safe_path(self.config['server']), '--list-devices')
        devices = gpus()
        if self.auto_devices:
            self.config['devices'] = automatic_rules(out if code==0 else '', devices)
        mapping = device_map(out if code==0 else '', devices, self.config['devices'])
        self.rows,self.skipped,doc = build(self.config,mapping,self.secret,linked)
        if not self.rows:
            return
        path = RUN/'pool.yaml'
        atomic(RUN/'worker.key',self.secret+'\n')
        atomic(path,yaml.safe_dump(doc,sort_keys=False,width=4096))
        swap = safe_path(self.config['swap'])
        if (await run(swap,'-config',str(path),'-validate'))[0]:
            raise RuntimeError('llama-swap validation failed')
        self.process = await asyncio.create_subprocess_exec(
            swap,'-config',str(path),'-listen',self.url.split('//')[1],
            start_new_session=True,stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL)
        for _ in range(100):
            await asyncio.sleep(.08)
            if self.process.returncode is not None:
                break
            try:
                async with session.get(self.url+'/v1/models',headers=self.headers(),timeout=2) as res:
                    if res.status==200 and self.process.returncode is None:
                        return
            except (OSError,asyncio.TimeoutError):
                pass
        raise RuntimeError('local engine unavailable')

    def headers(self):
        return {'Authorization':'Bearer '+self.secret}

    async def stop(self):
        if self.process and self.process.returncode is None:
            self.process.terminate()
            try:
                await asyncio.wait_for(self.process.wait(),12)
            except TimeoutError:
                os.killpg(self.process.pid,signal.SIGKILL)
                await self.process.wait()
        self.process = None
        (RUN/'pool.yaml').unlink(missing_ok=True)
        (RUN/'worker.key').unlink(missing_ok=True)

    def available(self):
        if self.omarchy:
            self.rows = self.installed()
            return self.rows
        if not self.process or self.process.returncode is not None:
            return {}
        if topology()!=self.initial:
            return {k:v for k,v in self.rows.items() if v['role']=='cpu'}
        return self.rows

    def can_load(self,row,warm,credit=0):
        if row['role'] in ('cloud','omarchy') or row['id'] in warm:
            return True
        role=row['role']
        # A swap within a group releases the previous model first. The estimate
        # only credits its weights, allowing headroom for context and workspace.
        reusable=sum(self.rows[k].get('size',0) for k,v in warm.items()
                     if k in self.rows and v[0]==role)
        need=row['size']+max(1024,row['ctx']//16)
        if role=='cpu' or self.config['devices'][role].get('unified'):
            mem=Path('/proc/meminfo').read_text()
            available=int(re.search(r'MemAvailable:\s+(\d+)',mem)[1])//1024
            return available+reusable>=need+4096
        rule=self.config['devices'][role]
        cards=[g for g in gpus() if g['chip']==rule['chip']]
        return len(cards)==1 and (not cards[0]['total'] or
            cards[0]['total']-cards[0]['used']+reusable+credit>=need)

    async def target(self, row):
        if row['role']!='omarchy':
            if 'link' in row:
                checked_link(row['link'])
            return self.url+'/v1/chat/completions',self.headers(),None
        rid = row['id']
        if not row['active']:
            # Delegate container initialization to Omarchy in its own user unit.
            # The router itself keeps NoNewPrivileges and never manages Podman.
            code,_ = await run('systemd-run','--user','--quiet','--collect','--wait','--pipe',
                               '--property=RuntimeMaxSec=270','/usr/bin/omarchy-local-ai','start',rid,timeout=280)
            if code:
                raise RuntimeError('start failed')
        hold = await asyncio.create_subprocess_exec('omarchy-local-ai','hold',rid,
                    stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.DEVNULL)
        try:
            await asyncio.sleep(.1)
            current = omarchy_rows().get(rid)
            if not current or not current['active'] or current['port']!=row['port'] or hold.returncode is not None:
                raise RuntimeError('model not ready')
            key = (Path.home()/'.config/omarchy/agent-local/key').read_text().strip()
            return f"http://127.0.0.1:{row['port']}/v1/chat/completions",{'Authorization':'Bearer '+key},hold
        except BaseException:
            hold.stdin.close()
            await hold.wait()
            raise
