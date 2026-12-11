"""Offline checks for the policy/physical boundary. Never opens a device."""
import json
import tempfile
import threading
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import numpy as np
from roboapi.config import WorkspaceConfig
from hardware import HOME_JOINTS, Hardware, contact_height, validate_action_rows


class HardwareTests(unittest.TestCase):
    def setUp(self):
        self.row = np.array([-.13, -.46, .49, 0., 1., 0., 0., .3])
        self.workspace = WorkspaceConfig()

    def validate(self, rows, bounds=None, min_height=.22):
        return validate_action_rows(rows, self.row, self.workspace, lambda row: row[:3],
                                    bounds, min_height)

    def test_quaternion_sign_is_same_orientation(self):
        other = self.row.copy()
        other[3:7] *= -1
        self.assertEqual(self.validate([other]).shape, (1, 8))

    @patch.dict("os.environ", clear=True)
    def test_no_implicit_home_box_on_any_axis(self):
        self.assertIsNone(Hardware()._bounds())
        for axis in range(3):
            for sign in (-1, 1):
                rows = np.tile(self.row, (6, 1))
                rows[:, axis] += sign * .015 * np.arange(1, 7)
                np.testing.assert_allclose(self.validate(rows), rows)

    def test_explicit_bounds_are_stationary_even_with_small_steps(self):
        rows = [self.row + [x, 0., 0., 0., 0., 0., 0., 0.] for x in (.016, .032)]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cell.json"
            path.write_text(json.dumps(dict(flange_min_m=[-.2,-.6,.3], flange_max_m=[-.1,-.4,.6])))
            with self.assertRaisesRegex(ValueError, "第 2 行目标超出自定义工位范围"):
                self.validate(rows, Hardware(workcell=path)._bounds())

    def test_task_workspace_and_single_step_limits_still_apply(self):
        self.workspace.max_xyz_m[0] = self.row[0] + .028
        rows = [self.row + [x, 0., 0., 0., 0., 0., 0., 0.] for x in (.016, .032)]
        with self.assertRaisesRegex(ValueError, "任务空间"):
            self.validate(rows)
        with self.assertRaisesRegex(ValueError, "单步上限"):
            self.validate([rows[-1]])

    def test_contact_height_uses_task_frame_and_checks_entire_chunk(self):
        profile = Mock(plane_native_poses7=[np.array([x,0.,.14]) for x in range(3)])
        adapter = Mock()
        adapter.to_task.side_effect = lambda p: p + [0.,0.,.08]
        height = contact_height(profile, adapter)
        self.assertAlmostEqual(height, .22)
        self.row[2] = .24
        rows = np.tile(self.row, (2,1))
        rows[:,2] = [.225,.215]
        with self.assertRaisesRegex(ValueError, "第 2 行目标低于标定触台高度"):
            self.validate(rows, min_height=height)
        self.row[2] = .21
        with self.assertRaisesRegex(ValueError, "实测起点低于"):
            self.validate(rows, min_height=height)

    def test_invalid_quaternion(self):
        row = self.row.copy()
        row[3:7] = 0.
        with self.assertRaisesRegex(ValueError, "四元数"):
            self.validate([row])

    def test_fault_stops_hardware_before_propagating(self):
        hw = Hardware()
        hw.owner = Mock()
        hw.owner.arm.is_in_control = True
        hw.hand = Mock()
        hw.hand_commanded = True
        hw._preflight = Mock(side_effect=TimeoutError("deadline"))
        dispatched = Mock()
        with self.assertRaisesRegex(TimeoutError, "deadline"):
            hw.execute([], threading.Event(), dispatched)
        dispatched.assert_not_called()
        hw.owner.arm.stop.assert_called_once_with()
        hw.hand._cmd_activate.assert_called_once_with()

    def test_stop_error_does_not_skip_gripper_or_lose_initial_cause(self):
        hw = Hardware()
        hw.owner = Mock()
        hw.owner.arm.is_in_control = True
        hw.owner.arm.stop.side_effect = OSError("link dropped")
        hw.hand = Mock()
        hw.hand_commanded = True
        event = threading.Event()
        event.set()
        with self.assertRaisesRegex(RuntimeError, "link dropped") as caught:
            hw.execute([], event, Mock())
        self.assertIsInstance(caught.exception.__cause__, InterruptedError)
        hw.hand._cmd_activate.assert_called_once_with()




class GripperEchoTest(unittest.TestCase):
    def test_fully_open_uses_matching_firmware_completion(self):
        from hardware import hand_finished
        sample = dict(goto=True,echo=0,pos=3,obj=3)
        self.assertTrue(hand_finished(sample,0))
        self.assertFalse(hand_finished(sample,1))
        self.assertFalse(hand_finished(dict(sample,obj=0),0))


class HomeValidationTest(unittest.TestCase):
    def setUp(self):
        self.hw = Hardware()
        self.hw.owner = Mock()
        self.hw.owner.arm.is_in_control = False
        self.start = Mock(q=list(HOME_JOINTS))
        self.hw._preflight = Mock(return_value=self.start)
        self.cancel = threading.Event()

    def feedback(self, stamps):
        samples = []
        for stamp in stamps:
            sample = Mock(q=HOME_JOINTS, dq=[0.] * 7)
            sample.time.to_sec.return_value = stamp
            samples.append(sample)
        self.hw._check_idle = Mock(side_effect=samples)

    @patch("hardware.time.sleep")
    @patch("hardware.reset_connected")
    def test_already_home_requires_fresh_feedback_without_moving(self, reset, sleep):
        self.feedback([i / 20 for i in range(11)])
        result = self.hw.home(self.cancel)
        reset.assert_not_called()
        self.assertFalse(result["moved"])
        self.assertEqual(result["samples"], 11)

    @patch("hardware.time.sleep")
    @patch("hardware.reset_connected")
    def test_return_once_then_verify(self, reset, sleep):
        self.start.q[4] += .025
        self.feedback([i / 20 for i in range(11)])
        result = self.hw.home(self.cancel, self.start.q)
        reset.assert_called_once_with(self.hw.robot, self.cancel)
        self.assertTrue(result["moved"])
        self.assertAlmostEqual(result["start_error_rad"], .025)

    @patch("hardware.reset_connected")
    def test_changed_start_raises_before_motion(self, reset):
        self.start.q[0] += .02
        with self.assertRaisesRegex(RuntimeError, "已改变"):
            self.hw.home(self.cancel, HOME_JOINTS)
        reset.assert_not_called()

    @patch("hardware.time.sleep")
    def test_duplicate_or_gapped_feedback_is_rejected(self, sleep):
        for stamps in ([1., 1.], [1., 1.6]):
            self.feedback(stamps)
            with self.assertRaisesRegex(RuntimeError, "FCI"):
                self.hw.home(self.cancel)


if __name__ == "__main__":
    unittest.main()
