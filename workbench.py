"""One operator job, one hardware owner, one model session per instruction."""
import base64
from contextlib import closing
import http.client
import io
import math
import json
import logging
import threading
import time
import uuid

from PIL import Image, ImageChops, ImageStat
from model_provider import HistorySession
from station_config import camera as camera_config


def camera_frame(role):
    if role not in camera_config.CAMERA_ROLES:
        raise ValueError('未知相机')
    with closing(http.client.HTTPConnection(*camera_config.SERVICE_ADDRESS, timeout=1.5)) as conn:
        conn.request('GET', '/snapshot/' + role)
        response = conn.getresponse()
        if response.status != 200 or response.getheader('Content-Type') != 'image/jpeg':
            raise RuntimeError(f'{role} 相机暂无实时画面')
        stamp = float(response.getheader('X-Frame-Monotonic-S', 'nan'))
        if not 0 <= time.monotonic() - stamp < 1:
            raise RuntimeError(f'{role} 相机画面已过期')
        return response.read(), stamp


def observation_png(jpeg):
    with Image.open(io.BytesIO(jpeg)) as src:
        image = src.convert('RGB')
        image.thumbnail((640, 640), Image.Resampling.LANCZOS if hasattr(Image, 'Resampling') else Image.LANCZOS)
        buf = io.BytesIO()
        image.save(buf, format='PNG')
        return buf.getvalue()


class Workbench:
    def __init__(self, providers, hardware, camera=camera_frame):
        self.providers, self.hardware, self.camera = providers, hardware, camera
        self.lock = threading.RLock()
        self.catalog_lock = threading.Lock()
        self.catalog_time = 0
        self.catalog_data = None
        self.owner = threading.Lock()
        self.cancel = threading.Event()
        self.closed = threading.Event()
        self.thread = None
        self.last_heartbeat = 0
        self.frames = {}
        self.info = self._new_status()
        self.watcher = threading.Thread(target=self._watch, daemon=True)
        self.watcher.start()

    @staticmethod
    def _new_status():
        return dict(phase='idle', id=None, mode=None, round=0, rounds=0, error='',
                    events=[], actions=[], predicted_image=None, observation=None,
                    provider=None, model=None, raw_actions=None, model_image=None,
                    prediction_status='', prediction_offset_s=None, mapping_error='',
                    executed_steps=0, verified_steps=0, displacement_mm=None, stage='',
                    measured=None, heartbeat_required=False)

    def catalog(self):
        with self.catalog_lock:
            if self.catalog_data is not None and time.monotonic()-self.catalog_time < 20:
                return self.catalog_data
            models, errors = [], []
            for name, provider in self.providers.items():
                try:
                    models.extend(dict(row, provider=name) for row in provider.models() if row['compatible'])
                except Exception as e:
                    errors.append(f'{name} · {e}')
            self.catalog_data = dict(models=models, errors=errors)
            self.catalog_time = time.monotonic()
            return self.catalog_data

    def status(self):
        with self.lock:
            return {**self.info, 'events': list(self.info['events'])}

    def update(self, **fields):
        with self.lock:
            self.info.update(fields)

    def event(self, message):
        with self.lock:
            self.info['events'].append(message)

    def frame(self, path):
        with self.lock:
            return self.frames[path]

    def _image(self, slot, mime, data):
        with self.lock:
            prefix = f"/frames/{self.info['id']}/"
            for old in list(self.frames):
                if old.endswith('/'+slot):
                    del self.frames[old]
            path = prefix + f"{self.info['round']}/{slot}"
            self.frames[path] = mime, data
            return path

    def _preview(self, slot, uri):
        if not uri:
            return None
        try:
            prefix, encoded = uri.split(',', 1)
            if prefix not in ('data:image/jpeg;base64', 'data:image/png;base64'):
                raise ValueError('图像格式无效')
            data = base64.b64decode(encoded, validate=True)
            mime = prefix[5:].split(';')[0]
            with Image.open(io.BytesIO(data)) as image:
                if Image.MIME[image.format] != mime or image.width * image.height > 16000000:
                    raise ValueError('图像内容与格式不符')
                image.verify()
            return self._image(slot, mime, data)
        except (AttributeError, ValueError, OSError, KeyError, Image.DecompressionBombError):
            self.event('模型输入预览解码失败' if slot == 'model' else '预测图解码失败')
            return None

    def observe(self):
        if not self.owner.acquire(False):
            raise ValueError('当前任务占用控制连接')
        try:
            with self.hardware() as arm:
                measured = arm.arm_status()
            self.update(measured=measured)
            return dict(measured=measured)
        finally:
            self.owner.release()

    def start(self, args, home=False):
        mode = 'home' if home else args.get('mode')
        if not home and mode not in ('live','preview'):
            raise ValueError('请选择控制模式')
        if mode in ('live','home') and args.get('clearance') is not True:
            raise ValueError('请现场核对本次运动路径净空')
        if not home:
            rounds = args.get('rounds')
            if type(rounds) is not int or not 1 <= rounds <= 48:
                raise ValueError('轮数应为 1–48 的整数')
            instruction = args.get('instruction')
            if not isinstance(instruction,str) or not 0 < len(instruction.strip()) <= 2000:
                raise ValueError('请输入 1–2000 字的指令')
            for key in ('include_front', 'rotate_wrist'):
                if key in args and (args.get('provider') != 'awomo' or type(args[key]) is not bool):
                    raise ValueError('请核对 Awomo 单臂视角参数')
            # The page already loaded this catalog. Avoid delaying a start request
            # behind other platforms' network calls. open() checks the selected schema.
            catalog = self.catalog_data or self.catalog()
            if (args.get('provider'), args.get('model')) not in {
                    (r['provider'], r['id']) for r in catalog['models']}:
                raise ValueError('请选择当前账号可用的模型')
        with self.lock:
            if not self.owner.acquire(False):
                raise ValueError('当前任务正在运行或释放设备')
            self.info = self._new_status()
            self.frames.clear()
            self.cancel = threading.Event()
            self.last_heartbeat = time.monotonic()
            job_id = uuid.uuid4().hex
            self.info.update(id=job_id, phase='running', mode=mode, rounds=0 if home else rounds,
                             provider=args.get('provider'), model=args.get('model'),
                             include_front=not home and args.get('include_front', False),
                             heartbeat_required=True, stage='检查设备')
            self.thread = threading.Thread(target=self._run, args=(mode,dict(args)), daemon=False)
            try:
                self.thread.start()
            except BaseException:
                self.owner.release()
                self.info = self._new_status()
                raise
            return {'id':job_id}

    def heartbeat(self, job_id):
        with self.lock:
            if self.info['id'] == job_id:
                self.last_heartbeat = time.monotonic()

    def stop(self, reason='操作员停止'):
        with self.lock:
            if self.info['phase'] == 'running':
                self.cancel.set()
                self.info['phase'] = 'stopping'
                self.info['events'].append(reason)

    def _watch(self):
        while not self.closed.wait(.2):
            with self.lock:
                if self.info['phase']=='running' and time.monotonic()-self.last_heartbeat>8:
                    self.stop('操作页面心跳中断')
                check_camera = self.info['phase']=='running' and self.info['mode']=='live'
                check_front = self.info.get('include_front', False)
                job_id = self.info['id']
            if check_camera:
                try:
                    self.camera('wrist')
                    if check_front:
                        self.camera('front')
                except (OSError, RuntimeError, ValueError, http.client.HTTPException) as e:
                    with self.lock:
                        if self.info['id']==job_id:
                            self.stop(str(e))
                self.closed.wait(.55)

    def _check(self):
        if self.cancel.is_set():
            raise InterruptedError('任务已停止')

    def _stable_wrist(self):
        """At rest between action chunks, reject sudden changes between distinct frames."""
        deadline = time.monotonic() + 1.6
        previous = None
        previous_stamp = None
        changes = 0
        while time.monotonic() < deadline:
            self._check()
            jpeg, stamp = self.camera('wrist')
            if previous_stamp is not None and stamp <= previous_stamp:
                self.cancel.wait(.025)
                continue
            with Image.open(io.BytesIO(jpeg)) as image:
                thumb = image.convert('RGB').resize((160, 90))
            if previous is not None:
                difference = ImageChops.difference(previous, thumb)
                if max(ImageStat.Stat(difference).mean) <= 8:
                    if changes:
                        self.event(f'检测到腕部画面变化，已重新采样 {changes} 次')
                    return jpeg, stamp
                changes += 1
            previous, previous_stamp = thumb, stamp
            self.cancel.wait(.025)
        raise RuntimeError('腕部画面未连续更新或持续大幅变化，请核对相机、线缆与现场')

    def _rounds(self, hw, session, mode, args):
        for n in range(1,args['rounds']+1):
            self._check()
            self.update(round=n, actions=[], predicted_image=None, executed_steps=0, verified_steps=0,
                        raw_actions=None, model_image=None, prediction_status='', prediction_offset_s=None,
                        mapping_error='',
                        observation=None, measured=None, displacement_mm=None, stage='采集观测')
            if isinstance(session, HistorySession):
                self.update(stage='采集历史帧和当前帧')
                obs, state, jpeg, images = session.capture(hw, self._stable_wrist, self.cancel)
                if getattr(session, 'sampling_note', ''):
                    self.event(f'第 {n} 轮 · {session.sampling_note}')
                preview = self._image('input', 'image/jpeg', jpeg)
            else:
                jpeg, stamp = self._stable_wrist()
                obs = hw.observe()
                if time.monotonic()-stamp > 1:
                    raise RuntimeError('腕部画面与机械臂状态采样间隔超过 1 秒')
                state = obs['state']
                images = observation_png(jpeg)
                preview = self._image('input','image/png',images)
            self.update(observation={'state':state, 'image':preview},
                        measured=obs, stage='等待模型返回')
            self._check()
            pred = session.infer(state, images, args['instruction'].strip())
            count = 0
            completed = False
            def dispatched(steps):
                nonlocal count
                count = steps
                self.update(executed_steps=count)

            def feedback(measured, **fields):
                delta = math.dist(obs['flange_xyz_m'], measured['flange_xyz_m']) * 1000
                if not math.isfinite(delta):
                    raise RuntimeError('法兰位移反馈无效')
                self.update(measured=measured, displacement_mm=round(delta, 3), **fields)

            def verified(steps, measured):
                feedback(measured, verified_steps=steps)

            try:
                prediction = self._preview('prediction', pred.predicted_image)
                model_image = self._preview('model', getattr(pred, 'model_image', None))
                raw = getattr(pred, 'raw_actions', None)
                mapping_error = getattr(pred, 'mapping_error', '')
                image_status = getattr(pred, 'prediction_status', '')
                if not prediction and (pred.predicted_image or image_status == 'ready'):
                    image_status = 'error'
                self.update(actions=pred.actions, raw_actions=raw, model_image=model_image,
                            predicted_image=prediction, prediction_status=image_status,
                            prediction_offset_s=getattr(pred, 'prediction_offset_s', None),
                            mapping_error=mapping_error, stage='检查动作')
                self.event(f'第 {n} 轮 · {len(raw or pred.actions)} 个目标 · {pred.request_id}')
                if getattr(pred, 'mapping_note', ''):
                    self.event(pred.mapping_note)
                self._check()
                if mapping_error:
                    if mode == 'live':
                        raise ValueError(mapping_error)
                    self.event('真机执行将被拦截 · ' + mapping_error)
                    continue
                if mode == 'live':
                    current = hw.observe()
                    if max(abs(a-b) for a,b in zip(obs['q'],current['q']))>.01 or abs(obs['state'][7]-current['state'][7])>.03:
                        raise RuntimeError('推理期间起始姿态或夹爪开度发生变化')
                    if args.get('hold_check') is True:
                        origin = obs['state']
                        for step, target in enumerate(pred.actions, 1):
                            dot = abs(sum(a*b for a,b in zip(origin[3:7],target[3:7])))
                            norms = math.hypot(*origin[3:7])*math.hypot(*target[3:7])
                            angle = 2*math.acos(min(1.,dot/norms))
                            if (math.dist(origin[:3],target[:3])>.005 or angle>math.radians(2)
                                    or abs(origin[7]-target[7])>.035):
                                raise ValueError(f'保持位姿检查：第 {step} 行偏离观测起点，'
                                                 f'{math.dist(origin[:3],target[:3])*1000:.1f} mm，'
                                                 f'{math.degrees(angle):.1f}°，开度变化 {target[7]-origin[7]:.3f}')
                    self.update(stage='真机执行中')
                    try:
                        hw.execute(pred.actions, self.cancel, dispatched, verified)
                        feedback(hw.observe())
                        if count != len(pred.actions) or self.status()['verified_steps'] != count:
                            raise RuntimeError('轨迹未完整派发或未通过反馈检查')
                    except Exception:
                        try:
                            final = hw.arm_status()
                            last = self.status()['measured']['robot_time_s']
                            if not math.isfinite(final['robot_time_s']) or not final['robot_time_s'] > last:
                                raise RuntimeError('FCI 时间戳未更新')
                            feedback(final)
                        except Exception as read_error:
                            self.update(measured=None, displacement_mm=None)
                            self.event(f'中断后无法读取新状态 · {read_error}')
                        raise
                    completed = True
                else:
                    try:
                        hw.validate(pred.actions)
                        self.event('整段目标通过工位范围检查')
                    except ValueError as exc:
                        self.event(f'真机执行将被拦截 · {exc}')
            finally:
                status = 'completed' if completed else 'interrupted'
                self._record('dispatch', status=status, targets=len(pred.actions), request=pred.request_id,
                             verified=self.info['verified_steps'], displacement_mm=self.info['displacement_mm'])
                session.report(count,status)
            self.event(f'第 {n} 轮 · 实际派发 {count}/{len(pred.actions)} 步')
            self._check()

    def _record(self, stage, **fields):
        record = dict(job=self.info['id'], mode=self.info['mode'], stage=stage,
                      turn=self.info['round'], dispatched=self.info['executed_steps'], **fields)
        logging.getLogger('fr3.workbench').info(json.dumps(record, ensure_ascii=False))

    def _run(self, mode, args):
        phase, error = 'completed',''
        try:
            with self.hardware() as hw:
                self._check()
                if mode=='home':
                    self.update(stage='回 Home 检查与复位')
                    self.event('正在核对 Desk 与七轴状态')
                    result = hw.home(self.cancel, args.get('start_q'))
                    self.update(measured=hw.arm_status(), home_result=result)
                    self._record('home', **result)
                    outcome = '已回到 Home' if result['moved'] else '已在 Home 容差内，完成静止验收'
                    self.event(f"{outcome} · 起始偏差 {result['start_error_rad']:.6f} rad，"
                               f"验收最大偏差 {result['max_joint_error_rad']:.6f} rad，"
                               f"{result['feedback_span_s']:.3f} 秒内 {result['samples']} 次反馈")
                else:
                    self.camera('wrist')
                    if args.get('include_front'):
                        self.camera('front')
                    if mode == 'live':
                        hw.check_live_start()
                    else:
                        hw.observe()
                    self._check()
                    provider=self.providers[args['provider']]
                    self.update(stage='连接模型')
                    session=provider.open(args['model'])
                    self._record('session', model=args['model'], session=str(getattr(session,'session_id','')))
                    try:
                        if args['provider'] == 'awomo':
                            note = session.configure(self.camera, rotate=args.get('rotate_wrist', True),
                                                     include_front=args.get('include_front', False),
                                                     rounds=args['rounds'])
                            self.event(note)
                            self._record('single_arm', settings=note)
                        self._rounds(hw,session,mode,args)
                    except Exception:
                        try:
                            session.close()
                        except Exception as close_error:
                            self.event(f'关闭模型会话失败 · {close_error}')
                        raise
                    else:
                        self.update(stage='关闭模型会话')
                        session.close()
        except Exception as exc:
            phase = 'stopped' if self.cancel.is_set() else 'error'
            error = str(exc) or type(exc).__name__
        finally:
            with self.lock:
                if self.cancel.is_set() and phase=='completed': phase='stopped'
                self.info.update(phase=phase,error=error,heartbeat_required=False)
                self._record('finish', phase=phase, error=error)
                self.owner.release()

    def close(self):
        self.stop('服务关闭')
        self.closed.set()
        if self.thread: self.thread.join()
