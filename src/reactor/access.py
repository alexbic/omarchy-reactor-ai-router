"""Local application tokens. Only high-entropy token digests leave reactorctl."""
import hashlib
import hmac
import json
import re

from .native import atomic
from .routing import Rejected


class Tokens:
    def __init__(self,path):
        self.path=path
        self.items={}

    def load(self):
        if self.path.exists():
            saved=json.loads(self.path.read_text())
            if not isinstance(saved,list) or len(saved)>16 or not all(
                    isinstance(v,str) and re.fullmatch('[0-9a-f]{64}',v) for v in saved):
                raise ValueError('invalid token store')
            self.items={v[:12]:v for v in saved}

    def update(self,action,value):
        updated=self.items.copy()
        if action=='token-add':
            if not re.fullmatch('[0-9a-f]{64}',value) or value[:12] in updated or len(updated)>=16:
                raise Rejected('invalid_token_or_limit')
            updated[value[:12]]=value
        elif action=='token-revoke' and value in updated:
            del updated[value]
        else:
            raise Rejected('unknown_token')
        atomic(self.path,json.dumps(list(updated.values()))+'\n')
        self.items=updated

    def authorize(self,header):
        if header.startswith(b'Bearer rct_'):
            digest=hashlib.sha256(header[7:]).hexdigest()
            if hmac.compare_digest(self.items.get(digest[:12],''),digest):
                return 'client-'+digest[:12]
        raise Rejected('unauthorized',401)
