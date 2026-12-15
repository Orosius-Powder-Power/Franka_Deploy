"""Physical FR3 installation, shared by the workbench and all model adapters."""
import hashlib
import json
import os
from pathlib import Path

from . import WORKSPACE_ROOT

# The native reset routine reads these very same values. Never maintain a
# second set of joint targets or acceptance thresholds in a model adapter.
from franka_control.reset import HOME_JOINTS, JOINT_TOLERANCE_RAD

GRIPPER_OPENING_M = .085  # Robotiq 2F-85 nominal travel


def config_path(override=None) -> Path:
    return Path(override or os.environ.get('FRANKA_CONFIG', WORKSPACE_ROOT / 'roboapi/config.yaml'))


def workcell_path(override=None):
    return override or os.environ.get('FRANKA_WORKCELL')


def load_workcell_bounds(path=None):
    """Return optional base-frame flange bounds in metres, preserving the original checks."""
    path = workcell_path(path)
    if not path:
        return None
    import numpy as np
    workcell = json.loads(Path(path).expanduser().read_text(encoding='utf-8'))
    limits = np.asarray([workcell['flange_min_m'], workcell['flange_max_m']], dtype=float)
    if limits.shape != (2, 3) or not np.isfinite(limits).all() or np.any(limits[0] >= limits[1]):
        raise ValueError('工位范围需要有效的三轴上下界')
    return limits


def load_config(path=None):
    """Read the installed RoboAPI device and workspace configuration on demand."""
    from roboapi.config import load
    return load(config_path(path))


def load_task_profile(cfg=None):
    """Validate Cartesian Home and the touch plane against the installed hardware."""
    from roboapi.calibration import load_profile
    if cfg is None:
        cfg = load_config()
    profile = load_profile(cfg.calibration.profile_file)
    ids = [cfg.arm.type, cfg.arm.connection_id, cfg.calibration.tool_id, cfg.gripper.type,
           cfg.gripper.connection_id, cfg.camera.type, cfg.camera.connection_id]
    profile.validate(hashlib.sha256(json.dumps(ids).encode()).hexdigest())
    return profile
