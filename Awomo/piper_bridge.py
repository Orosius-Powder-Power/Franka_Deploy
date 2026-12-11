"""Experimental right-arm retargeting between PiPER and the FR3 flange."""
import numpy as np
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation

from hardware import HOME_JOINTS
from franka_infra.control.kinematics import fk


# AgileX piper_sdk/kinematics/piper_fk.py, default 2-degree offset, metres.
_A = [0, 0, .28503, -.02198, 0, 0]
_D = [.123, 0, 0, .25075, 0, .091]
_TWISTS = Rotation.from_euler('x', [0, -90, 0, 90, -90, 90], degrees=True)
_OFFSETS = np.deg2rad([0, -172.22, -102.78, 0, 0, 0])
# Joint limits from AgileX piper_description.urdf.
LOW = np.array([-2.618, 0, -2.967, -1.745, -1.22, -2.0944])
HIGH = np.array([2.618, 3.14, 0, 1.745, 1.22, 2.0944])
# Virtual reference, pointing down. Axes of both robot bases are parallel.
PIPER_HOME = np.array([0., 1.6, -.95, 0., 1., 0.])
OPENING_M = .085  # Robotiq 2F-85 nominal travel
PIPER_MAX_OPENING_M = .1  # Awomo's physical gripper_range


def piper_fk(joints):
    """Modified DH transform to the centre of the PiPER flange."""
    rotations = (_TWISTS * Rotation.from_euler('z', np.asarray(joints) + _OFFSETS)).as_matrix()
    pose = np.eye(4)
    for a, d, rotation in zip(_A, _D, rotations):
        link = np.eye(4)
        link[:3, :3] = rotation
        link[:3, 3] = [a, 0, 0] + d * rotation[:, 2]
        pose = pose @ link
    return pose


class PiperBridge:
    def __init__(self, adapter):
        # Use the same calibrated task axes and flange centre as Hardware._native.
        home = adapter.task_from_base @ fk(np.asarray(HOME_JOINTS)).T_flange @ adapter.native_from_tool
        reference = piper_fk(PIPER_HOME)
        self.axes = adapter.task_from_base[:3, :3]
        self.origin = home[:3, 3] - self.axes @ reference[:3, 3]
        self.tool = (self.axes @ reference[:3, :3]).T @ home[:3, :3]
        self.seed = PIPER_HOME.copy()

    def _pose(self, joints):
        pose = piper_fk(joints)
        position = self.origin + self.axes @ pose[:3, 3]
        rotation = Rotation.from_matrix(self.axes @ pose[:3, :3] @ self.tool)
        return position, rotation

    def right_state(self, measured):
        """Find virtual right joints from fresh measured FR3 pose, never predictions."""
        if len(measured) != 8 or not np.isfinite(measured).all() or not 0 <= measured[7] <= 1:
            raise ValueError('FR3 状态无效，无法映射到 Piper')
        target = Rotation.from_quat(measured[3:7])

        def error(joints):
            position, rotation = self._pose(joints)
            return np.r_[position - measured[:3], (rotation * target.inv()).as_rotvec()]

        result = least_squares(error, self.seed, bounds=(LOW, HIGH), max_nfev=80)
        if (not result.success or np.linalg.norm(result.fun[:3]) > .0002
                or np.linalg.norm(result.fun[3:]) > .001):
            raise ValueError('当前法兰位姿没有可用的 Piper 逆解，请核对工位和起点')
        self.seed = result.x
        return result.x.tolist() + [float(measured[7]) * OPENING_M]

    def actions(self, rows):
        targets = []
        for index, row in enumerate(rows, 1):
            joints = np.asarray(row[7:13])
            if not (np.all(joints >= LOW) and np.all(joints <= HIGH)):
                raise ValueError(f'第 {index} 步 Piper 右臂关节超出运动学范围')
            if not 0 <= row[13] <= PIPER_MAX_OPENING_M:
                raise ValueError(f'第 {index} 步右夹爪开口 {row[13]*1000:.2f} mm 超出 Piper 协议范围')
            position, rotation = self._pose(joints)
            # Preserve physical widths through 85 mm. A wider valid request means fully open.
            opening = min(row[13], OPENING_M) / OPENING_M
            targets.append([*position.tolist(), *rotation.as_quat().tolist(), opening])
        return targets
