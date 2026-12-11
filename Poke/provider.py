"""PokeBot v2 protocol and single-arm sessions."""

from __future__ import annotations

import base64
import io
import ipaddress
import json
import math
import os
import re
import socket
import threading
import time
from urllib.parse import quote

import httpx
from PIL import Image
from roboapi.policy.protocol import decode_completion, decode_session

from model_provider import Prediction

from .config import API_HOST, DNS_URL, OFFICIAL_BASE, RETIRED_ADDRESS, api_key


def incompatibility(schema):
    obs = schema.get('inputs', {}).get('properties', {}).get('state', {})
    action = schema.get('output', {}).get('properties', {}).get('output', {}).get('items', {})
    image = schema.get('image', {})
    session = schema.get('session', {})
    if session.get('robot_required') or obs.get('minItems') == 20:
        return '需要双臂、本体绑定及头部和双腕图像；本站为单臂 FR3。'
    if any(s.get('minItems') != 8 or s.get('maxItems') != 8 for s in (obs, action)):
        return '状态或动作格式与单臂 8 维接口不兼容。'
    if schema.get('id') != 'vision-input-v1':
        return '该 schema 的坐标及动作语义尚未适配。'
    if image.get('count', 1) != 1 or image.get('mode') != 'RGB' or 'PNG' not in image.get('formats', []):
        return '模型图像接口与单腕 RGB 输入不兼容。'
    if not session.get('supported') or session.get('protocol') != 'openai-chat-policy-v2':
        return '模型的会话协议尚未适配。'
    return ''


class PokeBotHTTPError(RuntimeError):
    def __init__(self, endpoint, response):
        self.status = response.status_code
        super().__init__(f'PokeBot {endpoint} HTTP {self.status} '
                         f'(request {response.headers.get("X-Request-ID", "unknown")})')


class PokeBotProvider:
    name = 'pokebot'
    official_base = OFFICIAL_BASE

    def __init__(self):
        self.base = os.getenv('PLATFORM_BASE_URL', self.official_base).rstrip('/')
        self._dns_lock = threading.Lock()
        self._dns_address = None
        self._dns_expires = 0

    def _api_address(self):
        """Only repair this workstation's obsolete November 2026 hosts entry."""
        if self.base != self.official_base:
            return None
        with self._dns_lock:
            if time.monotonic() < self._dns_expires:
                return self._dns_address
            host = API_HOST
            retired = RETIRED_ADDRESS
            try:
                if socket.gethostbyname(host) != retired:
                    return None
                # A separate, unauthenticated DNS query. Never send model data or
                # API credentials to the resolver, or use an unverified TLS host.
                reply = httpx.get(DNS_URL, params={'name': host, 'type': 'A'},
                                  timeout=5, trust_env=False)
                reply.raise_for_status()
                dns = reply.json()
                question = dns['Question']
                if isinstance(question, list):
                    question = question[0]
                if (dns['Status'] != 0 or question['name'].rstrip('.').lower() != host
                        or question['type'] != 1):
                    raise ValueError('unexpected DNS response')
                for answer in dns['Answer']:
                    if answer['type'] != 1:
                        continue
                    ip = ipaddress.IPv4Address(answer['data'])
                    if ip.is_global and not ip.is_multicast and str(ip) != retired:
                        ttl = max(0, min(int(answer['TTL']), 600))
                        self._dns_address = str(ip)
                        self._dns_expires = time.monotonic() + ttl
                        return self._dns_address
            except (httpx.HTTPError, OSError, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
                raise RuntimeError(f'PokeBot 域名解析失败 · {type(exc).__name__}，请核对 DNS 和 /etc/hosts') from None
            raise RuntimeError('PokeBot 未解析到可用的 API 地址，请核对 DNS 和 /etc/hosts')

    def _request(self, endpoint, body=None):
        token = api_key()
        address = self._api_address()
        base = self.base
        headers = {'Authorization': f'Bearer {token}'}
        extensions = {}
        if address:
            # Change only the destination of the TCP connection. Keep the HTTPS
            # virtual host and certificate hostname bound to the official API.
            base = f'https://{address}/v1'
            headers['Host'] = API_HOST
            extensions['sni_hostname'] = API_HOST
        try:
            with httpx.Client(base_url=base+'/', timeout=60, headers=headers) as http:
                response = http.request('GET' if body is None else 'POST', endpoint,
                                        json=body, extensions=extensions)
                if 'text/html' in response.headers.get('content-type', '').lower():
                    raise RuntimeError(f'PokeBot {endpoint} 收到网页 HTTP {response.status_code}，'
                                       '请核对 API 域名解析、代理及 /etc/hosts')
                if not response.is_success:
                    raise PokeBotHTTPError(endpoint, response)
                return response.json(), response.headers.get('X-Request-ID')
        except httpx.TransportError as exc:
            raise RuntimeError(f'PokeBot {endpoint} {type(exc).__name__}') from None

    def schema(self, model_id):
        return self._request('models/'+quote(model_id, safe='')+'/schema')[0]

    def models(self):
        result = []
        models, _ = self._request('models')
        for model in models['data']:
            model_id = model['id']
            try:
                reason = incompatibility(self.schema(model_id))
            except (ValueError, RuntimeError, KeyError, TypeError, AttributeError) as exc:
                reason = f'无法核对模型 schema：{exc}'
            result.append(dict(id=model_id, provider=self.name, compatible=not reason, reason=reason))
        return result

    def open(self, model_id):
        schema = self.schema(model_id)
        reason = incompatibility(schema)
        if reason:
            raise ValueError(reason)
        data, _ = self._request('sessions', {'model': model_id})
        session_id, turn = decode_session(data)
        return PokeBotSession(self, model_id, schema, session_id, turn)


def observation(state, image_bytes, instruction, schema):
    if (len(state) != 8 or not all(type(x) in (float, int) and math.isfinite(x) for x in state)
            or not math.isclose(math.hypot(*state[3:7]), 1, abs_tol=0.001) or not 0 <= state[7] <= 1):
        raise ValueError('需要实测的任务坐标 xyz + 单位四元数 xyzw + 归一化夹爪开度。')
    if not instruction.strip() or len(instruction) > schema['text']['max_chars']:
        raise ValueError('指令为空或超出模型支持的长度。')
    with Image.open(io.BytesIO(image_bytes)) as im:
        limits = schema['image']
        if (im.format not in limits['formats'] or im.mode != 'RGB'
                or im.width*im.height > limits['max_pixels']
                or max(im.size)/min(im.size) > limits['max_aspect_ratio']):
            raise ValueError('腕部图像与模型的 RGB 尺寸或格式要求不符。')
        mime = Image.MIME[im.format]
        im.verify()
    uri = f'data:{mime};base64,' + base64.b64encode(image_bytes).decode('ascii')
    content = [{'type': 'text', 'text': json.dumps({'instruction': instruction, 'state': state},
                                                   ensure_ascii=False, allow_nan=False)},
               {'type': 'image_url', 'image_url': {'url': uri}}]
    return {'role': 'user', 'content': content}


def _predicted_image(payload, arguments):
    # Optional provider extension. The standard PokeBot response contains actions only.
    for source in (arguments, payload):
        uri = source.get('predicted_image')
        if isinstance(uri, str) and uri.startswith(('data:image/png;base64,', 'data:image/jpeg;base64,')):
            return uri
    return None


class PokeBotSession:
    def __init__(self, provider, model, schema, session_id, turn):
        self.provider, self.model, self.schema = provider, model, schema
        self.session_id, self.turn = session_id, turn
        self.pending = []
        self.awaiting = None
        self.failed = self.closed = False
        self.reconcile = False

    def infer(self, state, wrist_png, instruction):
        if self.closed or self.failed or self.awaiting is not None:
            raise RuntimeError('会话状态不允许继续推理。')
        msg = observation(state, wrist_png, instruction, self.schema)
        body = dict(model=self.model, metadata={'session_id': self.session_id, 'turn': str(self.turn)},
                    messages=[*self.pending, msg])
        try:
            payload, header_id = self.provider._request('chat/completions', body)
            request_id = payload.get('request_id') or header_id
            if not isinstance(request_id, str) or not re.fullmatch(r'[a-f0-9]{32}', request_id):
                raise ValueError('无效的推理请求 ID。')
            assistant, chunk = decode_completion(payload, request_id, session_id=self.session_id,
                                                  turn=self.turn, instruction=instruction)
            # A valid turn was consumed, even if the following shape check fails.
            self.pending.clear()
            self.awaiting = (assistant, len(chunk))
            args = json.loads(assistant['tool_calls'][0]['function']['arguments'])
            if (json.loads(payload['metadata']['action_shape']) != [len(chunk), 8]
                    or any(type(v) not in (int, float) for row in args['output'] for v in row)):
                raise ValueError('动作维度或数值类型与交付协议不符。')
            actions = [row[:3]+row[4:7]+[row[3], float(g)] for row,g in
                       zip(chunk.arm.tolist(),chunk.gripper)]
            self.turn = int(payload['metadata']['next_turn'])
            return Prediction(actions, _predicted_image(payload,args), request_id)
        except Exception as exc:
            self.failed = True
            if self.awaiting is not None:
                self.report(0, 'interrupted')
            else:
                self.reconcile = True
            raise RuntimeError(f'推理失败：会话 {self.session_id} 第 {self.turn} 轮：{exc}') from exc

    def report(self, executed_steps, status):
        if self.awaiting is None or self.closed:
            raise RuntimeError('当前没有等待执行回执的动作块。')
        message, count = self.awaiting
        if (type(executed_steps) != int or not 0 <= executed_steps <= count
                or status not in ('completed','interrupted') or (status == 'completed' and executed_steps != count)):
            raise ValueError('执行回执与实际动作块不匹配。')
        self.pending = [message, {'role':'tool', 'tool_call_id':message['tool_calls'][0]['id'],
                                  'content':json.dumps({'executed_steps':executed_steps, 'status':status})}]
        self.awaiting = None

    def close(self, reason='stopped'):
        if self.closed:
            return
        if self.awaiting is not None:
            raise RuntimeError('关闭会话前须记录实际派发步数。')
        self.closed = True
        path = f'sessions/{self.session_id}/close'
        messages = self.pending
        if self.reconcile:
            # Check uncertain turns without replaying actions. Only acknowledge a matched tool call.
            try:
                turn_data, _ = self.provider._request(f'sessions/{self.session_id}/turns/{self.turn}')
            except PokeBotHTTPError as exc:
                if exc.status != 404:
                    raise
                turn_data = {}
            if turn_data.get('status') == 'succeeded':
                response = turn_data['response']
                meta = response['metadata']
                message = response['choices'][0]['message']
                calls = message.get('tool_calls') or []
                if (meta.get('session_id') != self.session_id or meta.get('turn') != str(self.turn)
                        or len(calls) != 1 or not calls[0].get('id')):
                    raise RuntimeError(f'会话 {self.session_id} 第 {self.turn} 轮无法匹配回执。')
                messages = [message, {'role':'tool', 'tool_call_id':calls[0]['id'],
                                      'content':json.dumps({'executed_steps':0,'status':'interrupted'})}]
        result, _ = self.provider._request(path, {'reason':reason,'messages':messages})
        if result.get('status') != 'closed' or result.get('id') != self.session_id:
            raise RuntimeError(f'关闭会话 {self.session_id} 未获确认。')
