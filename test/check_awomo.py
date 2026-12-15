"""Exercise the real Awomo API using synthetic images and virtual feedback only."""
import argparse
import base64
import io
import threading
from types import SimpleNamespace

import numpy as np
from PIL import Image, ImageDraw
from scipy.spatial.transform import Rotation

from Awomo.config import MODELS
from Awomo.provider import AwomoProvider, BLACK_VIEW, _jpeg
from station_config.robot import HOME_JOINTS
from franka_infra.control.kinematics import fk


def synthetic_frame(x):
    image = Image.new('RGB', (640, 360), (130, 156, 168))
    draw = ImageDraw.Draw(image)
    for edge in [200, 425]:
        draw.rectangle((edge, 0, edge + 15, 60), fill='black')
    draw.ellipse((x, 140, x + 75, 215), fill='yellow')
    return _jpeg(image)


def check(model):
    session = AwomoProvider().open(model)
    try:
        # Deliberately use synthetic monotonic timestamps. No FCI, camera or gripper.
        adapter = SimpleNamespace(task_from_base=np.eye(4), native_from_tool=np.eye(4))
        pose = fk(np.asarray(HOME_JOINTS)).T_flange
        state = [*pose[:3, 3], *Rotation.from_matrix(pose[:3, :3]).as_quat(), 1.]
        hw = SimpleNamespace(adapter=adapter, observe=lambda: dict(state=state, timestamp=12.04))
        frames = iter([(synthetic_frame(274), 10.4), (synthetic_frame(280), 12.)])
        _, payload, _, groups = session.capture(hw, frames.__next__, threading.Event())
        for group in groups:
            if any(group['images'][key] != BLACK_VIEW for key in ('front', 'left_wrist')):
                raise ValueError('意外的额外视角')
        result = session.infer(payload, groups, 'Hold the right gripper still.')
        if result.mapping_error:
            raise ValueError(result.mapping_error)
        if np.shape(result.actions) != (24, 8) or not np.isfinite(result.actions).all():
            raise ValueError('FR3 映射形状或数值异常')
        if result.prediction_status != 'ready' or result.prediction_offset_s != 1.6:
            raise ValueError(f'预测图未就绪 · {result.prediction_status}')
        for uri, fmt in [(result.model_image, 'PNG'), (result.predicted_image, 'JPEG')]:
            if not uri:
                raise ValueError(f'缺少 {fmt} 图像')
            with Image.open(io.BytesIO(base64.b64decode(uri.split(',')[1], validate=True))) as im:
                im.load()
                if im.size != (320, 288) or im.format != fmt:
                    raise ValueError(f'图像协议异常 · {im.format} {im.size}')
        print(f'{MODELS[model]} · 24×14 → 24×8 · 预览和预测图 320×288 · {result.request_id}', flush=True)
    finally:
        session.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='向 Awomo 提交合成测试数据，每个选定模型一次，不访问硬件。')
    parser.add_argument('--model', choices=MODELS.values())
    args = parser.parse_args()
    failed = False
    for name, label in MODELS.items():
        if not args.model or args.model == label:
            try:
                check(name)
            except Exception as exc:
                print(f'{label} · 验证失败 · {exc}', flush=True)
                failed = True
    raise SystemExit(int(failed))
