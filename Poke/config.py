"""PokeBot endpoint, server-side credentials and FR3 wrist camera geometry."""
import os
from pathlib import Path

from .wrist_intrinsics import Axis7t

PROJECT_ROOT = Path(__file__).resolve().parents[1]
API_HOST = 'api.pokebot.com'
OFFICIAL_BASE = f'https://{API_HOST}/v1'
RETIRED_ADDRESS = '124.223.51.93'
DNS_URL = 'https://dns.alidns.com/resolve'
PROJECT_TOKEN_FILE = PROJECT_ROOT / '.config/roboapi/dual-model.key'
ACCOUNT_TOKEN_FILE = PROJECT_ROOT.parent / 'roboapi/model-api-key'

# DJI Osmo Action 6 + FOV Boost Lens, USB webcam, RS / ultra-wide.
# Static geometry only. The model request still uses the original wrist view.
WRIST_CALIBRATION_ID = 'fr3-office-9x12-20261215-115609'
WRIST_SIZE_WH = (1280, 720)
_WRIST_TOP = Axis7t(
    fx=327.73182071599433, fy=334.2555934226821,
    cx=640.0450518994819, cy=366.17863884889977,
    a=0.43743399522307164, b=0.2889747936831225,
    c=0.23843685817949467, d=0.15010965791077996,
    e=-0.19858199436279744, f=-0.12084330210195042,
    p1=-0.00443894482834312, p2=-0.0007701492071876859,
    g=0.1105390857530853, h=0.055361657810099565,
)
_WRIST_BOTTOM = _WRIST_TOP.rotated_180(*WRIST_SIZE_WH)


def wrist_intrinsics(*, gripper_at: str, size_wh: tuple[int, int]) -> Axis7t:
    """Select from the observed USB frame, before any crop or thumbnail resize."""
    if size_wh != WRIST_SIZE_WH:
        raise ValueError(f'Expected an uncropped {WRIST_SIZE_WH} wrist frame, got {size_wh}')
    if gripper_at == 'top':
        return _WRIST_TOP
    if gripper_at == 'bottom':
        return _WRIST_BOTTOM
    raise ValueError("Confirm the wrist frame orientation: gripper_at must be 'top' or 'bottom'")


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
