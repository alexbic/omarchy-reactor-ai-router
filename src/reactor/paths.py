"""Keep a marketplace checkout disposable. Legacy installations stay in place."""
import os
import secrets
from pathlib import Path

CODE = Path(__file__).resolve().parents[2]
PLUGIN_ID = 'alexbic.reactor-ai-router'
LEGACY_PLUGIN_ID = 'io.github.alexbic.reactor-ai-router'
CHECKOUT = Path.home()/'.config/omarchy/plugins'/PLUGIN_ID
DATA = Path.home()/'.local/share/omarchy-reactor-ai-router'
ROOT = DATA if CODE in (CHECKOUT, CHECKOUT.with_name(LEGACY_PLUGIN_ID)) else CODE


def atomic(path, text):
    tmp = path.with_name(path.name + '.' + secrets.token_hex(6))
    with tmp.open('x') as fp:
        os.chmod(tmp, 0o600)
        fp.write(text)
    tmp.replace(path)
