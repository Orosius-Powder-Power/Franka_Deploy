"""Compare the installed projection with the frozen 30 mm checkerboard result."""
from dataclasses import asdict
import json
from pathlib import Path
import unittest

from Poke import config


RESULT = (Path(__file__).resolve().parents[1] / 'docs' / 'poke-fr3-calibration'
          / '腕相机内参-办公室硬板补采-20261215.json')


class WristIntrinsicsTest(unittest.TestCase):
    def test_both_profiles_match_frozen_parameters_and_example_rays(self):
        result = json.loads(RESULT.read_text(encoding='utf-8'))
        self.assertEqual(result['id'], config.WRIST_CALIBRATION_ID)
        self.assertEqual(result['model'], 'axis7t')
        for side, name in [('top', 'native_gripper_top'), ('bottom', 'reference_gripper_bottom')]:
            with self.subTest(profile=name):
                profile = result['profiles'][name]
                lens = config.wrist_intrinsics(gripper_at=side, size_wh=tuple(result['size_wh']))
                self.assertEqual(asdict(lens), profile['parameters'])
                self.assertEqual([list(row) for row in lens.K_px], profile['K_px'])
                for xyz, uv in zip(profile['example_camera_xyz'], profile['example_uv']):
                    u, v = lens.project(*xyz)
                    self.assertAlmostEqual(u, uv[0], places=9)
                    self.assertAlmostEqual(v, uv[1], places=9)

    def test_rotation_also_changes_the_optical_frame(self):
        top = config.wrist_intrinsics(gripper_at='top', size_wh=(1280, 720))
        bottom = config.wrist_intrinsics(gripper_at='bottom', size_wh=(1280, 720))
        for x, y, z in [(0, 0, 1), (1.3, -.4, 1), (-.2, .1, .3)]:
            u, v = top.project(x, y, z)
            rotated_u, rotated_v = bottom.project(-x, -y, z)
            self.assertAlmostEqual(rotated_u, 1279 - u, places=9)
            self.assertAlmostEqual(rotated_v, 719 - v, places=9)

    def test_reject_unknown_orientation_thumbnail_and_invalid_points(self):
        for side, size in [('auto', (1280, 720)), ('top', (640, 360)), ('bottom', (720, 1280))]:
            with self.assertRaises(ValueError):
                config.wrist_intrinsics(gripper_at=side, size_wh=size)
        lens = config.wrist_intrinsics(gripper_at='top', size_wh=(1280, 720))
        for point in [(0, 0, 0), (0, 0, -1), (float('nan'), 0, 1), (0, 0, float('inf'))]:
            with self.assertRaises(ValueError):
                lens.project(*point)
