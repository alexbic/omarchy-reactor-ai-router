"""Coordinate memory pressure between the native swap groups and Omarchy."""
import asyncio
import fcntl
import json
from pathlib import Path

from . import hardware, native
from .routing import Rejected


def idle(row):
    """Conservative preflight. Omarchy rechecks the hold atomically at stop."""
    name=row['id']
    try:
        hold=native.OM_STATE/'holds'/name
        if hold.exists():
            with hold.open('rb') as f:
                fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        clients=native.OM_STATE/'clients.json'
        if clients.exists() and json.loads(clients.read_text()).get('models',{}).get(name,0)>0:
            return False
        for table in ('tcp','tcp6'):
            path=Path('/proc/net')/table
            if not path.exists():
                continue
            for line in path.read_text().splitlines()[1:]:
                fields=line.split()
                if fields[3]=='01' and int(fields[1].split(':')[-1],16)==row['port']:
                    return False
        return True
    except (OSError,ValueError,IndexError,AttributeError,TypeError):
        return False


def placement(name,cards):
    """Return only unambiguous dedicated GPU placements from installed recipes."""
    try:
        data=json.loads((native.OM_STATE/'models'/(name+'.json')).read_text())
        if data['recipe_id']!=name:
            return None
        matches=[gpu for gpu in data['profile']['gpus'] if gpu['family']==data['gpu']]
        if len(matches)!=1 or matches[0].get('unified'):
            return None
        gpu=matches[0]
        node=Path(gpu['render_node']).name
        chosen=[g for g in cards if g['node']==node and g['pci']==gpu['pdev']]
        if len(chosen)!=1:
            return None
        size=int(data['variant']['peak_gpu_gib']*1024)
        return chosen[0]['pci'],size
    except (OSError,ValueError,KeyError,TypeError,OverflowError):
        return None


class Room:
    def __init__(self,pool,rows,active):
        self.pool,self.rows,self.active=pool,rows,active
        self.slots={}
        self.needed={}
        self.loaded={}
        self.cards={}
        if pool.omarchy or not any(r['role'] in ('omarchy','media') for r in rows.values()):
            return
        devices=native.gpus()
        for role,rule in pool.config.get('devices',{}).items():
            matches=[g for g in devices if g['chip']==rule['chip']]
            if len(matches)==1 and not rule.get('unified'):
                self.slots[role]=matches[0]['pci']
        for name,row in rows.items():
            if row.get('media') and 'gpu' in self.slots:
                # A separate engine cannot use llama-swap's implicit group eviction.
                self.slots[name]=self.slots['gpu']
                self.needed[name]=row['fileBytes']//1048576+2048
            if row['role']=='omarchy' and (info:=placement(name,devices)):
                self.slots[name],self.needed[name]=info

    def slot(self,row):
        return self.slots.get(row['id'] if row['role'] in ('omarchy','media') else row['role'])

    def busy(self,name):
        return any(v[0]==name for v in self.active.values())

    def measure(self):
        self.loaded.clear()
        self.cards.clear()
        if not self.needed:
            return
        for card in hardware.devices(self.pool.config.get('devices',{}),self.rows):
            slot=card.get('slot')
            if not slot or slot not in self.slots.values():
                continue
            self.cards[slot]=card
            for model in card['models']:
                name=model['name']
                row=self.rows.get(name)
                if (not row or self.slot(row)!=slot or self.busy(name) or not model['used']
                        or model['estimated']):
                    continue
                if row['role']=='omarchy' and (not row['active'] or not idle(row)):
                    continue
                if row['role']!='omarchy' and name not in self.pool.rows:
                    continue
                self.loaded[name]=model['used']

    def options(self,row):
        slot=self.slot(row)
        if not slot:
            return []
        return sorted(((size,name) for name,size in self.loaded.items()
                       if self.slot(self.rows[name])==slot and name!=row['id'] and not self.busy(name)
                       and (row['role'] in ('omarchy','media') or self.rows[name]['role']=='omarchy')),reverse=True)

    def fits(self,row,warm,credit=0):
        if row['role'] in ('omarchy','media'):
            card=self.cards.get(self.slot(row))
            if row.get('active') or not card or not card['total']:
                return True
            need=self.needed[row['id']]
            if row.get('media'):
                # Both media workers allow host offload. Leave space for active buffers.
                need=min(need,int(card['total']*0.85))
            return card['total']-card['used']+credit>=need
        if credit:
            return self.pool.can_load(row,warm,credit)
        return self.pool.can_load(row,warm)

    def possible(self,row,warm):
        if self.fits(row,warm):
            return True
        credit=sum(n for n,name in self.options(row)
                   if self.rows[name]['role']=='omarchy' or name in warm)
        return credit>0 and self.fits(row,warm,credit)

    async def ensure(self,row,warm,session):
        # llama-swap already replaces the idle member of a native swap group.
        if not self.needed or not self.slot(row):
            if not row.get('media') and not self.pool.can_load(row,warm):
                raise Rejected('memory_pressure',503)
            return
        if row['role'] not in ('omarchy','media') and self.fits(row,warm):
            return
        await asyncio.to_thread(self.measure)
        if self.fits(row,warm):
            return
        if not self.possible(row,warm):
            raise Rejected('memory_pressure',503)
        for size,name in self.options(row):
            if self.busy(name):
                continue
            other=self.rows[name]
            if other['role']=='omarchy':
                if not idle(other):
                    continue
                code,_=await native.run('systemd-run','--user','--quiet','--collect','--wait','--pipe',
                    '--property=RuntimeMaxSec=60','/usr/bin/omarchy-local-ai','stop','--unless-used',name,timeout=65)
                if code or native.omarchy_rows().get(name,{}).get('active'):
                    continue
            else:
                if name not in self.pool.rows or name not in warm:
                    continue
                async with session.post(self.pool.url+'/api/models/unload/'+name,
                                        headers=self.pool.headers(),allow_redirects=False,timeout=35) as res:
                    if res.status!=200:
                        continue
                warm.pop(name,None)
            for _ in range(20):
                await asyncio.sleep(.15)
                if row['role'] in ('omarchy','media'):
                    await asyncio.to_thread(self.measure)
                if self.fits(row,warm):
                    return
        raise Rejected('memory_pressure',503)
