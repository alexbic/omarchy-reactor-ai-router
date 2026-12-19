"""Local admission checks and a throwaway copy for the external selector.

Detection is a safety net. A local-only directive is authoritative independently
of the content. The caller's messages never need to be desanitized.
"""
import json
import re
import secrets
import string
import unicodedata
from urllib.parse import unquote


MAX_TEXT = 65_536
MAX_MATCHES = 4096

# Inspect values before truncation, including secrets embedded in JSON, CLI
# arguments or connection strings. Treat ambiguous values as local, not public.
_DATA = re.compile(
    r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff]|-----begin\b|\bbearer\s+\S+|\bbasic\s+[a-z0-9+/=]{12,}|'
    r'(?:passw(?:or)?d|pwd|парол[ья]|token|токен|secret(?:[ _-]?key)?|api[ _-]?key|'
    r'private[ _-]?key|access[ _-]?key|ключ(?: доступа| api)?|cookie|authorization|'
    r'session[ _-]?(?:id|key)|auth|pin(?:[ _-]?code)?|mnemonic|seed[ _-]?phrase|сид[ -]?фраза|client[ _-]?secret)'
    r"""["']?\s*(?:[:=]|\bis\b)\s*\S|"""
    r'(?:[?&](?:key|sig|jwt|pwd|code|auth|access|signature|x-amz-signature)=)|'
    r'\b(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|rct_|glpat-|akia|aiza)[a-z0-9_-]{8,}|'
    r'\beyj[a-z0-9_-]+\.[a-z0-9_-]+\.[a-z0-9_-]+|'
    r'\b(?:0x[a-f0-9]{40}|[a-f0-9]{64}|(?:bc1|tb1)[a-z0-9]{22,87}|[13][a-z0-9]{25,34}|'
    r'(?:xprv|yprv|zprv|tprv)[a-z0-9]{50,})\b|'
    r'\b[a-z0-9_-]{32,}\b|://[^/\s@]{1,256}@|'
    r'[^\s@]@[^\s@.]{1,128}\.[^\s@]|'
    r'\b(?:\d{1,3}\.){3}\d{1,3}\b|(?<!\w)(?:[0-9a-f]{0,4}:){2,}[0-9a-f:]{1,39}(?!\w)|'
    r'(?<!\d)(?:\+?\d[ ()-]{0,3}){10,19}(?!\d)|'
    r'(?:/home/|/users/|[a-z]:[\\/]users[\\/]|~[/\\]|/etc/|/root/|/run/secrets/)|'
    r'(?<!\w)\.(?:env|ssh|aws|gnupg|config|kube|netrc|npmrc|docker|bitcoin|ethereum)\b|'
    r'\b(?:wallet\.dat|id_rsa|id_ed25519|authorized_keys|kubeconfig|shadow\.bak)\b',
    re.I
)

# Keep conceptual questions about credentials, wallets and software public
# unless the request also concerns specific data, a machine or an operation.
_TOPIC = re.compile(
    r'парол|логин|токен|пин[ -]?код|куки|\bключ(?:а|и|ей|ом)?\b|секрет|учетн|аккаунт|персональн|личн\w* данн|'
    r'адрес (?:проживания|регистрации|доставки)|дат[ауеы] рождения|меня зовут|фамили[яию]|'
    r'имя пользователя|место жительства|почтовый адрес|номер счета|платежные данные|'
    r'код авторизации|одноразов\w* код|паспорт|снилс|\bинн\b|фио\b|телефон|банковск|номер карт|код подтверждения|'
    r'код восстановлен|приватн|кошел|сид[ -]?фраз|seed[ -]?фраз|мнемонич|'
    r'фраз[ау] восстановлен|резервн\w* копи|код (?:из|для) (?:sms|входа)|'
    r'метамаск|сид[ -]?слов|код из смс|\b(?:password|passphrase|passwd|credentials?|tokens?|secrets?|cookies?|'
    r'api[ _-]?keys?|private[ _-]?keys?|access[ _-]?keys?|wallets?|metamask|trezor|keystore|'
    r'seed[ -]?phrases?|mnemonic|personal (?:data|information)|passport|ssn|otp|recovery (?:codes?|phrase)|'
    r'2fa|bank account|credit card|date of birth|home address|my name is|social security number)\b', re.I
)
_CONFIG = re.compile(
    r'настройк|\bнастро[йию]|конфиг|подключени|'
    r'\b(?:ssh|wi-?fi|vpn|wireguard|tailscale|wg0|configs?|configuration|settings?|'
    r'configure|setup|set up|network settings|hyprland\.conf|sshd_config|resolv\.conf)\b', re.I
)
_PERSONAL = re.compile(
    r'\b(?:мо(?:й|я|е|и|его|ей|их|ем|ю|ими|им|ему)|у меня|у нас|мне|сво(?:й|я|е|ю|и|его|ем|ей|их)|наш(?:а|е|и|ей|его|ем|их)?|'
    r'этой машин\w*|этом (?:пк|компьютер\w*|устройств\w*)|локальн\w*|'
    r'my|mine|our|local|this (?:machine|host|computer|device))\b', re.I
)
_CONTEXT = re.compile(
    r'\bкрипт|биткоин|транзакци|перевод (?:денег|средств)|баланс|\bсчет(?:а[хм]?|ами|ов|е|ом|у)?\b|выписк|'
    r'портфел|платеж|данны[ех]|адрес|реквизит|прокси|доступ|параметр|сет[иь]|компьютер|'
    r'\b(?:btc|eth|usdt|crypto|bitcoin|ledger|balance|transactions?|account|portfolio|'
    r'dns|proxy|firewall|router|gateway|credentials|permissions)\b', re.I
)
_OPERATION = re.compile(
    r'\b(?:покажи|посмотри|измени(?:ть)?|проверь|открой|обнови|восстанови|прочитай|'
    r'найди|выведи|запиши|получи|пришли|установи|смени|сбрось|поменяй|'
    r'show|change|check|read|reset|set|export|import|recover|restore|send)\b', re.I
)
_GENERAL = re.compile(
    r'^(?:(?:облако|claude|codex|cloud)\s*:\s*)?(?:что такое|что значит|зачем нужен|'
    r'(?:объясни,?\s+)?как (?:работа\w*|устроен\w*|отличить)|чем отлича\w*|объясни (?:термин|принцип|разниц\w*)|'
    r'what (?:is|are)|how (?:does|do)|explain the (?:concept|difference))\b', re.I
)
_LOCAL = re.compile(r'(?:^|[\n:])[ \t]*(?:локально|local(?:[ -]only)?)[ \t]*:|'
                    r'\b(?:только локально|без облака|не отправляй в облако|local only|no cloud)\b', re.I)
_HIDDEN = dict.fromkeys(map(ord, '\u200b\u200c\u200d\u2060\ufeff\u00ad'))


def _normalized(text):
    return unicodedata.normalize('NFKC', unquote(text)).translate(_HIDDEN).casefold().replace('ё', 'е').strip()


def sensitive(text, *, card=False):
    if not isinstance(text, str) or len(text) > MAX_TEXT:
        return True
    value = _normalized(text)
    if _LOCAL.search(value) or _DATA.search(value):
        return True
    topic = _TOPIC.search(value)
    config = _CONFIG.search(value)
    if not (topic or config or _CONTEXT.search(value)):
        return False
    if _PERSONAL.search(value) or _OPERATION.search(value):
        return True
    # Public model cards can describe skills like system configuration.
    if not topic and (not config or card):
        return False
    return not _GENERAL.match(value) or bool(re.search(r'[\n;=]|\?\s*\S', value))


def local_only(body):
    """Check the whole conversation, not just the latest JEV task slice."""
    remaining = MAX_TEXT

    def check(value):
        nonlocal remaining
        if isinstance(value, str):
            remaining -= len(value)
            if remaining < 0 or sensitive(value):
                return True
            # Tool arguments are commonly a second JSON document inside a string.
            if value.lstrip().startswith(('{', '[')) and '\\' in value:
                try:
                    return check(json.loads(value))
                except ValueError:
                    return True
        elif isinstance(value, dict):
            return any(check(k) or check(v) for k, v in value.items())
        elif isinstance(value, list):
            return any(check(v) for v in value)
        elif isinstance(value, int):
            return len(str(value)) >= 10
        return False

    try:
        # The profile ID and numeric sampling parameters are not conversation data.
        fields = ('messages', 'tools', 'tool_choice', 'response_format')
        return any(check(body[k]) for k in fields if k in body)
    except (ValueError, RecursionError, UnicodeError):
        return True


# Mask incidental identifiers on the selector copy only. Retain the previous
# gateway's bounded interval merging and same-length, per-character substitution.
_MASKS = tuple(re.compile(pattern, re.I) for pattern in (
    r'https?://\S+',
    r'(?<![\w.+-])[\w.+-]+@[\w.-]+',
    r'(?:/home/|/Users/|~/|/etc/|/var/|/tmp/|/opt/)\S+',
    r'\b(?:\d{1,3}\.){3}\d{1,3}\b',
    r'[a-z0-9_./+=-]{32,}',
))


def masked_copy(values):
    """One transient mapping for the task and all candidate descriptions."""
    aliases = {}
    count = 0
    alphabet = string.ascii_letters + string.digits
    for value in values:
        if len(value) > MAX_TEXT or any(ord(c) < 32 and c not in '\r\n\t' for c in value):
            raise ValueError('context_mask_refused')
        spans = []
        for pattern in _MASKS:
            for match in pattern.finditer(value):
                count += 1
                if count > MAX_MATCHES:
                    raise ValueError('context_mask_refused')
                start, end = match.span()
                while end > start and value[end-1] in '.,;!?)]}':
                    end -= 1
                if end > start:
                    spans.append((start, end))
        merged = []
        for start, end in sorted(spans):
            if merged and start < merged[-1][1]:
                merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
            else:
                merged.append((start, end))
        pieces = []
        cursor = 0
        for start, end in merged:
            original = value[start:end]
            if original not in aliases:
                aliases[original] = ''.join(secrets.choice(alphabet.replace(c, '')) for c in original)
            pieces.extend((value[cursor:start], aliases[original]))
            cursor = end
        pieces.append(value[cursor:])
        yield ''.join(pieces)
