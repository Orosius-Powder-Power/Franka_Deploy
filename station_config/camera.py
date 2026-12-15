"""FR3 camera service and calibration shared by all workbench models."""
from dataclasses import replace
import json
import math
from pathlib import Path
from typing import Literal
import warnings

from . import PROJECT_ROOT, WORKSPACE_ROOT
from .projection import Axis7t

SERVICE_ADDRESS = ('127.0.0.1', 8766)
CAMERA_ROLES = ('wrist', 'front', 'rear')
CAMERA_ROOT = WORKSPACE_ROOT / 'camera'
WRIST_HAND_EYE_FILE = PROJECT_ROOT / '.config' / 'wrist-hand-eye.json'
WRIST_HAND_EYE_REFERENCE_FILE = PROJECT_ROOT / '.config' / 'wrist-hand-eye-reference.json'


# DJI Osmo Action 6 + FOV Boost Lens, USB webcam, RS / ultra-wide.
# Static geometry only. Providers own their image encoding and view transforms.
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


def _view_side(gripper_at, rotate_180):
    if gripper_at not in ('top', 'bottom') or not isinstance(rotate_180, bool):
        raise ValueError("Expected gripper_at='top' or 'bottom' and a boolean rotate_180")
    if rotate_180:
        return 'bottom' if gripper_at == 'top' else 'top'
    return gripper_at


def wrist_intrinsics(*, gripper_at: str, size_wh: tuple[int, int],
                     output_size_wh: tuple[int, int] | None = None,
                     rotate_180: bool = False) -> Axis7t:
    """Use the observed USB orientation and size, then the actual view transforms.

    Projection accepts XYZ in the output view's optical axes. Only a whole-frame
    uniform resize and an optional 180-degree turn are supported.
    """
    if size_wh != WRIST_SIZE_WH:
        raise ValueError(f'Expected an uncropped {WRIST_SIZE_WH} wrist frame, got {size_wh}')
    side = _view_side(gripper_at, rotate_180)
    lens = _WRIST_TOP if side == 'top' else _WRIST_BOTTOM
    if output_size_wh is None:
        return lens
    width, height = output_size_wh
    if (not all(type(n) is int and n > 0 for n in (width, height))
            or width * size_wh[1] != height * size_wh[0]):
        raise ValueError('Expected a uniform resize of the full wrist image without crop or padding')
    scale = width / size_wh[0]
    return replace(lens, fx=lens.fx * scale, fy=lens.fy * scale,
                   cx=(lens.cx + .5) * scale - .5, cy=(lens.cy + .5) * scale - .5)


def wrist_extrinsics(*, gripper_at: str, rotate_180: bool = False,
                     source: Literal['calibrated', 'reference'] = 'calibrated', path=None):
    """Return flange_T_camera in metres for the same view as wrist_intrinsics.

    Explicitly select source='reference' for offline analysis of a rough fit.
    The default never falls back to a reference, even with a path override.
    """
    side = _view_side(gripper_at, rotate_180)
    if source not in ('calibrated', 'reference'):
        raise ValueError("Expected source='calibrated' or 'reference'")
    reference = source == 'reference'
    default = WRIST_HAND_EYE_REFERENCE_FILE if reference else WRIST_HAND_EYE_FILE
    file = default if path is None else Path(path).expanduser()
    if not file.is_file():
        raise FileNotFoundError(f'缺少腕相机手眼外参文件 {file}')
    saved = json.loads(file.read_text(encoding='utf-8'))
    if not isinstance(saved, dict) or saved.get('intrinsics_id') != WRIST_CALIBRATION_ID:
        raise ValueError('手眼外参与当前腕相机内参版本不匹配')
    if reference:
        if (saved.get('status') != 'rough' or saved.get('active') is not False
                or saved.get('motion_qualified') is not False):
            raise ValueError('粗标参考文件必须明确标记为未启用、未通过运动验收')
    elif any(key in saved for key in ('status', 'active', 'motion_qualified')):
        # Only legacy calibrations omit all three fields.
        if (saved.get('status') != 'calibrated' or saved.get('active') is not True
                or saved.get('motion_qualified') is not True):
            raise ValueError('正式手眼外参需要完整的标定、启用和运动验收标记')
    if saved.get('gripper_at') not in ('top', 'bottom') or 'flange_T_camera_m' not in saved:
        raise ValueError('手眼标定需要 gripper_at 和 flange_T_camera_m')

    from franka_infra.vision import validate_rigid_transform
    transform = validate_rigid_transform(saved['flange_T_camera_m'], 'flange_T_camera_m')
    if side != saved['gripper_at']:
        # Change input optical axes only. The camera centre in the flange is fixed.
        transform[:, :2] *= -1
    if reference:
        warnings.warn('腕相机手眼粗标仅供离线参考，请勿用于真机运动', RuntimeWarning, stacklevel=2)
    return transform


def factory_intrinsics(role: str, *, size_wh: tuple[int, int], stream='color') -> dict:
    """Load the bound front/rear camera's SDK parameters in their native convention."""
    if role not in ('front', 'rear') or stream not in ('color', 'depth'):
        raise ValueError('Expected front/rear and color/depth')
    sources = json.loads((CAMERA_ROOT / 'camera-sources.json').read_text(encoding='utf-8'))
    path = CAMERA_ROOT / 'calibration' / 'factory-intrinsics.json'
    record = json.loads(path.read_text(encoding='utf-8'))[role]
    if not sources.get(role) or sources[role] != record['device']:
        raise ValueError(f'{role} 相机绑定与出厂内参不匹配')
    params = record[stream]
    if size_wh != (params['width'], params['height']):
        raise ValueError(f'{role} {stream} 分辨率与出厂内参不匹配')
    values = (params['fx'], params['fy'], params['cx'], params['cy'], *params['coefficients'])
    if not all(map(math.isfinite, values)) or min(values[:2]) <= 0 or not params['distortion']:
        raise ValueError(f'{role} {stream} 出厂内参无效')
    return params
