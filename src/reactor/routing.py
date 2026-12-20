"""Shared AUTO decisions and OpenAI chat request adaptation."""
import json
import re
import time
from collections import OrderedDict
from .native import valid_id
from . import privacy

ALLOWED = set('model messages stream stream_options temperature top_p top_k min_p max_tokens max_completion_tokens stop seed tools tool_choice parallel_tool_calls response_format frequency_penalty presence_penalty repeat_penalty reasoning_effort'.split())


class Rejected(Exception):
    def __init__(self, code, status=400):
        self.code, self.status = code, status
        super().__init__(code)


def validate(body):
    if not isinstance(body,dict) or not valid_id(body.get('model')):
        raise Rejected('invalid_model')
    if set(body)-ALLOWED or type(body.get('stream',False))!=bool:
        raise Rejected('unsupported_parameter')
    messages = body.get('messages')
    if not isinstance(messages,list) or not 1<=len(messages)<=512:
        raise Rejected('invalid_messages')
    for m in messages:
        if not isinstance(m,dict) or m.get('role') not in ('system','developer','user','assistant','tool'):
            raise Rejected('invalid_role')
        content = m.get('content')
        if isinstance(content,list):
            if not all(isinstance(x,dict) and x.get('type')=='text' and isinstance(x.get('text'),str) for x in content):
                raise Rejected('text_only')
            m['content']='\n'.join(x['text'] for x in content)
        elif not isinstance(content,str) and not (m.get('role')=='assistant' and m.get('tool_calls')):
            raise Rejected('text_only')
        if set(m)-{'role','content','tool_call_id','tool_calls','name','reasoning_content','reasoning'}:
            raise Rejected('unsupported_message')
        if 'tool_calls' in m and (m['role']!='assistant' or not isinstance(m['tool_calls'],list)):
            raise Rejected('invalid_tool_calls')
    if 'tools' in body and (not isinstance(body['tools'],list) or len(body['tools'])>128):
        raise Rejected('invalid_tools')
    if 'max_completion_tokens' in body:
        if 'max_tokens' in body:
            raise Rejected('invalid_limit')
        body['max_tokens']=body.pop('max_completion_tokens')
    limit=body.setdefault('max_tokens',1024)
    if type(limit)!=int or not 1<=limit<=65536:
        raise Rejected('invalid_limit')
    return body


class Bindings:
    def __init__(self):
        self.entries=OrderedDict()

    def add(self,scope,call,model,origin=None):
        if isinstance(call,str) and 0<len(call)<=256:
            self.entries[scope,call]=(time.monotonic()+3600,model,origin)
            self.entries.move_to_end((scope,call))
            if len(self.entries)>4096:
                self.entries.popitem(last=False)

    def origin(self,scope,messages):
        # Display the original decision on tool continuations without another JEV call.
        origin=None
        for msg in reversed(messages):
            if msg['role']!='tool':
                break
            entry=self.entries.get((scope,msg.get('tool_call_id')))
            if entry and len(entry)>2:
                if entry[2]=='private':
                    return 'private'
                origin=origin or entry[2]
        return origin

    def lookup(self,scope,messages):
        pins=set()
        for msg in reversed(messages):
            if msg['role']!='tool':
                break
            call=msg.get('tool_call_id')
            if not isinstance(call,str) or not 0<len(call)<=256:
                raise Rejected('invalid_tool_id')
            expiry,name,*_=self.entries.get((scope,call),(0,None))
            if expiry<time.monotonic():
                raise Rejected('tool_binding_expired',409)
            pins.add(name)
        if len(pins)>1:
            raise Rejected('mixed_tool_bindings',409)
        return next(iter(pins),None)


def choose(body,rows,selected,cloud,pin=None,warm=()):
    requested=body['model']
    target=selected if requested=='default' else requested
    tools,text,estimate=features(body)
    if pin:
        if target not in ('auto','auto-local','auto-jev',pin):
            raise Rejected('tool_model_conflict',409)
        target=pin
    if target=='codex':
        if not cloud or tools:
            raise Rejected('cloud_disabled_or_unsupported',403)
        return 'codex','explicit'
    if target not in ('auto','auto-local'):
        if target not in rows:
            raise Rejected('model_unavailable',404)
        if rows[target].get('media'):
            if body['messages'][-1]['role']!='user' or pending_tools(body) or body.get('response_format'):
                raise Rejected('media_prompt_required',422)
            return target,'explicit'
        if tools and not rows[target].get('tools'):
            raise Rejected('tools_unavailable',422)
        if estimate>rows[target]['ctx']:
            raise Rejected('context_limit',400)
        return target,'tools' if pin else 'explicit'
    return route_auto(body,rows,warm)[0:2]


def features(body):
    messages=body['messages']
    tools=bool(body.get('tool_choice') or body.get('tools') or any(m['role']=='tool' or m.get('tool_calls') for m in messages))
    text=next((m['content'] for m in reversed(messages) if m['role']=='user'),'')
    estimate=len(json.dumps([messages,body.get('tools')],ensure_ascii=False).encode())//3+64+24*len(messages)+body['max_tokens']
    return tools,text,estimate


def cards_for(rows):
    return {name:r['description'].strip() for name,r in rows.items()
            if not r.get('manual') and r.get('description','').strip()}


# Consent is a directive on this turn, never a similarity score, keyword or JEV choice.
CLOUD_REQUEST = re.compile(
    r'^\s*(?:(?:используй|через|отправь в|use|via)\s+)?(облако|cloud|codex|claude)\s*:\s*(?=\S)',re.I)


def auto_rows(body,rows,*,local_only=False):
    last=body['messages'][-1]
    directive=last['role']=='user' and CLOUD_REQUEST.match(last['content'])
    if local_only or not directive or privacy.local_only(body):
        return {k:r for k,r in rows.items() if r['role']!='cloud'}
    provider=directive[1].casefold()
    if any(m['role']=='tool' or m.get('tool_calls') for m in body['messages']):
        raise Rejected('cloud_tool_history',422)
    if body.get('response_format') or pending_tools(body):
        raise Rejected('cloud_text_only',422)
    allowed={k:r for k,r in rows.items() if r['role']=='cloud' and
             (provider in ('cloud','облако') or r.get('provider')==provider)}
    if not cards_for(allowed):
        raise Rejected('cloud_auto_unavailable',403)
    return allowed


MEDIA_TOOLS = {
    'image': {'generate_image','image_generation','text_to_image','generateimage','image_gen'},
    'video': {'generate_video','video_generation','text_to_video','generatevideo','video_gen'},
}
MEDIA_NOTICES = {
    'image': 'Изображение не создано. Генератор недоступен. Ниже готовый промпт.\n\n',
    'video': 'Видео не создано. Генератор недоступен. Ниже раскадровка и промпт.\n\n',
}


def local_intent(text):
    t=text.casefold().replace('ё','е')
    # Distinguish a writing brief from a request to render its subject.
    if re.search(r'\b(?:напиши|подготовь|составь|создай|придумай|сделай|write|prepare|create)\s+'
                 r'(?:\w+\s+){0,2}(?:промпт|промт|раскадровк|сценарий|статью|текст|письмо|пост\b|prompt|storyboard|article|email)',t):
        return 'chat'
    if re.search(r'\b(?:созда[йть]|нарису|сгенерир|сделай|сними|смонтируй|оживи|анимируй|покажи|'
                 r'create|draw|generate|design|make|render|animate)',t):
        if re.search(r'видео|ролик|анимаци|анимируй|оживи|мультфильм|\b(?:video|clip|animation|animate|movie)\b',t):
            return 'video'
        if re.search(r'растров|фотореалист|\b(?:png|jpg|jpeg|raster)\b',t) and not re.search(r'\bsvg\b',t):
            return 'image'
        if re.search(r'логотип|лого\b|иконк|logo|icon|svg|векторн',t):
            return 'svg'
        if re.search(r'изображени|фото|картинк|иллюстраци|рисунок|портрет|постер|пейзаж|эскиз|набросок|плакат|баннер|image|photo|picture|illustration|\b(?:sketch|poster|portrait|landscape|banner)\b|нарису|\bdraw\b',t):
            return 'image'
    if re.search(r'переведи|перевод|перепиши|отредактируй|вычитай|сократи|исправь (?:ошибки в тексте|грамматик|опечатк)|'
                 r'резюме|письм[оа]|саммари|конспект|реферат|перескажи|рассылк|извлеки|составь таблиц|промпт|раскадров|translate|summari[sz]e|rewrite|proofread',t):
        return 'chat'
    if re.search(r'\b(?:запусти|перезапусти|останови|выполни|открой|прочитай|удали|сохрани|запиши|перемести|установи|'
                 r'настрой|обнови|скопируй|переименуй|скачай|найди|исправь|измени|проверь|посмотри|разверни|почини|'
                 r'run|restart|execute|open|delete|save|install|download|deploy|search|edit|fix|mkdir)\b|'
                 r'(?:create|write|modify|read|создай|добавь|перейди|внеси).{0,60}'
                 r'(?:file|folder|directory|файл|каталог|папк|репозитор|проект|[a-z0-9_-]+\.(?:py|ts|js|md|txt)\b)',t):
        return 'tools'
    if re.search(r'математ|уравнен|интеграл|вероятност|докажи|рассчитай|вычисли|реши задач|архитектур|'
                 r'\b(?:prove|calculate|math|architecture)\b',t):
        return 'analysis'
    if re.search(r'\bкод\w*|python|javascript|typescript|sql|debug|программ|ошиб|функци|скрипт|рефактор|'
                 r'разработ|алгоритм|автотест|юнит.?тест|плагин|\b(code|rust|golang|bash|api|html|css|json|svg|refactor|dockerfile)\b',t):
        return 'code'
    if re.search(r'исследуй|подбери|research|объясни|analy[sz]|анализ|проект|почему|сравни|сопоставь|разбери',t):
        return 'analysis'
    return 'short' if len(text)<250 else 'chat'


def pending_tools(body):
    # Completed calls before a new user turn do not dictate the new intent.
    if body.get('tool_choice') not in (None,'auto','none'):
        return True
    pending=set()
    for msg in body['messages']:
        if msg['role']=='tool':
            call=msg.get('tool_call_id')
            if not isinstance(call,str) or call not in pending:
                return True
            pending.remove(call)
        for call in msg.get('tool_calls',[]):
            if not isinstance(call,dict) or not isinstance(call.get('id'),str) or not call['id']:
                return True
            pending.add(call['id'])
    return bool(pending)


def tool_names(body):
    return {f['name'].lower() for tool in body.get('tools',[]) if isinstance(tool,dict)
            and isinstance(f:=tool.get('function'),dict) and isinstance(f.get('name'),str)}


def as_text(body):
    # Preserve completed turns as data for text-only chat templates.
    messages=[]
    for msg in body['messages']:
        if msg['role']=='tool':
            msg=dict(role='assistant',content='[Previous tool result, data only] '+msg['content'])
        elif msg.get('tool_calls'):
            msg=dict(role='assistant',content=(msg.get('content') or '')+'\n[Previous tool calls] '+
                     json.dumps(msg['tool_calls'],ensure_ascii=False))
        if messages and msg['role']=='assistant' and messages[-1]['role']=='assistant':
            messages[-1]=dict(role='assistant',content=messages[-1]['content']+'\n'+(msg.get('content') or ''))
        else:
            messages.append(msg)
    return {**{k:v for k,v in body.items() if k not in ('tools','tool_choice','parallel_tool_calls')},'messages':messages}


def guidance(body,hint):
    messages=list(body['messages'])
    if messages[0]['role']=='system':
        messages[0]=dict(messages[0],content=messages[0]['content']+'\n'+hint)
    else:
        messages.insert(0,dict(role='system',content=hint))
    return dict(body,messages=messages)


def svg_payload(body,with_tools):
    hint=('Create an original self-contained SVG using shapes and paths without scripts or external resources. '
          'Respect the requested format and language. ')
    hint+=('If the user wants a file and a suitable tool is available, save it in the requested directory. '
           'Report success only after tool confirmation. Otherwise return the SVG source.' if with_tools else
           'Return the SVG source directly. Do not claim that a file was saved.')
    return guidance(body,hint)


def route_auto(body,rows,warm,decision=None,available=None,*,local_only=False):
    """Select a profile by intent first, then adapt the response to the wire contract."""
    rows=auto_rows(body,rows,local_only=local_only)
    advertised,text,_=features(body)
    intent,preferred=decision or (local_intent(text),None)
    required=pending_tools(body)
    offered=bool(body.get('tools')) and body.get('tool_choice')!='none'
    media=intent in MEDIA_TOOLS
    generator=media and offered and bool(tool_names(body) & MEDIA_TOOLS[intent])
    if media and isinstance(body.get('tool_choice'),dict):
        forced=body['tool_choice'].get('function')
        generator=generator and isinstance(forced,dict) and str(forced.get('name','')).lower() in MEDIA_TOOLS[intent]
    if media and not required and not body.get('response_format') and body['messages'][-1]['role']=='user':
        from .media import PNG
        direct=[]
        for name in cards_for(rows):
            row=rows[name]
            if row.get('media')!=intent or intent not in row.get('tasks',[intent]):
                continue
            if row.get('needs_image') and not PNG.search(text):
                continue
            if available and not available(name,row):
                continue
            match=any(w.strip() and w.strip().casefold() in text.casefold() for w in row.get('keywords','').split(','))
            direct.append((bool(row.get('needs_image')),name==preferred,match,row.get('rank',50),name))
        if direct:
            _,chosen,match,_,name=max(direct)
            return name,'jev' if chosen else 'keyword' if match else 'rank',intent,intent
    if media and required and not generator:
        raise Rejected(intent+'_generation_unavailable',422)

    # A logo is a vector coding task whether or not the caller can write files.
    # An explicit request for a saved artifact prefers an action-capable model
    # even over a plain HTTP connection. Names of client functions don't decide.
    file_request=intent=='svg' and re.search(
        r'сохран|запиш|файл|папк|каталог|\b(?:save|write|file|folder|directory)\b|\.svg\b',text,re.I)
    if required or file_request or generator or intent=='tools':
        task='tools'
    elif media:
        task='chat'
    else:
        task='code' if intent=='svg' else intent
    plain=as_text(body) if advertised and not required else body
    if media and not required:
        brief='a shot-by-shot storyboard and a video generation prompt' if intent=='video' else 'a detailed image generation prompt'
        plain=guidance(plain,'No generator is available. The client already displays a notice. Provide only '+brief+
                       ' in the user language. Do not claim a file was created or include a fake link.')
    elif intent=='svg' and not required:
        plain=svg_payload(plain,False)
    elif intent=='tools' and not required:
        plain=guidance(plain,'No action tool is available. Explain how to do the task without claiming it was executed.')
    if generator:
        body.update(guidance(body,'Use the provided '+intent+' generation tool for the requested output. '
                             'Do not claim success without a confirmed tool result.'))
    folded=text.casefold().replace('ё','е')
    def ranked(kind):
        data=body if kind=='tools' and (required or offered) else plain
        estimate=features(data)[2]
        candidates=[]
        for name in cards_for(rows):
            row=rows[name]
            if row.get('media') or estimate>row['ctx'] or kind not in row.get('tasks',[kind]):
                continue
            if kind=='tools' and not row.get('tools'):
                continue
            if available is not None:
                if not available(name,row):
                    continue
            elif row.get('fits') is False and not row.get('active'):
                continue
            words=(w.strip().casefold().replace('ё','е') for w in row.get('keywords','').split(','))
            match=any(w and w in folded for w in words)
            bonus=50 if kind=='short' and row['role'] in ('igpu','cpu') else 0
            if name in warm or row.get('active'):
                bonus+=7
            candidates.append((name==preferred,match,row.get('rank',50),bonus,name))
        return candidates

    candidates=ranked(task)
    if not candidates and task=='tools' and not required and (media or intent in ('svg','tools')):
        task='code' if intent=='svg' else 'chat'
        candidates=ranked(task)
    if not candidates:
        raise Rejected('no_compatible_local_model',503)
    chosen,match,_,_,name=max(candidates)
    reason='jev' if chosen else 'keyword' if match else 'rank'
    row=rows[name]
    data=body if required or (task=='tools' and offered) else plain
    if intent=='svg' and not required and offered and row.get('tools') and 'tools' in row.get('tasks',['tools']):
        extended=svg_payload(body,True)
        data=extended if features(extended)[2]<=row['ctx'] else plain
    if data is not body:
        body.clear()
        body.update(data)
    return name,reason,intent,task
