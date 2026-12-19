"""Local device inventory and live per-worker memory, separate from routing."""
from collections import defaultdict
from functools import lru_cache
import os
from pathlib import Path
import re
import subprocess

from .native import gpus

PROC = Path('/proc')
DRM = Path('/sys/class/drm')
PCI = Path('/sys/bus/pci/devices')


def read(path, limit=65536):
    try:
        with path.open('rb') as stream:
            return stream.read(limit).decode(errors='replace').strip()
    except OSError:
        return ''


def label(value):
    # Names are used only for display. Do not export paths or worker arguments.
    return re.sub(r'[^\w .()/+:,-]', '', value).strip()[:96]


@lru_cache(maxsize=128)
def gpu_name(chip, revision, fallback):
    vendor, device = (part.removeprefix('0x') for part in chip.split(':'))
    if vendor == '1002':
        for line in read(Path('/usr/share/libdrm/amdgpu.ids'), 512000).splitlines():
            fields = [s.strip() for s in line.split(',',2)]
            if len(fields)==3 and fields[0].lower()==device and fields[1].lower()==revision.removeprefix('0x'):
                return label(fields[2].removesuffix(' Graphics'))
    # Local PCI ID database, also on hosts without libdrm's AMD file.
    ids = read(Path('/usr/share/hwdata/pci.ids'), 3000000)
    section = re.search(r'^'+re.escape(vendor)+r'  ([^\n]+)\n((?:\t[^\n]*\n)*)', ids, re.M)
    if section:
        found = re.search(r'^\t'+re.escape(device)+r'  (.+)$',section[2],re.M)
        if found:
            names = re.findall(r'\[([^]]+)\]',found[1])
            return label(names[-1] if names else found[1])
    return label(fallback)


def gpu_kind(dev, card, rules):
    rule = next((r for r in rules.values() if r.get('chip')==card['chip']), {})
    if rule.get('external') or any(read(parent/'removable') == 'removable'
                                   for parent in (dev, *dev.parents) if ':' in parent.name):
        return 'eGPU'
    apu = read(dev/'apu')
    if (apu=='1' or rule.get('unified') or
            (card['chip'].startswith('0x8086:') and card['pci'].endswith(':00:02.0'))):
        return 'iGPU'
    return 'GPU'


def cpu():
    info = read(PROC/'cpuinfo')
    name = re.search(r'^(?:model name|Hardware|Processor)\s*:\s*(.+)$',info,re.M)
    title = name[1].split(' w/ ')[0].split(' @ ')[0] if name else 'CPU'
    mem = dict(re.findall(r'^(MemTotal|MemAvailable):\s+(\d+)',read(PROC/'meminfo'),re.M))
    total = int(mem.get('MemTotal',0))//1024
    used = max(0,total-int(mem.get('MemAvailable',mem.get('MemTotal',0)))//1024)
    return dict(kind='CPU', name=label(title) or 'CPU', total=total, used=used, models=[])


def nvidia(cards):
    """Return per-PID allocations by PCI slot, including headless NVIDIA cards."""
    by_pid = defaultdict(dict)
    if not (PROC/'driver/nvidia/gpus').is_dir():
        return by_pid
    def query(fields):
        proc = subprocess.run(['/usr/bin/nvidia-smi', '--query-'+fields, '--format=csv,noheader,nounits'],
                              capture_output=True,timeout=1,check=True,text=True)
        for line in proc.stdout.splitlines():
            yield [s.strip() for s in line.split(',')]
    def pci(slot):
        return slot.lower()[-12:]
    try:
        for slot, name, total, used in query('gpu=pci.bus_id,name,memory.total,memory.used'):
            key = pci(slot)
            if not re.fullmatch(r'[\da-f]{4}:[\da-f]{2}:[\da-f]{2}\.\d',key):
                continue
            card = cards.setdefault(key,dict(kind=gpu_kind(PCI/key,dict(pci=key,chip='0x10de:'),{}),
                                              name=key,total=0,used=0,models=[]))
            if total.isdigit() and used.isdigit():
                card.update(name=label(name) or key,total=int(total),used=int(used))
        for slot, pid, used in query('compute-apps=gpu_bus_id,pid,used_gpu_memory'):
            if used.isdigit() and pci(slot) in cards:
                by_pid[pid][pci(slot)] = (int(used),0,False)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return by_pid


def memory_kib(fields, prefix, region):
    total = 0
    for key,value in fields.items():
        if not re.fullmatch('drm-'+prefix+'-(?:'+region+r')\d*',key):
            continue
        m = re.fullmatch(r'(\d+)\s*(B|KiB|MiB)?',value)
        if m:
            n = int(m[1])
            total += n*1024 if m[2]=='MiB' else n if m[2]=='KiB' else n//1024
    return total


def clients(pid, seen):
    # A DRM client may have multiple file descriptors and may be inherited.
    totals = defaultdict(lambda:[0,0,False])
    try:
        for fd in (pid/'fdinfo').iterdir():
            data = read(fd,16384)
            if 'drm-pdev:' not in data:
                continue
            fields = dict(re.findall(r'^(drm-[\w-]+):[ \t]*(.*)$',data,re.M))
            slot, client = fields.get('drm-pdev'),fields.get('drm-client-id')
            if not slot or not client or (slot,client) in seen:
                continue
            seen.add((slot,client))
            prefix = 'resident' if any(k.startswith('drm-resident-') for k in fields) else 'memory'
            vram = memory_kib(fields,prefix,'vram|local')
            shared = memory_kib(fields,prefix,'gtt|system')
            if not (vram or shared):
                continue
            result = totals[slot]
            result[0] += vram
            result[1] += shared
            result[2] |= prefix!='resident'
    except OSError:
        pass
    return {slot:((v+1023)//1024,(s+1023)//1024,estimated)
            for slot,(v,s,estimated) in totals.items()}


def option(args, *names):
    for i,arg in enumerate(args):
        key, sep, value = arg.partition('=')
        if key in names:
            return value if sep else args[i+1] if i+1<len(args) else ''
    return ''


def workers():
    for pid in PROC.glob('[0-9]*'):
        try:
            if pid.stat().st_uid != os.getuid():
                continue
        except OSError:
            continue
        comm = read(pid/'comm',64).lower()
        if not comm.startswith(('llama-server','llama-cli','ollama','llmworker','lmstudio','llmster','lms-runtime')):
            continue
        args = read(pid/'cmdline').split('\0')
        model = option(args,'-m','--model')
        alias = option(args,'-a','--alias')
        if not model and not alias and comm.startswith(('llmworker','lms-runtime','lmstudio')):
            mapped = re.search(r'/([^/\n]+)\.gguf$',read(pid/'maps',2**20),re.M | re.I)
            if mapped:
                model = mapped[1]
        name = label(Path(alias or model).name.removesuffix('.gguf'))
        if not name:
            continue
        if name.startswith('sha256-'):
            name = 'Ollama · '+name[7:19]
        status = read(pid/'status')
        rss = re.search(r'^VmRSS:\s+(\d+)',status,re.M)
        only_cpu = (option(args,'--device','-dev')=='none' or
                    option(args,'--n-gpu-layers','--gpu-layers','-ngl')=='0')
        if status:
            single = option(args,'--split-mode','-sm')=='none'
            yield pid,name,only_cpu,int(rss[1])//1024 if rss else None,single


def devices(rules, profiles):
    cards = {}
    inventory = gpus()
    for g in inventory:
        dev = (DRM/g['node']/'device').resolve()
        cards[g['pci']] = dict(slot=g['pci'],kind=gpu_kind(dev,g,rules),
                               name=gpu_name(g['chip'],read(dev/'revision'),g['name']) or g['pci'],
                               total=g['total'],used=g['used'],models=[])
    host = cpu()
    nv = nvidia(cards)
    seen = set()
    for pid,name,only_cpu,rss,single in workers():
        allocations = {} if only_cpu else clients(pid,seen)
        if not only_cpu:
            allocations.update(nv.get(pid.name,{}))
        role = profiles.get(name,{}).get('role')
        matches = [g['pci'] for g in inventory if g['chip']==rules.get(role,{}).get('chip')]
        # A single-device Vulkan worker also opens other render nodes to probe
        # them. A context there does not mean that a second model was loaded.
        if single and len(matches)==1 and matches[0] in allocations:
            allocations={matches[0]:allocations[matches[0]]}
        assigned = False
        for slot,(used,shared,estimated) in allocations.items():
            if slot in cards:
                cards[slot]['models'].append(dict(name=name,used=used,shared=shared,estimated=estimated))
                assigned = True
        if assigned:
            continue
        if only_cpu or role=='cpu' or not cards:
            host['models'].append(dict(name=name,used=rss,shared=0,estimated=False))
        elif len(matches)==1:
            cards[matches[0]]['models'].append(dict(name=name,used=None,shared=0,estimated=False))
    result = [*cards.values(),host]
    for card in result:
        card['models'].sort(key=lambda m:(-(m['used'] or 0),m['name']))
    return result
