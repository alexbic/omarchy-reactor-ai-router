"""Stateless Responses adapter. All inference goes through Reactor.chat."""
import json
import re
import time

from aiohttp import web

from .routing import Rejected

PATH = '/v1/responses'
OPTIONS = web.RequestKey('reactor.responses.options',dict)
OPEN_STREAM = web.RequestKey('reactor.responses.stream',object)
FIELDS = set('model input instructions stream store previous_response_id tools tool_choice '
             'parallel_tool_calls max_output_tokens temperature top_p text reasoning include '
             'truncation metadata service_tier prompt_cache_key prompt_cache_retention '
             'safety_identifier stream_options background user'.split())


def string(value):
    if not isinstance(value, str):
        raise Rejected('invalid_input')
    return value


def content(value):
    if isinstance(value, str):
        return value
    if not isinstance(value, list) or not value:
        raise Rejected('invalid_input')
    parts = []
    for part in value:
        if not isinstance(part, dict) or part.get('type') not in ('input_text', 'output_text', 'text'):
            raise Rejected('text_only', 422)
        parts.append(string(part.get('text')))
    return '\n'.join(parts)


def name(value):
    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', string(value)):
        raise Rejected('invalid_function_name')
    return value


def messages(data):
    result = []
    if data.get('instructions') is not None:
        result.append(dict(role='system', content=string(data['instructions'])))
    items = data.get('input')
    if isinstance(items, str):
        items = [dict(role='user', content=items)]
    if not isinstance(items, list) or not 1 <= len(items) <= 512:
        raise Rejected('invalid_input')
    for item in items:
        if not isinstance(item, dict):
            raise Rejected('invalid_input')
        kind = item.get('type', 'message')
        if kind == 'message':
            if item.get('role') not in ('user','assistant','developer','system'):
                raise Rejected('invalid_role')
            result.append(dict(role=item['role'], content=content(item.get('content'))))
        elif kind in ('function_call', 'function_call_output'):
            call = string(item.get('call_id'))
            if not 1 <= len(call) <= 256:
                raise Rejected('invalid_tool_id')
            if kind == 'function_call_output':
                result.append(dict(role='tool', tool_call_id=call, content=content(item.get('output'))))
            else:
                fn = dict(name=name(item.get('name')), arguments=string(item.get('arguments')))
                if not result or result[-1]['role'] != 'assistant':
                    result.append(dict(role='assistant', content=''))
                result[-1].setdefault('tool_calls', []).append(dict(type='function', id=call, function=fn))
        else:
            raise Rejected('unsupported_input_item', 422)
    return result


def to_chat(data):
    if not isinstance(data, dict) or set(data)-FIELDS:
        raise Rejected('unsupported_parameter')
    if (data.get('previous_response_id') is not None or data.get('store',False) is not False
            or data.get('background',False) is not False or data.get('truncation','disabled') != 'disabled'):
        raise Rejected('stateless_only', 422)
    body = {k:data[k] for k in ('model','stream','temperature','top_p') if data.get(k) is not None}
    body['messages'] = messages(data)
    if data.get('max_output_tokens') is not None:
        body['max_tokens'] = data['max_output_tokens']
    tools = data.get('tools', [])
    if not isinstance(tools, list) or len(tools)>128:
        raise Rejected('invalid_tools')
    for tool in tools:
        if not isinstance(tool, dict) or tool.get('type') != 'function':
            raise Rejected('unsupported_tool', 422)
        fn = {k:tool[k] for k in ('description','parameters','strict') if tool.get(k) is not None}
        fn['name'] = name(tool.get('name'))
        body.setdefault('tools', []).append(dict(type='function', function=fn))
    choice = data.get('tool_choice','auto')
    if isinstance(choice, dict) and choice.get('type') == 'function':
        choice = dict(type='function', function=dict(name=name(choice.get('name'))))
        if not any(t['name'] == choice['function']['name'] for t in tools):
            raise Rejected('unknown_tool')
    elif choice not in ('auto','none','required',None) or (not tools and choice == 'required'):
        raise Rejected('unsupported_tool_choice')
    if tools:
        body['tool_choice'] = choice or 'auto'
        if 'parallel_tool_calls' in data:
            if type(data['parallel_tool_calls']) != bool:
                raise Rejected('invalid_parallel_tool_calls')
            body['parallel_tool_calls'] = data['parallel_tool_calls']
    if data.get('reasoning') is not None:
        if not isinstance(data['reasoning'],dict):
            raise Rejected('invalid_reasoning')
        if data['reasoning'].get('effort'):
            body['reasoning_effort'] = string(data['reasoning']['effort'])
    if data.get('text') is not None:
        if not isinstance(data['text'],dict):
            raise Rejected('invalid_text_format')
        fmt = data['text'].get('format', {'type':'text'})
        if not isinstance(fmt,dict) or fmt.get('type') not in ('text','json_object','json_schema'):
            raise Rejected('unsupported_text_format')
        if fmt['type']=='json_schema':
            if not isinstance(fmt.get('schema'),dict):
                raise Rejected('invalid_schema')
            body['response_format'] = dict(type='json_schema', json_schema={k:v for k,v in fmt.items() if k!='type'})
        elif fmt['type']=='json_object':
            body['response_format'] = dict(type='json_object')
    if body.get('stream'):
        body['stream_options'] = {'include_usage':True}
    return body


def usage(data):
    src = data.get('prompt_tokens',0)
    out = data.get('completion_tokens',0)
    return dict(input_tokens=src, output_tokens=out, total_tokens=data.get('total_tokens',src+out),
                input_tokens_details={'cached_tokens':(data.get('prompt_tokens_details') or {}).get('cached_tokens',0)},
                output_tokens_details={'reasoning_tokens':(data.get('completion_tokens_details') or {}).get('reasoning_tokens',0)})


class Response:
    """Accumulate one output while emitting typed events, including interleaved function arguments."""
    def __init__(self, headers, request=None):
        self.rid = headers['X-Reactor-Request']
        self.data = dict(id='resp_'+self.rid, object='response', created_at=int(time.time()),
                         model=headers['X-Reactor-Model'], status='in_progress', output=[],
                         error=None, incomplete_details=None, usage=None, store=False,
                         parallel_tool_calls=True, tool_choice='auto', tools=[], metadata={})
        if isinstance(request, dict):
            for field in ('parallel_tool_calls','tool_choice','tools','max_output_tokens','instructions',
                          'temperature','top_p','metadata','text'):
                if request.get(field) is not None:
                    self.data[field] = request[field]
        self.seq = 0
        self.calls = {}
        self.message = None
        self.finish = None
        self.size = 0

    def event(self, kind, **values):
        kind = 'response.'+kind
        obj = dict(type=kind, sequence_number=self.seq, **values)
        self.seq += 1
        return ('event: '+kind+'\ndata: '+json.dumps(obj, ensure_ascii=False, separators=(',',':'))+'\n\n').encode()

    def push(self, chunk):
        if not self.seq:
            yield self.event('created', response=self.data)
            yield self.event('in_progress', response=self.data)
        if chunk.get('usage'):
            self.data['usage'] = usage(chunk['usage'])
        output = self.data['output']
        for choice in chunk.get('choices', []):
            if choice.get('index',0) != 0:
                continue
            self.finish = choice.get('finish_reason') or self.finish
            msg = choice.get('message') or choice.get('delta') or {}
            text = msg.get('content')
            if text:
                if self.message is None:
                    self.message = len(output)
                    item = dict(type='message', id='msg_'+self.rid, role='assistant', status='in_progress', content=[])
                    output.append(item)
                    yield self.event('output_item.added', output_index=self.message, item=item)
                    part = dict(type='output_text', text='', annotations=[], logprobs=[])
                    item['content'].append(part)
                    yield self.event('content_part.added', output_index=self.message, item_id=item['id'], content_index=0, part=part)
                item = output[self.message]
                self.size += len(text)
                item['content'][0]['text'] += text
                yield self.event('output_text.delta', output_index=self.message, item_id=item['id'],
                                 content_index=0, delta=text, logprobs=[])
            for pos, call in enumerate(msg.get('tool_calls') or []):
                key = call.get('index',pos)
                fn = call.get('function',{})
                if key not in self.calls:
                    if not call.get('id') or not fn.get('name') or len(self.calls)>=128:
                        raise Rejected('invalid_upstream_tool_call',502)
                    index = len(output)
                    self.calls[key] = index
                    item = dict(type='function_call', id=f'fc_{self.rid}_{index}', call_id=call['id'],
                                name=fn['name'], arguments='', status='in_progress')
                    output.append(item)
                    yield self.event('output_item.added', output_index=index, item=item)
                index = self.calls[key]
                item = output[index]
                args = fn.get('arguments') or ''
                if args:
                    self.size += len(args)
                    item['arguments'] += args
                    yield self.event('function_call_arguments.delta', output_index=index, item_id=item['id'], delta=args)
            if self.size > 8*1024*1024:
                raise Rejected('response_too_large',502)

    def end(self):
        if self.finish in ('length','content_filter'):
            self.data['incomplete_details'] = dict(reason='max_output_tokens' if self.finish=='length' else self.finish)
            status = 'incomplete'
        elif not self.data['output'] or self.finish not in ('stop','tool_calls','function_call',None):
            raise Rejected('invalid_upstream_response',502)
        else:
            status = 'completed'
        for index,item in enumerate(self.data['output']):
            common = dict(output_index=index, item_id=item['id'])
            if item['type']=='message':
                part = item['content'][0]
                yield self.event('output_text.done', **common, content_index=0, text=part['text'], logprobs=[])
                yield self.event('content_part.done', **common, content_index=0, part=part)
            else:
                yield self.event('function_call_arguments.done', **common, arguments=item['arguments'], name=item['name'])
            item['status'] = status
            yield self.event('output_item.done', output_index=index, item=item)
        self.data['status'] = status
        yield self.event(status, response=self.data)


def reply(req, result, headers):
    if req is not None and req.path == PATH:
        response = Response(headers,req.get(OPTIONS))
        for _ in response.push(result):
            pass
        for _ in response.end():
            pass
        result = response.data
    return web.json_response(result, headers=headers)


class Stream:
    def __init__(self, req, headers):
        self.req = req
        self.response = Response(headers,req.get(OPTIONS)) if req.path==PATH else None
        self.wire = web.StreamResponse(headers={**headers,'Content-Type':'text/event-stream','Cache-Control':'no-cache'})

    async def write(self, chunk):
        if not self.wire.prepared:
            await self.wire.prepare(self.req)
            if self.response:
                self.req[OPEN_STREAM] = self
        if self.response:
            for event in self.response.push(chunk):
                await self.wire.write(event)
        else:
            await self.wire.write(('data: '+json.dumps(chunk,ensure_ascii=False,separators=(',',':'))+'\n\n').encode())

    async def fail(self, code):
        self.response.data.update(status='failed',error=dict(code='server_error',message=code))
        await self.wire.write(self.response.event('failed',response=self.response.data))
        await self.wire.write_eof()
        return self.wire

    async def close(self):
        if not self.wire.prepared:
            raise Rejected('stream_incomplete',502)
        if self.response:
            for event in self.response.end():
                await self.wire.write(event)
        else:
            await self.wire.write(b'data: [DONE]\n\n')
        await self.wire.write_eof()
        return self.wire
