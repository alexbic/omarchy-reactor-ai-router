"""Private per-model policy overrides, independent of the launcher configuration."""
import hashlib
import json
from .native import atomic,valid_id
from .routing import Rejected

TEXT_TASKS=('short','chat','code','analysis','tools')
TASKS=TEXT_TASKS+('image','video')


def checked(value):
    fields={'description','enabled','priority','tasks','keywords'}
    if not isinstance(value,dict) or set(value)!=fields:
        raise Rejected('invalid_preferences')
    if type(value['enabled'])!=bool or type(value['priority'])!=int or not 0<=value['priority']<=100:
        raise Rejected('invalid_priority')
    tasks=value['tasks']
    if not isinstance(tasks,list) or len(tasks)>len(TASKS) or not all(t in TASKS for t in tasks):
        raise Rejected('invalid_tasks')
    if len(set(tasks))!=len(tasks) or (value['enabled'] and not tasks):
        raise Rejected('empty_tasks')
    for key,limit in [('description',320),('keywords',160)]:
        field=value[key]
        if not isinstance(field,str) or len(field)>limit or any(ord(c)<32 for c in field):
            raise Rejected('invalid_text')
    if value['enabled'] and not value['description'].strip():
        raise Rejected('missing_description')
    return value


class Preferences:
    def __init__(self,path):
        self.path=path
        self.saved={}

    def load(self):
        if self.path.exists():
            raw=json.loads(self.path.read_text())
            if not isinstance(raw,dict) or not all(valid_id(k) for k in raw):
                raise ValueError('invalid AUTO preferences')
            for value in raw.values():
                # An empty description used to be valid even with AUTO enabled.
                if isinstance(value,dict) and value.get('enabled') is True and isinstance(value.get('description'),str) and not value['description'].strip():
                    value['enabled']=False
            self.saved={k:checked(v) for k,v in raw.items()}

    def get(self,row):
        name=row['id']
        description=row.get('description','').strip()
        default=dict(description=description,enabled=bool(description) and not row.get('manual',False),
                     priority=row.get('rank',50),keywords=row.get('keywords',''),
                     tasks=[row['media']] if row.get('media') else [t for t in TEXT_TASKS if t!='tools' or row.get('tools')])
        pref=self.saved.get(name,default)
        revision=hashlib.sha256(json.dumps(pref,sort_keys=True).encode()).hexdigest()[:16]
        return dict(pref,revision=revision)

    def save(self,rows,change):
        if not isinstance(change,dict) or not valid_id(change.get('id')) or change['id'] not in rows:
            raise Rejected('unknown_model')
        name=change['id']
        row=rows[name]
        if self.get(row)['revision']!=change.get('revision'):
            raise Rejected('policy_changed',409)
        new=self.saved.copy()
        if change.get('reset') is True:
            new.pop(name,None)
        else:
            value=checked(change.get('policy'))
            if row.get('media'):
                if value['tasks'] != [row['media']]:
                    raise Rejected('invalid_tasks')
            elif any(t not in TEXT_TASKS for t in value['tasks']):
                raise Rejected('invalid_tasks')
            if 'tools' in value['tasks'] and not row.get('tools'):
                raise Rejected('tools_unavailable')
            new[name]=value
        atomic(self.path,json.dumps(new,ensure_ascii=False,indent=2)+'\n')
        self.saved=new

    def apply(self,rows):
        result={}
        for name,row in rows.items():
            p=self.get(row)
            result[name]=dict(row,manual=not p['enabled'],rank=p['priority'],
                              tasks=p['tasks'],keywords=p['keywords'],description=p['description'])
        return result
