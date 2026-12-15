"""Offline tests for the shared FR3 station. No real photos or hardware sessions."""
import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from station_config import camera, robot
from franka_control import reset
from Awomo.provider import _jpeg, _view
from hardware import Hardware
from workbench import observation_png


class StationCameraTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_hand_eye_changes_optical_axes_only(self):
        path = self.root / 'hand-eye.json'
        matrix = np.array([[0., -1, 0, .05], [1, 0, 0, -.04], [0, 0, 1, .07], [0, 0, 0, 1]])
        path.write_text(json.dumps(dict(intrinsics_id=camera.WRIST_CALIBRATION_ID,
                                        gripper_at='top', flange_T_camera_m=matrix.tolist())))
        with patch.object(camera, 'WRIST_HAND_EYE_FILE', path):
            top = camera.wrist_extrinsics(gripper_at='top')
            bottom = camera.wrist_extrinsics(gripper_at='bottom')
            rotated = camera.wrist_extrinsics(gripper_at='top', rotate_180=True)
        np.testing.assert_array_equal(top, matrix)
        np.testing.assert_array_equal(bottom, rotated)
        np.testing.assert_array_equal(bottom @ [-.4, .1, 1, 1], top @ [.4, -.1, 1, 1])

    def test_hand_eye_reference_requires_explicit_selection(self):
        official = self.root / 'wrist-hand-eye.json'
        ref = self.root / 'wrist-hand-eye-reference.json'
        matrix = np.array([[0., 0, 1, .04], [1, 0, 0, -.11], [0, 1, 0, .02], [0, 0, 0, 1]])
        record = dict(intrinsics_id=camera.WRIST_CALIBRATION_ID, gripper_at='bottom',
                      flange_T_camera_m=matrix.tolist())
        ref.write_text(json.dumps(dict(record, status='rough', active=False, motion_qualified=False)))
        with patch.object(camera, 'WRIST_HAND_EYE_FILE', official), \
                patch.object(camera, 'WRIST_HAND_EYE_REFERENCE_FILE', ref):
            with self.assertRaises(FileNotFoundError):
                camera.wrist_extrinsics(gripper_at='bottom')
            with self.assertRaises(ValueError):
                camera.wrist_extrinsics(gripper_at='bottom', path=ref)
            with self.assertWarnsRegex(RuntimeWarning, '离线参考'):
                native = camera.wrist_extrinsics(gripper_at='bottom', source='reference')
                turned = camera.wrist_extrinsics(gripper_at='bottom', rotate_180=True, source='reference')
                top = camera.wrist_extrinsics(gripper_at='top', source='reference')
            np.testing.assert_array_equal(native, matrix)
            np.testing.assert_array_equal(turned, matrix @ np.diag([-1, -1, 1, 1]))
            np.testing.assert_array_equal(top, turned)
            official.write_text(json.dumps(dict(record, status='calibrated', active=True,
                                                 motion_qualified=True, flange_T_camera_m=np.eye(4).tolist())))
            np.testing.assert_array_equal(camera.wrist_extrinsics(gripper_at='bottom'), np.eye(4))
            with self.assertRaises(ValueError):
                camera.wrist_extrinsics(gripper_at='bottom', path=official, source='reference')
            ref.unlink()
            with self.assertRaises(FileNotFoundError):
                camera.wrist_extrinsics(gripper_at='bottom', source='reference')

    def test_hand_eye_cannot_bypass_checks_with_a_custom_path(self):
        path = self.root / 'custom.json'
        record = dict(intrinsics_id=camera.WRIST_CALIBRATION_ID, gripper_at='bottom',
                      flange_T_camera_m=np.eye(4).tolist())
        for flags in [dict(status='rough'), dict(active=False), dict(motion_qualified=False),
                      dict(status='calibrated', active=True), dict(motion_qualified=True),
                      dict(status='rough', active=True, motion_qualified=False),
                      dict(status='rough', active=False, motion_qualified=0)]:
            path.write_text(json.dumps(dict(record, **flags)))
            for source in ('calibrated', 'reference'):
                with self.subTest(flags=flags, source=source), self.assertRaises(ValueError):
                    camera.wrist_extrinsics(gripper_at='bottom', path=path, source=source)
        rough = dict(record, status='rough', active=False, motion_qualified=False)
        for change in [dict(intrinsics_id='stale'), dict(gripper_at='left'),
                       dict(flange_T_camera_m=np.diag([-1, 1, 1, 1]).tolist())]:
            path.write_text(json.dumps(dict(rough, **change)))
            with self.assertRaises(ValueError):
                camera.wrist_extrinsics(gripper_at='bottom', source='reference', path=path)
        path.write_text(json.dumps(record))
        with self.assertRaises(ValueError):
            camera.wrist_extrinsics(gripper_at='bottom', source='automatic', path=path)

    def test_missing_stale_board_or_non_rigid_extrinsics_fail_explicitly(self):
        path = self.root / 'hand-eye.json'
        with self.assertRaises(FileNotFoundError):
            camera.wrist_extrinsics(gripper_at='top', path=path)
        fields = dict(intrinsics_id=camera.WRIST_CALIBRATION_ID, gripper_at='bottom')
        for record in [dict(fields, camera_T_board_m=np.eye(4).tolist()),
                       dict(fields, intrinsics_id='old', flange_T_camera_m=np.eye(4).tolist()),
                       dict(fields, flange_T_camera_m=np.diag([-1, 1, 1, 1]).tolist())]:
            path.write_text(json.dumps(record))
            with self.assertRaises(ValueError):
                camera.wrist_extrinsics(gripper_at='top', path=path)

    def test_factory_intrinsics_require_the_bound_device_and_native_size(self):
        (self.root / 'calibration').mkdir()
        params = dict(width=1280, height=720, fx=720, fy=720, cx=640, cy=360,
                      distortion='brown_conrady', coefficients=[0.] * 5)
        record = dict(device='test-camera', color=params)
        (self.root / 'calibration/factory-intrinsics.json').write_text(
            json.dumps(dict(front=record, rear=record)))
        (self.root / 'camera-sources.json').write_text(json.dumps(dict(front='test-camera', rear='other')))
        with patch.object(camera, 'CAMERA_ROOT', self.root):
            self.assertEqual(camera.factory_intrinsics('front', size_wh=(1280, 720)), params)
            for role, size in [('rear', (1280, 720)), ('front', (640, 360)), ('wrist', (1280, 720))]:
                with self.assertRaises(ValueError):
                    camera.factory_intrinsics(role, size_wh=size)

    def test_same_raw_ray_matches_poke_and_both_awomo_image_paths(self):
        size = camera.WRIST_SIZE_WH
        source = Image.new('RGB', size)
        raw = camera.wrist_intrinsics(gripper_at='top', size_wh=size)
        x, y = map(round, raw.project(.4, -.1, 1))
        source.paste('white', (x - 12, y - 12, x + 13, y + 13))
        frame = _jpeg(source)
        for encoded, turn in [(observation_png(frame), False), (_view(frame), False), (_view(frame, True), True)]:
            with Image.open(io.BytesIO(encoded)) as output:
                view = camera.wrist_intrinsics(gripper_at='top', size_wh=size,
                                               output_size_wh=output.size, rotate_180=turn)
                ys, xs = np.nonzero(np.asarray(output.convert('L')) > 127)
                predicted = view.project(-.4, .1, 1) if turn else view.project(.4, -.1, 1)
                np.testing.assert_allclose([xs.mean(), ys.mean()], predicted, atol=.55)


class StationRobotTest(unittest.TestCase):
    def test_native_reset_and_station_share_one_home(self):
        self.assertIs(robot.HOME_JOINTS, reset.HOME_JOINTS)
        self.assertEqual(robot.JOINT_TOLERANCE_RAD, reset.JOINT_TOLERANCE_RAD)
        self.assertEqual(len(robot.HOME_JOINTS), 7)

    @patch.dict('os.environ', {'FRANKA_CONFIG': 'station.yaml', 'FRANKA_WORKCELL': 'bounds.json'})
    def test_station_and_driver_agree_on_workcell_and_explicit_overrides(self):
        hw = Hardware()
        self.assertEqual(hw.config_path, robot.config_path())
        self.assertEqual(hw.workcell, robot.workcell_path())
        self.assertEqual(hw.config_path, Path('station.yaml'))
        self.assertEqual(hw.workcell, 'bounds.json')
        explicit = Hardware(config='other.yaml', workcell='other.json')
        self.assertEqual(explicit.config_path, Path('other.yaml'))
        self.assertEqual(explicit.workcell, 'other.json')

    @patch('roboapi.calibration.load_profile')
    def test_task_profile_retains_installation_identity_check(self, read):
        cfg = SimpleNamespace(arm=SimpleNamespace(type='franka', connection_id='arm'),
                              calibration=SimpleNamespace(profile_file='task.json', tool_id='flange'),
                              gripper=SimpleNamespace(type='modbus', connection_id='hand'),
                              camera=SimpleNamespace(type='usb', connection_id='wrist'))
        ids = ['franka', 'arm', 'flange', 'modbus', 'hand', 'usb', 'wrist']
        profile = robot.load_task_profile(cfg)
        read.assert_called_once_with('task.json')
        profile.validate.assert_called_once_with(hashlib.sha256(json.dumps(ids).encode()).hexdigest())
        profile.validate.side_effect = ValueError('wrong installation')
        with self.assertRaisesRegex(ValueError, 'wrong installation'):
            robot.load_task_profile(cfg)
