"""The same model IDs and limits for OpenAI clients, Omarchy and Pi."""


def route_target(model):
    if model['id'] == 'auto':
        return 'auto'
    if model.get('role') != 'cloud':
        return 'local'
    provider = (model.get('provider') or 'cloud').lower()
    return {'anthropic': 'claude', 'openai-codex': 'codex'}.get(provider, provider)


def route_label(model):
    return 'reactor -> ' + route_target(model)


def catalog(models, codex=False):
    models = list(models)
    eligible = [m for m in models if m['policy']['enabled'] and m['policy']['description'].strip()]
    # AUTO is local by default. A larger window behind a cloud directive
    # cannot be used to fit an ordinary Pi conversation.
    local = [m for m in eligible if m.get('role') not in ('cloud','media')]
    tools = [m for m in local if m['tools'] and 'tools' in m['policy']['tasks']]
    auto = dict(id='auto', role='router', tools=bool(tools),
                ctx=max((m['ctx'] for m in local), default=8192))
    entries = [auto, *models]
    if codex:
        entries.append(dict(id='codex', role='cloud', provider='codex', ctx=32768, tools=False))
    return entries
