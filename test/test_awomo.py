"""No hardware or network. Exercise the PiPER contract and single-wrist boundary."""
import base64
import io
import json
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import numpy as np
from PIL import Image
from scipy.spatial.transform import Rotation

from Awomo.config import DEPLOYMENTS, DIGUA, LEFT_RANGES, MODELS
from Awomo.provider import AwomoProvider, BLACK_VIEW, CameraHistory, _response_rows, _jpeg
from Awomo.single import left_placeholder
from station_config.robot import HOME_JOINTS
from franka_infra.control.kinematics import fk
from Awomo.piper_bridge import PIPER_HOME, PiperBridge, piper_fk
from workbench import Workbench


SAMPLES = Path(__file__).resolve().parents[1] / 'Awomo' / 'Awomo_API'


class AwomoTest(unittest.TestCase):
    def setUp(self):
        self.provider = AwomoProvider()
        self.schema = json.loads((SAMPLES / 'piper-digua-sample/t0034-schema.json').read_bytes())
        # Keep the API contract test independent of private captures and request IDs.
        image = io.BytesIO()
        Image.new('RGB', (320, 288)).save(image, 'PNG')
        self.response = {
            'id': 'offline-test', 'model': self.schema['model'],
            'model_image': 'data:image/png;base64,' + base64.b64encode(image.getvalue()).decode(),
            'output': [[0.] * 14 for _ in range(24)],
            'metadata': {
                'observation_id': 'offline-observation', 'action_shape': [24, 14],
                'action_schema': 'piper_dual_joint14_absolute_v1', 'model_action_hz': 15,
                'joint_unit': 'rad', 'gripper_unit': 'm',
                'trace': {
                    'statistics_sha256': self.schema['statistics_sha256'],
                    'checkpoint_sha256': self.schema['weights_sha256'],
                    'input_contract': self.schema['input_contract']['id'],
                    'condition_time_offsets_seconds': [-1.6, 0.],
                },
            },
        }
        self.provider._request = Mock(return_value=self.schema)
        self.session = self.provider.open(self.schema['model'])
        adapter = SimpleNamespace(task_from_base=np.eye(4), native_from_tool=np.eye(4))
        self.bridge = PiperBridge(adapter)
        home = fk(np.array(HOME_JOINTS)).T_flange
        self.state = [*home[:3, 3], *Rotation.from_matrix(home[:3, :3]).as_quat(), .5]
        self.hw = SimpleNamespace(adapter=adapter, observe=lambda: dict(timestamp=12.05, state=self.state))

    def test_fk_and_right_only_transfer(self):
        np.testing.assert_allclose(piper_fk([0]*6)[:3, 3], [.056128, 0, .213266], atol=1e-6)
        row = self.session.left + self.bridge.right_state(self.state)
        np.testing.assert_allclose(row[7:13], PIPER_HOME)
        self.assertAlmostEqual(row[13], .0425)
        changed_left = [1.] * 7 + row[7:]
        np.testing.assert_allclose(self.bridge.actions([changed_left])[0], self.state, atol=1e-7)
        row[8] += .04
        row[12] += .03
        measured = self.bridge.actions([row])[0]
        np.testing.assert_allclose(self.bridge.right_state(measured), row[7:], atol=1e-5)
        row[13] = .096
        self.assertEqual(self.bridge.actions([row])[0][7], 1)
        row[13] = .11
        with self.assertRaises(ValueError):
            self.bridge.actions([row])
        with self.assertRaises(ValueError):
            self.bridge.right_state([3., 0., 5., 0., 0., 0., 1., 0.])

    def test_physical_placeholder_normalizes_to_zero_for_each_profile(self):
        for name, (training, weight, stats) in DEPLOYMENTS.items():
            schema = dict(self.schema, model=name, training_id=training, weights_sha256=weight,
                          statistics_sha256=stats)
            left = left_placeholder(schema)
            self.assertAlmostEqual(left[6], .04975, places=7)
            low, high = np.array(LEFT_RANGES[training], dtype=np.float32)
            encoded = np.array(left[:6] + [1 - left[6] / .1], dtype=np.float32)
            np.testing.assert_allclose(2 * (encoded - low) / (high - low) - 1, 0, atol=2e-7)
            for field in ('weights_sha256', 'statistics_sha256', 'training_id'):
                with self.assertRaisesRegex(ValueError, '部署'):
                    left_placeholder({**schema, field: 'unexpected'})
        digua = json.loads((SAMPLES / 'piper-digua-sample/piper-digua-schema.json').read_bytes())
        self.assertEqual(digua['model'], DIGUA)
        self.provider._request.return_value = digua
        session = self.provider.open(DIGUA)
        self.assertIn('暂用', session.configure(None, rotate=True, include_front=False, rounds=1))

    def test_rotation_and_opt_in_synchronized_front(self):
        image = Image.new('RGB', (1280, 720), 'black')
        image.paste('red', (0, 0, 320, 180))
        wrist = _jpeg(image)
        green = _jpeg(Image.new('RGB', (640, 360), 'lime'))
        for rotate in (True, False):
            camera = Mock(side_effect=[(green, 10.43), (green, 12.02)])
            self.session.configure(camera, rotate=rotate, include_front=True, rounds=1)
            frames = Mock(side_effect=[(wrist, 10.4), (wrist, 12.)])
            _, state, jpeg, groups = self.session.capture(self.hw, frames, threading.Event())
            self.assertEqual(jpeg, wrist)
            self.assertEqual(state[:7], self.session.left)
            self.assertEqual([c.args for c in camera.call_args_list], [('front',), ('front',)])
            for g, dt in zip(groups, (.03, .02)):
                self.assertAlmostEqual(g['timestamps']['front'] - g['timestamps']['right_wrist'], dt, places=5)
                self.assertEqual(g['images']['left_wrist'], BLACK_VIEW)
                for key, pos, channel in [('right_wrist', (620, 340) if rotate else (20, 20), 0),
                                          ('front', (20, 20), 1)]:
                    data = base64.b64decode(g['images'][key].split(',')[1])
                    with Image.open(io.BytesIO(data)) as frame:
                        self.assertEqual(frame.size, (640, 360))
                        self.assertGreater(frame.getpixel(pos)[channel], 230)

    def test_history_reuses_timed_motion_frame_without_static_wait(self):
        jpeg = _jpeg(Image.new('RGB', (640, 360), 'red'))
        black = base64.b64decode(BLACK_VIEW.split(',')[1])
        self.session.history.frames.extend([((black, 10.1), None), ((jpeg, 10.405), None),
                                            ((black, 10.49), None)])
        frames = Mock(side_effect=[(black, 12.)])
        _, _, _, groups = self.session.capture(self.hw, frames, threading.Event())
        self.assertIn('连续采集', self.session.sampling_note)
        self.assertEqual(frames.call_count, 1)
        self.assertNotEqual(groups[0]['images']['right_wrist'], BLACK_VIEW)
        self.assertEqual(groups[1]['images']['right_wrist'], BLACK_VIEW)
        self.assertIsNone(self.session.history.nearest(((jpeg, 15.), None)))

    def test_fast_second_round_can_use_first_sampling_period(self):
        jpeg = _jpeg(Image.new('RGB', (640, 360), 'red'))
        clock = iter([(jpeg, 10.4), (jpeg, 12.), (jpeg, 12.02)])
        self.session.configure(lambda role: (jpeg, 12.02), rotate=True, include_front=False, rounds=2)
        self.addCleanup(self.session.close)
        cancel = threading.Event()
        self.session.capture(self.hw, clock.__next__, cancel)
        self.assertIn('静止采样', self.session.sampling_note)
        self.session.capture(self.hw, clock.__next__, cancel)
        self.assertIn('连续采集', self.session.sampling_note)

    def test_sampler_lifecycle_and_out_of_sync_cameras(self):
        with self.assertRaisesRegex(RuntimeError, '100 ms'):
            CameraHistory(lambda role: (b'f', 3.2), True).sample((b'w', 3.))
        sampled = threading.Event()
        def camera(role):
            self.assertEqual(role, 'wrist')
            sampled.set()
            return b'w', time.monotonic()
        history = CameraHistory(camera, False)
        cancel = threading.Event()
        history.start(cancel)
        try:
            self.assertTrue(sampled.wait(1))
            cancel.set()
            history.thread.join(1)
            self.assertFalse(history.thread.is_alive())
        finally:
            history.close()
        self.assertFalse(history.thread.is_alive())
        self.assertEqual(len(history.frames), 0)

    def test_mismatched_inference_trace_never_reaches_bridge(self):
        self.session.bridge = Mock()
        def infer(endpoint, body):
            self.response['metadata']['observation_id'] = body['observation_id']
            self.response['metadata']['trace']['statistics_sha256'] = 'other'
            return self.response
        self.provider._request.side_effect = infer
        with self.assertRaisesRegex(ValueError, '部署不一致'):
            self.session.infer([0.] * 14, [], 'hold')
        self.session.bridge.actions.assert_not_called()

    def test_no_implicit_camera_upload(self):
        app = Workbench({'awomo': self.provider}, Mock(), Mock())
        self.addCleanup(app.close)
        for bad in [1, 'false', None, {}]:
            with self.assertRaisesRegex(ValueError, '视角'):
                app.start(dict(provider='awomo', mode='preview', model=self.schema['model'],
                               instruction='hold', rounds=1, include_front=bad))
        app.camera.assert_not_called()

    def test_only_wrist_and_real_intervals(self):
        buf = io.BytesIO()
        Image.new('RGB', (640, 360), 'blue').save(buf, format='JPEG')
        frames = Mock(side_effect=[(buf.getvalue(), 10.4), (buf.getvalue(), 12.)])
        _, state, _, groups = self.session.capture(self.hw, frames, threading.Event())
        self.assertEqual([g['role'] for g in groups], ['history', 'current'])
        for g in groups:
            images = g['images']
            self.assertEqual(images['front'], BLACK_VIEW)
            self.assertEqual(images['left_wrist'], BLACK_VIEW)
            wrist = base64.b64decode(images['right_wrist'].split(',')[1])
            with Image.open(io.BytesIO(wrist)) as image:
                self.assertGreater(image.getpixel((1, 1))[2], 240)
        self.assertAlmostEqual(groups[1]['timestamps']['right_wrist'] -
                               groups[0]['timestamps']['right_wrist'], 1.6, places=5)

        def infer(endpoint, body):
            self.assertEqual(endpoint, 'infer')
            self.assertTrue(body['include_model_image'] and body['include_prediction_image'])
            self.assertEqual(body['image_groups'], groups)
            self.assertNotIn('arm_mask', body)
            self.response['metadata']['observation_id'] = body['observation_id']
            self.response['metadata']['prediction_image'] = dict(status='ready', offset_seconds=1.6)
            self.response['prediction_image'] = images['right_wrist']
            self.response['output'] = [state] * 24
            return self.response

        self.provider._request.side_effect = infer
        pred = self.session.infer(state, groups, '用右夹爪保持静止')
        self.assertEqual(pred.prediction_offset_s, 1.6)
        self.assertEqual(pred.predicted_image, images['right_wrist'])
        self.assertEqual(np.shape(pred.actions), (24, 8))
        self.assertEqual(np.shape(pred.raw_actions), (24, 14))

    def test_cancel_and_bad_interval(self):
        stop = threading.Event()
        stop.set()
        with self.assertRaises(InterruptedError):
            self.session.capture(self.hw, lambda: (b'', 10.4), stop)
        frames = Mock(side_effect=[(b'', 11.), (b'', 12.)])
        with self.assertRaisesRegex(RuntimeError, '间隔'):
            self.session.capture(self.hw, frames, threading.Event())

    def test_schema_and_observation_must_match(self):
        self.provider._request.return_value = {'data': [{'id': name} for name in [*MODELS, 'other']]}
        self.assertEqual([m['id'] for m in self.provider.models()], list(MODELS))
        self.schema['output']['joint_unit'] = 'deg'
        self.provider._request.return_value = self.schema
        with self.assertRaises(ValueError):
            self.provider.open(self.schema['model'])
        data = self.response
        obs = data['metadata']['observation_id']
        self.assertEqual(len(_response_rows(data, data['model'], obs)), 24)
        with self.assertRaises(ValueError):
            _response_rows(data, data['model'], 'wrong')
        data['output'][-1][13] = float('nan')
        with self.assertRaises(ValueError):
            _response_rows(data, data['model'], obs)

    def test_live_entry_sends_only_mapped_rows_and_rejects_bad_last_row(self):
        arm = MagicMock()
        arm.__enter__.return_value = arm
        arm.adapter = self.hw.adapter
        arm.observe.return_value = dict(state=self.state, timestamp=12.05, q=list(HOME_JOINTS),
                                        flange_xyz_m=self.state[:3], robot_time_s=12.)
        def execute(rows, cancel, dispatched, verified):
            self.assertEqual(np.shape(rows), (24, 8))
            np.testing.assert_allclose(rows[0], self.state, atol=1e-6)
            dispatched(24)
            verified(24, arm.observe.return_value)
        arm.execute.side_effect = execute
        rows = [self.session.left + self.bridge.right_state(self.state) for _ in range(24)]
        def request(endpoint, body=None):
            if endpoint == 'models':
                return {'data': [{'id': self.schema['model']}]}
            if endpoint.endswith('/schema'):
                return self.schema
            self.assertEqual(endpoint, 'infer')
            self.response['metadata']['observation_id'] = body['observation_id']
            self.response['output'] = rows
            self.response['prediction_image'] = BLACK_VIEW
            self.response['metadata']['prediction_image'] = {'status': 'ready', 'offset_seconds': 1.6}
            return self.response
        self.provider._request.side_effect = request
        jpeg = base64.b64decode(BLACK_VIEW.split(',')[1])
        def camera(role):
            self.assertEqual(role, 'wrist')
            return jpeg, 12.
        app = Workbench({'awomo': self.provider}, lambda: arm, camera)
        self.addCleanup(app.close)
        def run():
            app._stable_wrist = Mock(side_effect=[(jpeg, 10.4), (jpeg, 12.)])
            app.start(dict(mode='live', clearance=True, model=self.schema['model'],
                           provider='awomo', rounds=1, instruction='hold'))
            app.thread.join(3)
            return app.status()
        first = run()
        self.assertEqual(first['phase'], 'completed', first['error'])
        self.assertEqual(first['verified_steps'], 24)
        self.assertEqual(app.frame(first['predicted_image']), ('image/jpeg', jpeg))
        self.assertEqual(app.frame(first['model_image'])[0], 'image/png')
        rows[-1][7] = 9.
        second = run()
        self.assertEqual(second['phase'], 'error')
        self.assertEqual(second['executed_steps'], 0)
        self.assertEqual(second['raw_actions'], rows)
        self.assertEqual(second['actions'], [])
        self.assertEqual(arm.execute.call_count, 1)
