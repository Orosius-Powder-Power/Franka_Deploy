"""Exercise the real SDK's motion construction against simulated feedback only."""
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import franky
import numpy as np
from roboapi import geometry
from roboapi.hardware.robotiq import raw_from_ratio

from hardware import Hardware, HOME_JOINTS, policy_motion


def offline_arm(start, adapter, cfg, fail_at=None):
    hw = Hardware()
    hw.cfg = cfg
    hw.adapter = adapter
    flange = geometry.pose7_to_matrix(hw._native(start))
    hw.bounds = None
    hw.min_height = .22
    offset = np.eye(4)
    offset[2, 3] = .06
    state = SimpleNamespace(
        q=HOME_JOINTS, dq=[0.]*7, robot_mode=franky.RobotMode.Idle,
        joint_collision=[0]*7, joint_contact=[0]*7,
        cartesian_collision=[0]*6, cartesian_contact=[0]*6,
        O_T_EE=franky.Affine(flange @ offset), F_T_EE=franky.Affine(offset),
        O_T_EE_c=franky.Affine(flange @ offset), O_dP_EE_c=franky.Twist(),
        O_ddP_EE_c=franky.TwistAcceleration(), time=franky.Duration(1000))
    robot = Mock(state=state, has_errors=False, is_in_control=False)
    robot.relative_dynamics_factor = franky.RelativeDynamicsFactor(.03,.02,.015)
    robot.translation_velocity_limit.get.return_value = 1.7
    robot.rotation_velocity_limit.get.return_value = 2.5
    hw.owner = SimpleNamespace(arm=robot, sdk=franky, launch=Mock())
    hw._preflight = hw._check_idle
    hw.hand = Mock()
    hw.hand._read_status.return_value = dict(sta=3, fault=0, pos=raw_from_ratio(start[7]))
    def goto(requested, speed, force):
        hw.hand._read_status.return_value.update(pos=requested, echo=requested, goto=True, obj=3)
    hw.hand._cmd_goto.side_effect = goto
    def join(timeout):
        if hw.owner.launch.call_count == fail_at:
            raise RuntimeError("Motion finished commanded, but the robot is still moving!")
        waypoint, = hw.owner.launch.call_args.args[0].waypoints
        state.O_T_EE = waypoint.target.pose.end_effector_pose
        state.O_T_EE_c = state.O_T_EE
        state.time = franky.Duration(1000 + 300 * hw.owner.launch.call_count)
        return True
    robot.join_motion.side_effect = join
    return hw


class MotionTest(unittest.TestCase):
    def setUp(self):
        from roboapi.config import WorkspaceConfig
        self.cfg = SimpleNamespace(workspace=WorkspaceConfig(), gripper=SimpleNamespace(speed=1,force=1))
        self.adapter = SimpleNamespace(to_task=lambda p:p, to_native=lambda p:p)
        self.start = [-.13,-.46,.49,0.,1.,0.,0.,.9]
        self.rows = [np.array(self.start)+[.0002*i,0.,0.,0.,0.,0.,0.,0.] for i in range(1,41)]

    def test_short_move_uses_velocity_cap_and_no_hold_replan(self):
        target = np.eye(4)
        target[1,3] = .002
        m = policy_motion(franky, np.eye(4), target, .051, .075)
        w, = m.waypoints
        self.assertEqual(w.reference_type,franky.ReferenceType.Absolute)
        self.assertIsNone(w.minimum_time)
        self.assertAlmostEqual(w.relative_dynamics_factor.velocity,.002/(.18*.051))
        self.assertAlmostEqual(w.hold_target_duration.to_sec(),.1)
        self.assertIsNone(w.max_total_duration)
        self.assertTrue(m.return_when_finished)

    def test_pacing_caps_rotation_long_steps_and_stationary_targets(self):
        from scipy.spatial.transform import Rotation
        for translation, angle, factor, hold in [(0,.005,.005/(.18*.075),.1),
                                                 (.014,0,1.,.1), (0.,0.,.01,.28)]:
            target = np.eye(4)
            target[:3,:3] = Rotation.from_rotvec([angle,0,0]).as_matrix()
            target[0,3] = translation
            w, = policy_motion(franky,np.eye(4),target,.051,.075).waypoints
            self.assertAlmostEqual(w.relative_dynamics_factor.velocity, factor)
            self.assertAlmostEqual(w.hold_target_duration.to_sec(), hold)
            self.assertIsNone(w.minimum_time)
            np.testing.assert_allclose(w.target.pose.end_effector_pose.matrix,target,atol=1e-12)

    def test_planner_error_logs_inputs_and_stops_without_replay(self):
        hw = offline_arm(self.start,self.adapter,self.cfg)
        hw.robot.join_motion.side_effect = RuntimeError("Motion planner failed with error code -111")
        verified = Mock()
        with self.assertLogs('fr3.workbench',level='ERROR') as logs:
            with self.assertRaisesRegex(RuntimeError,"-111"):
                hw.execute(self.rows,threading.Event(),Mock(),verified)
        self.assertIn('start_ee',logs.output[0])
        self.assertIn('target_ee',logs.output[0])
        self.assertEqual(hw.owner.launch.call_count,1)
        verified.assert_not_called()

    def test_fault_does_not_dispatch_or_verify_remaining_rows(self):
        hw = offline_arm(self.start,self.adapter,self.cfg,fail_at=17)
        sent, checked = [], []
        with self.assertRaisesRegex(RuntimeError,"still moving"):
            hw.execute(self.rows,threading.Event(),sent.append,lambda i,s: checked.append(i))
        self.assertEqual(sent,list(range(1,18)))
        self.assertEqual(checked,list(range(1,17)))
        self.assertEqual(hw.owner.launch.call_count,17)

    def test_fresh_measured_targets_and_coordinate_transform(self):
        hw = offline_arm(self.start,self.adapter,self.cfg)
        feedback = []
        hw.execute(self.rows,threading.Event(),lambda i:None,lambda i,s:feedback.append(s))
        np.testing.assert_allclose([s['flange_xyz_m'] for s in feedback],np.array(self.rows)[:,:3])

    def test_stale_feedback_stops_before_second_launch(self):
        hw = offline_arm(self.start,self.adapter,self.cfg)
        hw.robot.join_motion.side_effect = None
        hw.robot.join_motion.return_value = True
        verified = Mock()
        with self.assertRaisesRegex(RuntimeError,"未收到新的"):
            hw.execute(self.rows,threading.Event(),Mock(),verified)
        verified.assert_not_called()
        self.assertEqual(hw.owner.launch.call_count,1)

    def test_cross_old_limit_and_start_next_round_outside_it(self):
        hw = offline_arm(self.start,self.adapter,self.cfg)
        rows = np.tile(self.start, (8,1))
        rows[:,2] -= .01 * np.arange(1,9)
        for chunk in (rows[:4], rows[4:]):
            hw.check_live_start()
            hw.execute(chunk,threading.Event(),Mock())
        self.assertEqual(hw.owner.launch.call_count,8)
        self.assertAlmostEqual(hw.observe()['flange_xyz_m'][2], .41)

    def test_contact_height_rejects_chunk_before_launch(self):
        hw = offline_arm(self.start,self.adapter,self.cfg)
        hw.min_height = .47
        rows = np.tile(self.start,(2,1))
        rows[:,2] = [.475,.46]
        with self.assertRaisesRegex(ValueError,"触台高度"):
            hw.execute(rows,threading.Event(),Mock())
        hw.owner.launch.assert_not_called()
