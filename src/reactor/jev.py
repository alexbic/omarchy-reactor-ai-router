"""Opt-in TypeSafe selector. Only the caller may dispatch work to a model."""
import asyncio
import json
import re
import secrets
import time

import aiohttp

from . import privacy

URL = 'https://api.typesafe.ai/v1/systemone'
MODEL = 'jev-1.14.0'
MAX_BYTES = 32768
PAUSES = {'balance': 900, 'auth': 900, 'limit': 60, 'offline': 60, 'invalid': 60}


INTENTS = {
    'short': 'Brief factual question, greeting or simple reply.',
    'chat': 'Drafting, editing, summarizing or translating text, writing a prompt or storyboard, or conversation.',
    'analysis': 'Reasoning, investigation of supplied information, comparisons or math.',
    'code': 'Explain, review or write source code in the reply.',
    'tools': 'An action in the environment, such as reading or changing files, running commands or looking up live data.',
    'svg': 'Create a logo, vector icon, diagram or SVG artwork that can be represented with vector paths.',
    'image': 'Produce a still photo or raster illustration with an image generator.',
    'video': 'Produce moving footage, an animation or a video clip with a video generator.',
}


def payload(text, cards):
    # Make a bounded copy before slicing. Nothing from this copy is ever
    # substituted into a user message or a tool call.
    if privacy.sensitive(text) or any(privacy.sensitive(v,card=True) for v in cards.values()):
        raise ValueError('local_only')
    task, *descriptions = privacy.masked_copy([text, *cards.values()])
    questions = {'intent': dict(type='choice',
        instructions='What result is the user requesting in `task`?',
        criteria=INTENTS)}
    if len(cards) > 1:
        questions['fit'] = dict(type='choice',
            instructions='Which specialization best matches the requested work in `task`? Choose by the intended result.',
            criteria=dict(zip(cards,descriptions)))
    return dict(model=MODEL, state={'task': task[:2048]}, questions=questions)


def selected(answer, options):
    choice=answer['choice']
    probs=answer['probabilities']
    def probability(v):
        return type(v) in (int,float) and 0 <= v <= 1
    if (answer['type']!='choice' or choice not in options
            or not isinstance(probs,dict) or probs.keys()!=options.keys()
            or not all(map(probability,probs.values())) or abs(sum(probs.values())-1) > .01
            or probs[choice]!=max(probs.values()) or not probability(answer['confidence'])):
        raise ValueError('invalid decision')
    return choice


def parse(raw, cards):
    result=json.loads(raw)
    if result['model'] != MODEL:
        raise ValueError('invalid model')
    answers=result['answers']
    intent=selected(answers['intent'],INTENTS)
    preferred=selected(answers['fit'],cards) if len(cards)>1 else next(iter(cards))
    return (intent,preferred)


class Selector:
    def __init__(self, path):
        self.path=path
        self.until=0
        self.failure=''
        self.busy=False

    def key(self):
        try:
            if self.path.stat().st_mode & 0o077 or self.path.stat().st_size>512:
                return None
            value=self.path.read_text().strip()
            if re.fullmatch(r'[a-zA-Z0-9_.=-]{16,512}',value):
                return value
        except (OSError, UnicodeError):
            pass
        return None

    def status(self):
        if not self.key():
            return 'missing'
        if self.until>time.monotonic():
            return self.failure
        return 'ready'

    def retry(self):
        self.until=0

    def pause(self, reason):
        self.failure=reason
        self.until=time.monotonic()+PAUSES[reason]
        return None,reason

    async def pick(self, session, text, cards):
        # Never queue paid calls during a slow request, including half-open recovery.
        if self.busy:
            return None,'busy'
        if not cards or not text.strip() or not all(cards.values()):
            return None,'rules'
        aliases={'candidate_'+secrets.token_hex(8):name for name in cards}
        public={alias:cards[name] for alias,name in aliases.items()}
        try:
            request=payload(text,public)
        except ValueError:
            # A local decision, not a provider outage. Never retry externally.
            return None,'private'
        status=self.status()
        if status!='ready':
            return None,status
        key=self.key()
        if not key:
            return None,'missing'
        self.busy=True
        try:
            async with asyncio.timeout(3):
                async with session.post(URL,json=request,allow_redirects=False,
                        headers={'Authorization':'Bearer '+key,'Accept-Encoding':'identity'},
                        auto_decompress=False) as res:
                    if res.status!=200:
                        error={401:'auth',403:'auth',402:'balance',429:'limit'}
                        return self.pause(error.get(res.status,'offline'))
                    if res.content_type!='application/json':
                        return self.pause('invalid')
                    raw=bytearray()
                    async for chunk in res.content.iter_chunked(4096):
                        raw.extend(chunk)
                        if len(raw)>MAX_BYTES:
                            return self.pause('invalid')
                    intent,alias=parse(raw,public)
                    return (intent,aliases[alias]),'jev'
        except (OSError,TimeoutError,aiohttp.ClientError):
            return self.pause('offline')
        except (KeyError,TypeError,ValueError,RecursionError,OverflowError):
            return self.pause('invalid')
        finally:
            self.busy=False
