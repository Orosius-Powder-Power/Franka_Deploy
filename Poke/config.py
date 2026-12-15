"""PokeBot endpoint and server-side credential lookup."""
import os
from pathlib import Path

from station_config import PROJECT_ROOT, WORKSPACE_ROOT

API_HOST = 'api.pokebot.com'
OFFICIAL_BASE = f'https://{API_HOST}/v1'
RETIRED_ADDRESS = '124.223.51.93'
DNS_URL = 'https://dns.alidns.com/resolve'
PROJECT_TOKEN_FILE = PROJECT_ROOT / '.config/roboapi/dual-model.key'
ACCOUNT_TOKEN_FILE = WORKSPACE_ROOT / 'roboapi/model-api-key'


def api_key():
    key = os.getenv('PLATFORM_API_KEY')
    if key:
        return key
    override = os.getenv('PLATFORM_TOKEN_FILE')
    if override:
        path = Path(override).expanduser()
    else:
        path = PROJECT_TOKEN_FILE if PROJECT_TOKEN_FILE.is_file() else ACCOUNT_TOKEN_FILE
    if not path.is_file():
        raise RuntimeError('请设置 PLATFORM_API_KEY 或 PLATFORM_TOKEN_FILE。')
    return path.read_text().strip()
