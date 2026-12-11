"""Measured FR3 flange observations and cancellable single-arm absolute actions.

One caller owns one Hardware context for a run. Only enter()/observe/read-only
preflight are used before an operator starts a motion. Images are acquired by
the camera service; timestamps here are the robot clock and host monotonic clock.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import logging
import math
import os
import ssl
import sys
import time
from contextlib import closing
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation

ROOT = Path(__file__).resolve().parent.parent
for site_source in (ROOT / "franka-control-center/src", ROOT / "franka_infra/src"):
    if site_source.is_dir() and str(site_source) not in sys.path:
        sys.path.insert(0, str(site_source))

from franka_control.control import NativeArm
from franka_control.reset import HOME_JOINTS, JOINT_TOLERANCE_RAD, reset_connected
from franka_infra.control.safety import MAX_ABS_DELTA
from roboapi import geometry
from roboapi.calibration import load_profile
from roboapi.config import load
from roboapi.hardware.robotiq import RobotiqModbus, ratio_from_raw, raw_from_ratio


def policy_motion(sdk, start_ee, target_ee, linear_limit, angular_limit):
    """Pace short motions without changing Ruckig's inputs at the start of hold."""
    if (not all(math.isfinite(v) and v > 0 for v in (linear_limit, angular_limit))
            or not np.isfinite(start_ee).all() or not np.isfinite(target_ee).all()):
        raise ValueError("末端位姿或速度上限无效")
    # franky plans in axes attached to the initial commanded EE. It clears
    # minimum_time when holding, which can replan a near-zero residual (-111).
    rotation = start_ee[:3, :3].T
    translation = rotation @ (target_ee[:3, 3] - start_ee[:3, 3])
    rotvec = Rotation.from_matrix(rotation @ target_ee[:3, :3]).as_rotvec()
    travel = max(np.max(np.abs(translation)) / linear_limit,
                 np.max(np.abs(rotvec)) / angular_limit)
    # Only reduce the existing velocity cap. For negligible or gripper-only
    # steps, avoid a zero speed limit and spend the extra interval holding.
    pace_ms, hold_ms, min_scale = 180, 100, .01
    requested_scale = float(travel) * 1000 / pace_ms
    scale = min(1., max(min_scale, requested_scale))
    if requested_scale < min_scale:
        hold_ms += pace_ms
    pose = sdk.RobotPose(sdk.Affine(target_ee))
    waypoint = sdk.CartesianWaypoint(
        target=sdk.CartesianState(pose),
        reference_type=sdk.ReferenceType.Absolute,
        relative_dynamics_factor=sdk.RelativeDynamicsFactor(scale, 1., 1.),
        hold_target_duration=sdk.Duration(hold_ms),
    )
    return sdk.CartesianWaypointMotion([waypoint], return_when_finished=True)


class FeedbackGripper(RobotiqModbus):
    """Read gPR and gGTO with gOBJ so an earlier command cannot acknowledge this row."""
    def _read_status(self):
        words = self._retry(self._inst.read_registers, self._READ_REG, 3, 4)
        status = words[0] >> 8
        return dict(sta=(status >> 4) & 3, obj=(status >> 6) & 3, pos=words[2] >> 8,
                    fault=words[1] >> 8, echo=words[1] & 255, goto=bool(status & 8))


def hand_finished(sample, requested):
    return (sample['goto'] and sample['echo'] == requested
            and (sample['obj'] in (1, 2, 3) or abs(requested-sample['pos']) <= 2))


def _check_cancel(cancel):
    if cancel.is_set():
        raise InterruptedError("操作已停止")


def _delta(before, after):
    rotation = Rotation.from_quat(after[3:7]) * Rotation.from_quat(before[3:7]).inv()
    return np.r_[after[:3] - before[:3], rotation.as_rotvec()]


def contact_height(profile, adapter):
    """Flange height in task coordinates when the calibration tool touched the surface."""
    heights = np.asarray([adapter.to_task(p)[2] for p in profile.plane_native_poses7])
    if heights.shape != (3,) or not np.isfinite(heights).all():
        raise ValueError("触台标定点无效")
    return float(heights.max())


def check_position(label, task_xyz, flange_xyz, workspace, bounds, min_height):
    if not workspace.contains(task_xyz):
        raise ValueError(f"{label}超出任务空间，任务 XYZ(m)={task_xyz.round(4).tolist()}")
    if task_xyz[2] < min_height - 1e-9:
        raise ValueError(f"{label}低于标定触台高度，任务 Z={task_xyz[2]:.5f} m，下界 {min_height:.5f} m")
    if not np.isfinite(flange_xyz).all():
        raise ValueError(f"{label}法兰坐标无效")
    if bounds is not None:
        low, high = bounds
        if np.any(flange_xyz < low) or np.any(flange_xyz > high):
            raise ValueError(f"{label}超出自定义工位范围，法兰 XYZ(m)={flange_xyz.round(4).tolist()}")


def validate_action_rows(rows, initial, workspace, native_xyz, bounds, min_height):
    """Validate the entire chunk before its first dispatch. Reject, never clip."""
    values = np.asarray(rows, dtype=float)
    if values.ndim != 2 or values.shape[1] != 8 or not len(values) or not np.isfinite(values).all():
        raise ValueError("动作需要非空 N×8 有限数矩阵")
    before = np.asarray(initial, dtype=float)
    check_position("实测起点", before[:3], native_xyz(before), workspace, bounds, min_height)
    for index, row in enumerate(values, 1):
        if not 0 <= row[7] <= 1 or not 0.98 <= np.linalg.norm(row[3:7]) <= 1.02:
            raise ValueError(f"第 {index} 行开度或四元数无效")
        if np.any(np.abs(_delta(before, row)) > MAX_ABS_DELTA):
            raise ValueError(f"第 {index} 行位姿变化超出 franka_infra 单步上限")
        check_position(f"第 {index} 行目标", row[:3], native_xyz(row), workspace, bounds, min_height)
        before = row
    return values


def desk_status(host):
    """Read system readiness independently of the native control connection."""
    def get(path):
        with closing(http.client.HTTPSConnection(host, timeout=3,
                                                 context=ssl._create_unverified_context())) as desk:
            desk.request('GET', path)
            response = desk.getresponse()
            if response.status != 200:
                raise RuntimeError(f"Desk 无法读取 {path} (HTTP {response.status})")
            return json.load(response)

    safety = get('/admin/api/system-status')['safety']
    fci = get('/api/fci')['status']
    brakes = {joint['joint']: joint['brakeStatus'] for joint in get('/api/arm/joints')}
    unlocked = [i for i in range(1, 8) if brakes.get(i) == 'Unlocked']
    mode = safety['safetyControllerStatus']
    errors = [key for key, active in safety['recoverableErrors'].items() if active]
    issues = []
    if 'td2Timeout' in errors:
        issues.append('请在 Desk 完成到期的安全自检 (td2Timeout)')
    elif errors or mode != 'Work':
        issues.append(f"Desk 状态 {mode} " + ', '.join(errors))
    if len(unlocked) != 7 or safety['brakeState'] != ['Unlocked'] * 7:
        issues.append('请在 Desk 确认七轴均已解锁')
    if fci != 'Active':
        issues.append('请在 Desk 激活 FCI')
    return dict(mode=mode, unlocked=len(unlocked), fci=fci, issues=issues,
                end_effector_power=safety['powerState']['endEffector'])


class Hardware:
    def __init__(self, config=None, workcell=None):
        self.config_path = Path(config or os.environ.get("FRANKA_CONFIG", ROOT / "roboapi/config.yaml"))
        self.workcell = workcell or os.environ.get("FRANKA_WORKCELL")
        self.owner = self.hand = self.adapter = None
        self.hand_moving = self.hand_commanded = False

    def __enter__(self):
        self.cfg = load(self.config_path)
        self.owner = NativeArm(self.cfg.arm.host)
        return self

    def __exit__(self, *exc):
        try:
            if self.hand is not None:
                try:
                    self._stop_hand()
                finally:
                    self.hand._close()
                    self.hand = None
                    self.hand_moving = False
        finally:
            if self.owner:
                self.owner.close()
                self.owner = None
                self.adapter = None

    @property
    def robot(self):
        return self.owner.arm

    def _connect_policy(self):
        if self.adapter is not None:
            return
        cfg = self.cfg
        if cfg.arm.type != "franka" or cfg.gripper.type != "modbus":
            raise ValueError("本机适配需要 Franka FCI 及 Robotiq Modbus 夹爪")
        profile = load_profile(cfg.calibration.profile_file)
        ids = [cfg.arm.type, cfg.arm.connection_id, cfg.calibration.tool_id, cfg.gripper.type,
               cfg.gripper.connection_id, cfg.camera.type, cfg.camera.connection_id]
        profile.validate(hashlib.sha256(json.dumps(ids).encode()).hexdigest())
        s = self.robot.state
        if not math.isclose(float(s.m_total), cfg.tool.mass_kg, abs_tol=0.05):
            raise RuntimeError("Desk 工具总质量与本工位标定配置不一致")
        adapter = profile.adapter()
        self.min_height = contact_height(profile, adapter)
        self.bounds = self._bounds()
        hand = FeedbackGripper(cfg.gripper)
        hand._open()
        try:
            hand._inst.serial.exclusive = True
            # A resumed Modbus link can clear the idle watchdog on a second read.
            sample = hand._read_status()
            if sample["sta"] == 3 and sample["fault"] == 9:
                time.sleep(.2)
            self._hand_status(hand)
        except BaseException:
            hand._close()
            raise
        self.hand = hand
        self.adapter = adapter

    def _bounds(self):
        if self.workcell:
            workcell = json.loads(Path(self.workcell).expanduser().read_text())
            limits = np.asarray([workcell["flange_min_m"], workcell["flange_max_m"]], dtype=float)
            if limits.shape != (2, 3) or not np.isfinite(limits).all() or np.any(limits[0] >= limits[1]):
                raise ValueError("工位范围需要有效的三轴上下界")
            return limits
        return None

    @staticmethod
    def _hand_status(hand):
        sample = hand._read_status()
        if sample["fault"] == 9:
            time.sleep(.08)
            sample = hand._read_status()
        if sample["fault"] or sample["sta"] != 3:
            raise RuntimeError(f"Robotiq 尚未就绪 (activation={sample['sta']}, fault={sample['fault']})")
        return sample

    @staticmethod
    def _flange(s):
        return geometry.matrix_to_pose7(s.O_T_EE.matrix @ np.linalg.inv(s.F_T_EE.matrix))

    def _summary(self, s):
        q = np.asarray(s.q)
        return {"q": q.tolist(), "dq": list(s.dq), "flange_xyz_m": self._flange(s)[:3].tolist(),
                "robot_mode": s.robot_mode.name, "native_errors": bool(self.robot.has_errors),
                "max_home_error_rad": float(np.max(np.abs(q - HOME_JOINTS))),
                "robot_time_s": s.time.to_sec(), "timestamp": time.monotonic()}

    def arm_status(self):
        return self._summary(self.robot.state)

    def observe(self):
        self._connect_policy()
        ratio = ratio_from_raw(self._hand_status(self.hand)["pos"])
        s = self.robot.state
        task = geometry.obs_pose(self.adapter.to_task(self._flange(s)))
        summary = self._summary(s)
        summary.update(state=[*task.tolist(), ratio], gripper=ratio)
        return summary

    def _preflight(self):
        status = desk_status(self.cfg.arm.host)
        if status['issues']:
            raise RuntimeError('，'.join(status['issues']))
        return self._check_idle()

    def check_live_start(self):
        self._preflight()
        self.validate([self.observe()['state']])

    def _check_idle(self):
        s = self.robot.state
        if (len(s.q) != 7 or len(s.dq) != 7 or s.robot_mode != self.owner.sdk.RobotMode.Idle or self.robot.has_errors
                or any(s.joint_contact) or any(s.cartesian_contact)
                or any(s.joint_collision) or any(s.cartesian_collision)
                or not np.isfinite(s.q).all() or not np.isfinite(s.dq).all()
                or np.max(np.abs(s.dq)) > .01):
            raise RuntimeError("机械臂未静止就绪，或有接触、碰撞、错误反馈")
        return s

    def _stop_hand(self):
        if self.hand is not None and self.hand_commanded:
            self.hand._cmd_activate()  # Clear GTO, maintain activation.
            self.hand_moving = self.hand_commanded = False

    def _halt_after_error(self, original):
        errors = []
        try:
            if self.robot.is_in_control:
                self.robot.stop()
        except Exception as exc:
            errors.append(f"FCI stop: {exc}")
        try:
            self._stop_hand()
        except Exception as exc:
            errors.append(f"Robotiq stop: {exc}")
        if errors:
            raise RuntimeError(f"{original}；停止反馈异常：{' / '.join(errors)}") from original

    def home(self, cancel, start_q=None):
        try:
            return self._home(cancel, start_q)
        except BaseException as exc:
            self._halt_after_error(exc)
            raise

    def _home(self, cancel, start_q):
        _check_cancel(cancel)
        initial = self._preflight()
        q = np.asarray(initial.q)
        if start_q is not None:
            expected = np.asarray(start_q, dtype=float)
            if expected.shape != (7,) or not np.isfinite(expected).all():
                raise ValueError("复位起点需要七个有效关节角")
            if np.max(np.abs(q - expected)) > .01:
                raise RuntimeError("确认后关节位置已改变，请重新核对回程")
        initial_error = float(np.max(np.abs(q - HOME_JOINTS)))
        moved = initial_error > JOINT_TOLERANCE_RAD
        _check_cancel(cancel)
        if moved:
            reset_connected(self.robot, cancel)
        deadline = time.monotonic() + 2
        previous = first = None
        peak_error = peak_speed = 0.
        samples = 0
        while time.monotonic() < deadline:
            _check_cancel(cancel)
            s = self._check_idle()
            stamp = s.time.to_sec()
            if not math.isfinite(stamp) or (previous is not None and stamp <= previous):
                raise RuntimeError("FCI 反馈时间戳未递增")
            if previous is not None and stamp - previous > .2:
                raise RuntimeError("Home 验收期间 FCI 反馈不连续")
            error = float(np.max(np.abs(np.asarray(s.q) - HOME_JOINTS)))
            if error > JOINT_TOLERANCE_RAD:
                raise RuntimeError(f"Home 实测关节误差超限 ({error:.6f} rad)")
            if first is None:
                first = stamp
            samples += 1
            peak_error = max(peak_error, error)
            peak_speed = max(peak_speed, float(np.max(np.abs(s.dq))))
            if stamp - first >= .5 and samples >= 6:
                return dict(moved=moved, start_q=q.tolist(), start_error_rad=initial_error,
                            max_joint_error_rad=peak_error, max_speed_rad_s=peak_speed,
                            feedback_span_s=stamp-first, samples=samples, q=list(s.q))
            previous = stamp
            time.sleep(.05)
        raise TimeoutError("未获得足够的连续 Home 到位反馈")

    def _native(self, row):
        pose = np.r_[row[:3], geometry.quat_xyzw_to_wxyz(row[3:7])]
        return self.adapter.to_native(pose)

    def validate(self, actions):
        initial = np.array(self.observe()["state"])
        return validate_action_rows(actions, initial, self.cfg.workspace,
                                    lambda row: self._native(row)[:3], self.bounds, self.min_height)

    def execute(self, actions, cancel, on_dispatch, on_verified=None):
        """Track submitted rows separately from rows that passed feedback checks."""
        self._planning_context = None
        try:
            return self._execute(actions, cancel, on_dispatch, on_verified)
        except BaseException as exc:
            try:
                self._halt_after_error(exc)
            finally:
                if self._planning_context and "Motion planner failed" in str(exc):
                    logging.getLogger("fr3.workbench").error(json.dumps({
                        "stage": "planner_error", "error": str(exc), **self._planning_context,
                        "elapsed_s": time.monotonic() - self._planning_context["launch_s"],
                    }))
            raise

    def _verified_pose(self, n, started_at, target):
        feedback = self._check_idle()
        stamp = feedback.time.to_sec()
        if not math.isfinite(stamp) or stamp <= started_at:
            raise RuntimeError(f"第 {n} 步未收到新的 FCI 反馈")
        flange = self._flange(feedback)
        check_position(f"第 {n} 步反馈", self.adapter.to_task(flange)[:3], flange[:3],
                       self.cfg.workspace, self.bounds, self.min_height)
        dist, angle = geometry.pose_delta(flange, target)
        if not (dist <= .003 and angle <= math.radians(1.5)):
            raise RuntimeError(f"第 {n} 步跟随误差超限 ({dist:.4f} m, {angle:.4f} rad)")
        return feedback

    def _execute(self, actions, cancel, on_dispatch, on_verified):
        _check_cancel(cancel)
        self._preflight()
        rows = self.validate(actions)
        sdk = self.owner.sdk
        global_speed = self.robot.relative_dynamics_factor.velocity
        linear_limit = self.robot.translation_velocity_limit.get() * global_speed
        angular_limit = self.robot.rotation_velocity_limit.get() * global_speed
        for n, row in enumerate(rows, 1):
            s = self._check_idle()
            started_at = s.time.to_sec()
            if not math.isfinite(started_at):
                raise RuntimeError(f"第 {n} 步起始 FCI 时间戳无效")
            flange = self._flange(s)
            actual = geometry.obs_pose(self.adapter.to_task(flange))
            check_position(f"第 {n} 步起点", actual[:3], flange[:3],
                           self.cfg.workspace, self.bounds, self.min_height)
            if np.any(np.abs(_delta(actual, row)) > MAX_ABS_DELTA):
                raise RuntimeError("实测起点到当前动作的偏差超限")
            target = self._native(row)
            target_ee = geometry.pose7_to_matrix(target) @ s.F_T_EE.matrix
            motion = policy_motion(sdk, s.O_T_EE_c.matrix, target_ee, linear_limit, angular_limit)
            requested = raw_from_ratio(row[7])
            sample = self._hand_status(self.hand)
            _check_cancel(cancel)
            self._planning_context = dict(
                step=n, start_ee=s.O_T_EE_c.matrix.tolist(), target_ee=target_ee.tolist(),
                twist=np.r_[s.O_dP_EE_c.linear, s.O_dP_EE_c.angular].tolist(),
                acceleration=np.r_[s.O_ddP_EE_c.linear, s.O_ddP_EE_c.angular].tolist(),
                linear_limit=linear_limit, angular_limit=angular_limit,
                velocity_scale=motion.waypoints[0].relative_dynamics_factor.velocity,
                launch_s=time.monotonic())
            _check_cancel(cancel)
            self.owner.launch(motion)
            on_dispatch(n)
            if abs(requested - sample["pos"]) > 2:
                _check_cancel(cancel)
                self.hand_commanded = self.hand_moving = True
                self.hand._cmd_goto(requested, self.cfg.gripper.speed, self.cfg.gripper.force)
            deadline = time.monotonic() + 10.
            while not self.robot.join_motion(timeout=.04):
                _check_cancel(cancel)
                if time.monotonic() >= deadline:
                    raise TimeoutError("单步运动超时")
            self._planning_context = None
            _check_cancel(cancel)
            feedback = self._verified_pose(n, started_at, target)
            while self.hand_moving:
                _check_cancel(cancel)
                sample = self._hand_status(self.hand)
                if hand_finished(sample, requested):
                    self.hand_moving = False
                    feedback = self._verified_pose(n, started_at, target)
                    break
                if time.monotonic() >= deadline:
                    raise TimeoutError("夹爪未达到目标")
                time.sleep(.03)
            _check_cancel(cancel)
            if on_verified:
                on_verified(n, self._summary(feedback))
        return len(rows)
