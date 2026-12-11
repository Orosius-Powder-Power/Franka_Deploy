import io
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock
from PIL import Image
from workbench import Workbench


class WorkbenchTest(unittest.TestCase):
    def setUp(self):
        self.provider = MagicMock()
        self.provider.models.return_value = [
            dict(id='mono',compatible=True),dict(id='dual',compatible=False)]
        self.session = self.provider.open.return_value
        self.state = [0.,0.,.4,0.,0.,0.,1.,.8]
        self.session.infer.return_value = SimpleNamespace(actions=[self.state],request_id='test',predicted_image=None)
        self.arm = MagicMock()
        self.arm.__enter__.return_value = self.arm
        self.arm.observe.return_value = dict(q=[0.]*7,state=self.state,flange_xyz_m=[.45,0.,.3],robot_time_s=1.)
        buf=io.BytesIO()
        Image.new('RGB',(24,16)).save(buf,format='JPEG')
        self.app=Workbench({'p':self.provider},lambda:self.arm,lambda role:(buf.getvalue(),time.monotonic()))
        self.addCleanup(self.app.close)

    def run_mode(self, mode, rounds=1):
        self.app.start(dict(provider='p',model='mono',mode=mode,clearance=True,
                            rounds=rounds,instruction='保持当前位姿'))
        self.app.thread.join(2)
        return self.app.status()

    def test_preview_reports_zero_for_each_fresh_round(self):
        out=self.run_mode('preview',2)
        self.assertEqual(out['phase'],'completed')
        self.assertEqual(self.session.infer.call_count,2)
        self.assertEqual(self.arm.execute.call_count,0)
        self.assertEqual([c.args for c in self.session.report.call_args_list],[(0,'interrupted')]*2)
        self.assertEqual(self.app.frame(out['observation']['image'])[0],'image/png')

    def test_failure_after_final_dispatch_is_interrupted(self):
        def fail(rows,cancel,on_dispatch,verified):
            on_dispatch(1)
            raise RuntimeError('跟随失败')
        self.arm.execute.side_effect=fail
        self.arm.arm_status.return_value = dict(flange_xyz_m=[.45,.002,.3],robot_time_s=2.)
        status=self.run_mode('live')
        self.assertEqual(status['phase'],'error')
        self.assertEqual(status['verified_steps'],0)
        self.assertEqual(status['displacement_mm'],2.)
        self.assertEqual(status['measured'],self.arm.arm_status.return_value)
        self.session.report.assert_called_once_with(1,'interrupted')
        self.session.close.assert_called_once()

    def test_stale_readback_and_session_close_do_not_hide_motion_error(self):
        self.arm.execute.side_effect = RuntimeError("Motion finished commanded")
        self.arm.arm_status.return_value = self.arm.observe.return_value
        self.session.close.side_effect = TimeoutError("close timeout")
        status = self.run_mode('live')
        self.assertEqual(status['error'], "Motion finished commanded")
        self.assertIsNone(status['measured'])
        self.assertIsNone(status['displacement_mm'])
        self.assertIn("close timeout", status['events'][-1])

    def test_completed_dispatch(self):
        def execute(rows,cancel,callback,verified):
            callback(len(rows))
            verified(len(rows), self.arm.observe.return_value)
        self.arm.execute.side_effect=execute
        status = self.run_mode('live')
        self.assertEqual(status['executed_steps'],1)
        self.assertEqual(status['verified_steps'],1)
        self.assertEqual(status['phase'],'completed')
        self.session.report.assert_called_once_with(1,'completed')

    def test_only_single_arm_models_selectable(self):
        self.assertEqual([m['id'] for m in self.app.catalog()['models']],['mono'])

    def test_wrist_rejects_a_damaged_frame_and_waits_for_new_timestamp(self):
        frame, stamp = self.app.camera('wrist')
        buf = io.BytesIO()
        Image.new('RGB', (24,16), 'red').save(buf, 'JPEG')
        self.app.camera = MagicMock(side_effect=[
            (frame,stamp), (buf.getvalue(),stamp+.08), (frame,stamp+.16),
            (frame,stamp+.16), (frame,stamp+.24)])
        self.assertEqual(self.app._stable_wrist(), (frame,stamp+.24))
        self.assertEqual(self.app.camera.call_count, 5)
