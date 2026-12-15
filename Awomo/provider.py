"""Stateless Awomo dual-PiPER policies with one active right arm."""
from __future__ import annotations

import base64
import http.client
import io
import math
import threading
import time
import uuid
from collections import deque

import httpx
from PIL import Image, ImageOps

from model_provider import HistorySession, Prediction
from station_config import robot

from .config import (BASE_URL, CAMERAS, DIGUA, FRAME_SIZE, HISTORY_S, HISTORY_TOLERANCE_S,
                     LAYOUT, MODELS, VIEW_SKEW_S, api_key)
from .single import arm_summary, left_placeholder
from .piper_bridge import PIPER_MAX_OPENING_M, PiperBridge


def _check_schema(schema, model):
    contract = schema['input_contract']
    state = contract['state']
    output = schema['output']
    props = schema['request_schema']['properties']
    groups = [(g['role'], g['offset_seconds']) for g in contract['image_groups']]
    if (schema['model'] != model or schema.get('stateless') is not True
            or not contract['id'] or 'views' not in contract['layouts']
            or props['preprocessing'].get('const') != 'raw_views_v1'
            or schema['cameras'] != CAMERAS or list(FRAME_SIZE) not in schema['image_sizes']
            or groups != [('history', -HISTORY_S), ('current', 0)]
            or state['shape'] != [14] or state['layout'] != LAYOUT
            or state.get('gripper_range') != [0, PIPER_MAX_OPENING_M]
            or output['shape'] != [24, 14] or output['model_action_hz'] != 15
            or any(s['joint_unit'] != 'rad' or s['gripper_unit'] != 'm' for s in (state, output))):
        raise ValueError(f'{model} 的观测或动作契约与 Piper 适配不一致')


class AwomoProvider:
    name = 'awomo'

    def _request(self, endpoint, body=None):
        key = api_key()
        try:
            with httpx.Client(base_url=BASE_URL, trust_env=False,
                              timeout=httpx.Timeout(180 if body else 12, connect=12 if body else 6),
                              headers={'Authorization': 'Bearer ' + key}) as client:
                response = client.get(endpoint) if body is None else client.post(endpoint, json=body)
        except httpx.TransportError as exc:
            raise RuntimeError(f'Awomo {endpoint} 连接异常 · {type(exc).__name__}') from None
        if not response.is_success:
            hint = {401: '请更新 Awomo 密钥', 403: '请检查模型权限', 422: '请核对输入格式和时间戳'}
            detail = hint.get(response.status_code, response.headers.get('X-Request-ID', ''))
            raise RuntimeError(f'Awomo {endpoint} HTTP {response.status_code} {detail}')
        return response.json()

    def models(self):
        available = {m['id'] for m in self._request('models')['data']}
        result = []
        for model, label in MODELS.items():
            if model in available:
                result.append(dict(id=model, label=label, compatible=True, provider=self.name, reason=''))
        return result

    def open(self, model_id):
        if model_id not in MODELS:
            raise ValueError('未知的 Awomo 模型')
        schema = self._request(f'models/{model_id}/schema')
        _check_schema(schema, model_id)
        return AwomoSession(self, schema)


def _jpeg(image):
    buf = io.BytesIO()
    image.save(buf, format='JPEG', quality=95)
    return buf.getvalue()


def _view(jpeg, rotate=False):
    with Image.open(io.BytesIO(jpeg)) as image:
        image = ImageOps.pad(image.convert('RGB'), FRAME_SIZE)
        if rotate:
            image = image.transpose(Image.Transpose.ROTATE_180)
        return _jpeg(image)


def _url(jpeg):
    return 'data:image/jpeg;base64,' + base64.b64encode(jpeg).decode('ascii')


BLACK_VIEW = _url(_jpeg(Image.new('RGB', FRAME_SIZE)))


def _group(role, frame, epoch, *, rotate=False, front=None):
    wrist, stamp = frame
    images = dict(front=BLACK_VIEW, left_wrist=BLACK_VIEW, right_wrist=_url(_view(wrist, rotate)))
    stamps = dict.fromkeys(CAMERAS, stamp + epoch)
    if front is not None:
        images['front'] = _url(_view(front[0]))
        stamps['front'] = front[1] + epoch
    return dict(role=role, images=images, timestamps=stamps)


class CameraHistory:
    """Short per-job JPEG buffer. Camera timestamps use the host monotonic clock."""

    def __init__(self, camera, include_front):
        self.camera = camera
        self.include_front = include_front
        self.frames = deque(maxlen=50)
        self.lock = threading.Lock()
        self.done = threading.Event()
        self.thread = None

    def sample(self, wrist):
        front = None
        if self.include_front:
            front = self.camera('front')
            if not abs(front[1] - wrist[1]) <= VIEW_SKEW_S:
                raise RuntimeError('Awomo 前视和腕部帧相差超过 100 ms，请检查相机')
        return wrist, front

    def start(self, cancel, first=None):
        if first is not None:
            self.frames.append(first)
        self.thread = threading.Thread(target=self._record, args=(cancel,), daemon=True, name='awomo-history')
        self.thread.start()

    def _record(self, cancel):
        # Sample during inference and execution, including motion between rounds.
        while not self.done.wait(.06) and not cancel.is_set():
            try:
                pair = self.sample(self.camera('wrist'))
            except (OSError, RuntimeError, ValueError, http.client.HTTPException):
                continue
            with self.lock:
                if not self.frames or pair[0][1] > self.frames[-1][0][1]:
                    self.frames.append(pair)

    def nearest(self, current):
        # Both real cameras must match t-1.6. Never repeat an old or stale frame.
        with self.lock:
            candidates = list(self.frames)
        best, error = None, HISTORY_TOLERANCE_S
        for pair in candidates:
            diff = max(abs(now[1] - past[1] - HISTORY_S)
                       for now, past in zip(current, pair) if now is not None)
            if diff <= error:
                best, error = pair, diff
        return best

    def close(self):
        self.done.set()
        if self.thread is not None:
            self.thread.join()
        self.frames.clear()


def _response_rows(data, model, observation_id):
    meta = data['metadata']
    if (not isinstance(data.get('id'), str) or not data['id'] or data.get('model') != model
            or meta.get('observation_id') != observation_id
            or meta.get('action_schema') != 'piper_dual_joint14_absolute_v1'
            or meta.get('action_shape') != [24, 14] or meta.get('model_action_hz') != 15
            or meta.get('joint_unit') != 'rad' or meta.get('gripper_unit') != 'm'):
        raise ValueError('Awomo 返回的请求标识、模型、观测编号或动作格式不匹配')
    rows = data.get('output')
    if (not isinstance(rows, list) or len(rows) != 24
            or any(not isinstance(row, list) or len(row) != 14
                   or not all(type(v) in (int, float) and math.isfinite(v) for v in row)
                   for row in rows)):
        raise ValueError('Awomo 需要 24×14 的有限数值动作')
    return rows


class AwomoSession(HistorySession):
    def __init__(self, provider, schema):
        self.provider = provider
        self.schema = schema
        self.bridge = None
        self.left = left_placeholder(schema)
        self.rotate = True
        self.history = CameraHistory(None, False)
        self.multi_round = False
        self.sampling_note = ''

    def configure(self, camera, *, rotate, include_front, rounds):
        self.rotate = rotate
        self.history = CameraHistory(camera, include_front)
        self.multi_round = rounds > 1
        views = '前视 + 右腕' if include_front else '仅右腕'
        orientation = '旋转 180°' if rotate else '原方向'
        source = self.schema['training_id'] + ' 归一化中点'
        if self.schema['model'] == DIGUA:
            source = '暂用 T0034 中点，地瓜统计文件未核实'
        return f'Awomo · {views} · 腕部{orientation} · 左臂占位 {source} · 仅映射右臂'

    def capture(self, hardware, stable_wrist, cancel):
        if self.bridge is None:
            self.bridge = PiperBridge(hardware.adapter)
        epoch = time.time() - time.monotonic()
        current = self.history.sample(stable_wrist())
        history = self.history.nearest(current)
        if self.multi_round and self.history.thread is None:
            # Include the initial observation period for short preview requests.
            self.history.start(cancel, current)
        source = '连续采集'
        if history is None:
            # First observation or a gap in the buffer. Collect a real pair at rest.
            source = '静止采样'
            history = current
            if cancel.wait(max(0, history[0][1] + HISTORY_S - time.monotonic() - .04)):
                raise InterruptedError('操作已停止')
            current = self.history.sample(stable_wrist())
        measured = hardware.observe()
        for now, past in zip(current, history):
            if now is None:
                continue
            if not abs(now[1] - past[1] - HISTORY_S) <= HISTORY_TOLERANCE_S:
                raise RuntimeError('相机历史帧与当前帧间隔偏离 1.6 秒')
            if not 0 <= measured['timestamp'] - now[1] <= .35:
                raise RuntimeError('Awomo 状态与当前相机帧不同步')
        delta = current[0][1] - history[0][1]
        self.sampling_note = f'{source} · 腕部历史间隔 {delta:.3f} s'
        if current[1] is not None:
            skew = max(abs(w[1] - f[1]) for w, f in (history, current))
            self.sampling_note += f' · 两视角最大时间差 {skew * 1000:.0f} ms'
        state = self.left + self.bridge.right_state(measured['state'])
        groups = [_group(role, wrist, epoch, rotate=self.rotate, front=front)
                  for role, (wrist, front) in [('history', history), ('current', current)]]
        return measured, state, current[0][0], groups

    def infer(self, state, images, instruction):
        if self.bridge is None:
            raise RuntimeError('尚未建立 Piper 与 FR3 的位姿映射')
        model = self.schema['model']
        obs_id = uuid.uuid4().hex
        body = dict(model=model, input_contract=self.schema['input_contract']['id'],
                    image_layout='views', preprocessing='raw_views_v1', image_groups=images,
                    instruction=instruction, state=state, observation_id=obs_id,
                    include_model_image=True, include_prediction_image=True)
        if 'defer_prediction_image' in self.schema['request_schema']['properties']:
            body['defer_prediction_image'] = False
        data = self.provider._request('infer', body)
        rows = _response_rows(data, model, obs_id)
        trace = data['metadata'].get('trace') or {}
        if (trace.get('statistics_sha256') != self.schema['statistics_sha256']
                or trace.get('checkpoint_sha256') != self.schema['weights_sha256']
                or trace.get('input_contract') != self.schema['input_contract']['id']
                or trace.get('condition_time_offsets_seconds') != [-HISTORY_S, 0]):
            raise ValueError('Awomo 响应中的权重、统计或历史帧配置与当前部署不一致')
        info = data['metadata'].get('prediction_image') or {}
        status = info.get('status', 'missing')
        image = data.get('prediction_image') if status == 'ready' else None
        try:
            actions = self.bridge.actions(rows)
            error = ''
        except ValueError as exc:
            # Keep the raw policy output and previews available for diagnosis.
            actions, error = [], str(exc)
        note = arm_summary(state, rows)
        wide = sum(row[13] > robot.GRIPPER_OPENING_M for row in rows)
        if wide and not error:
            note += f' · {wide} 步右夹爪目标超过 {robot.GRIPPER_OPENING_M * 1000:g} mm，已映射为 2F-85 全开'
        return Prediction(actions, image, data['id'], model_image=data.get('model_image'),
                          raw_actions=rows, prediction_status=status,
                          prediction_offset_s=info.get('offset_seconds'), mapping_error=error,
                          mapping_note=note)

    def report(self, executed_steps, status):
        # The platform is stateless. Workbench records the actual dispatch count locally.
        pass

    def close(self, reason='stopped'):
        self.history.close()
        self.bridge = None
