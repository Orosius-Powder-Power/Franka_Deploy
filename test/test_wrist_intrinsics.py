"""Compare the installed projection with the frozen 30 mm checkerboard result."""
from dataclasses import asdict
import json
from pathlib import Path
import unittest

from station_config import camera as config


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

    def test_output_view_scales_pixel_centres_and_preserves_angular_coefficients(self):
        for side in ('top', 'bottom'):
            raw = config.wrist_intrinsics(gripper_at=side, size_wh=(1280, 720))
            u, v = raw.project(.4, -.1, 1)
            for turn in (False, True):
                out = config.wrist_intrinsics(gripper_at=side, size_wh=(1280, 720),
                                              output_size_wh=(640, 360), rotate_180=turn)
                x, y = out.project(-.4, .1, 1) if turn else out.project(.4, -.1, 1)
                self.assertAlmostEqual(x, (1279 - u if turn else u) * .5 - .25, places=9)
                self.assertAlmostEqual(y, (719 - v if turn else v) * .5 - .25, places=9)
                self.assertEqual(out.fx, raw.fx / 2)
                self.assertEqual(out.fy, raw.fy / 2)
                self.assertEqual(out.p1, -raw.p1 if turn else raw.p1)
                self.assertEqual(out.p2, -raw.p2 if turn else raw.p2)

    def test_no_implicit_crop_pad_or_rotation(self):
        for size in [(640, 640), (0, 0), (-640, -360), (640, 359)]:
            with self.assertRaises(ValueError):
                config.wrist_intrinsics(gripper_at='top', size_wh=(1280, 720), output_size_wh=size)
        with self.assertRaises(ValueError):
            config.wrist_intrinsics(gripper_at='top', size_wh=(1280, 720), rotate_180='false')

    def test_reject_unknown_orientation_thumbnail_and_invalid_points(self):
        for side, size in [('auto', (1280, 720)), ('top', (640, 360)), ('bottom', (720, 1280))]:
            with self.assertRaises(ValueError):
                config.wrist_intrinsics(gripper_at=side, size_wh=size)
        lens = config.wrist_intrinsics(gripper_at='top', size_wh=(1280, 720))
        for point in [(0, 0, 0), (0, 0, -1), (float('nan'), 0, 1), (0, 0, float('inf'))]:
            with self.assertRaises(ValueError):
                lens.project(*point)
