"""Protocol checks using SDK decoding and the documented PokeBot v2 wire format."""
import io
import json
import os
import unittest
from unittest.mock import patch

import httpx
from PIL import Image

from Poke.provider import PokeBotHTTPError, PokeBotProvider, PokeBotSession, incompatibility


class PokeBotRouteTest(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {'PLATFORM_API_KEY': 'test-only'}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        resolver = patch('Poke.provider.socket.gethostbyname', return_value='124.223.51.93')
        self.lookup = resolver.start()
        self.addCleanup(resolver.stop)
        self.dns = dict(Status=0, Question=dict(name='api.pokebot.com.', type=1),
                        Answer=[dict(type=5, data='edge.example.', TTL=600),
                                dict(type=1, data='1.2.3.4', TTL=30)])
        self.requests = []
        self.reply = httpx.Response(200, json={'ok': True})

        def handle(request):
            self.requests.append(request)
            if request.url.host == 'dns.alidns.com':
                return httpx.Response(200, json=self.dns)
            return self.reply

        http = patch.object(httpx.HTTPTransport, 'handle_request', side_effect=handle)
        http.start()
        self.addCleanup(http.stop)
        self.provider = PokeBotProvider()

    def test_repair_preserves_tls_host_and_refreshes_dns_without_leaking_key(self):
        self.provider._request('models')
        self.provider._request('sessions', {'model': 'poke-aurora-mono'})
        dns, get, post = self.requests
        self.assertNotIn('authorization', dns.headers)
        self.assertEqual(dns.content, b'')
        self.assertEqual(get.url.path, '/v1/models')
        self.assertEqual(post.method, 'POST')
        self.assertEqual(json.loads(post.content), {'model': 'poke-aurora-mono'})
        for req in (get, post):
            self.assertEqual(req.url.host, '1.2.3.4')
            self.assertEqual(req.url.scheme, 'https')
            self.assertEqual(req.headers['host'], 'api.pokebot.com')
            self.assertEqual(req.extensions['sni_hostname'], 'api.pokebot.com')
            self.assertEqual(req.headers['authorization'], 'Bearer test-only')
        self.dns['Question'] = [self.dns['Question']]
        self.dns['Answer'][1]['data'] = '1.2.3.5'
        self.provider._dns_expires = 0
        self.provider._request('models')
        self.assertEqual(self.requests[-1].url.host, '1.2.3.5')

    def test_system_and_custom_routes_remain_unchanged(self):
        self.lookup.return_value = '1.2.3.4'
        self.provider.schema('mono')
        self.lookup.return_value = '124.223.51.93'
        self.provider.base = 'https://test.example/v1'
        self.provider._request('models')
        self.assertEqual([req.url.host for req in self.requests], ['api.pokebot.com', 'test.example'])

    def test_no_model_request_on_unusable_dns(self):
        for ip in ('127.0.0.1', '10.0.0.1', '124.223.51.93', 'bad-ip'):
            self.dns['Answer'][1]['data'] = ip
            with self.assertRaisesRegex(RuntimeError, 'DNS'):
                self.provider._request('sessions', {'model': 'mono'})
        self.assertTrue(all(req.url.host == 'dns.alidns.com' for req in self.requests))

    def test_html_error_is_not_a_missing_turn_and_posts_are_not_replayed(self):
        self.reply = httpx.Response(404, html='documentation page')
        with self.assertRaisesRegex(RuntimeError, '网页 HTTP 404') as error:
            self.provider._request('chat/completions', {'messages': []})
        self.assertNotIsInstance(error.exception, PokeBotHTTPError)
        self.assertEqual(sum(req.method == 'POST' for req in self.requests), 1)
        self.reply = httpx.Response(404, json={'error': 'missing'})
        with self.assertRaises(PokeBotHTTPError) as error:
            self.provider._request('sessions/sess_test/turns/1')
        self.assertEqual(error.exception.status, 404)


class Wire:
    def __init__(self):
        self.calls = []
        self.action_shape = '[1,8]'
        self.break_response = False

    def _request(self, endpoint, body=None):
        self.calls.append((endpoint, body))
        session_id = 'sess_test'
        request_id = '0' * 32
        message = {'role':'assistant','content':None,'tool_calls':[{
            'type':'function','id':'call_'+request_id,
            'function':{'name':'execute_actions',
                        'arguments':json.dumps({'output':[[.1,0.,0.,.5,.5,.5,.5,.7]]})}}]}
        if endpoint.endswith('/close'):
            return {'id':session_id, 'status':'closed'}, None
        if '/turns/' in endpoint:
            return {'status':'succeeded', 'response':self.response}, None
        turn = int(body['metadata']['turn'])
        self.response = {'metadata':{'session_id':session_id,'turn':str(turn),
                                     'next_turn':str(turn+1),'action_shape':self.action_shape},
                         'choices':[{'message':message,'finish_reason':'tool_calls'}]}
        if self.break_response:
            raise RuntimeError('network timed out')
        return self.response, request_id


class ModelProtocolTest(unittest.TestCase):
    def setUp(self):
        self.wire = Wire()
        schema = {'text':{'max_chars':4096}, 'image':{'formats':['PNG'],'max_pixels':100,'max_aspect_ratio':20}}
        self.session = PokeBotSession(self.wire, 'mono', schema, 'sess_test', 1)
        stream = io.BytesIO()
        Image.new('RGB',(2,2)).save(stream,format='PNG')
        self.obs = ([0.,0.,0.,0.,0.,0.,1.,.6], stream.getvalue(), '保持姿态')

    def test_turns_report_actual_steps(self):
        result = self.session.infer(*self.obs)
        self.assertEqual(result.actions[0],[.1,0.,0.,.5,.5,.5,.5,.7])
        self.assertIsNone(result.predicted_image)
        with self.assertRaises(RuntimeError):
            self.session.infer(*self.obs)
        self.session.report(1, 'completed')
        self.session.infer(*self.obs)
        msgs = self.wire.calls[-1][1]['messages']
        self.assertEqual([m['role'] for m in msgs],['assistant','tool','user'])
        self.assertEqual(json.loads(msgs[1]['content']),{'executed_steps':1,'status':'completed'})
        self.session.report(0, 'interrupted')
        self.session.close()
        self.assertEqual(json.loads(self.wire.calls[-1][1]['messages'][1]['content'])['executed_steps'],0)

    def test_malformed_shape_acknowledges_zero(self):
        self.wire.action_shape = '[2,8]'
        with self.assertRaises(RuntimeError):
            self.session.infer(*self.obs)
        self.session.close()
        self.assertEqual(json.loads(self.wire.calls[-1][1]['messages'][1]['content'])['executed_steps'],0)

    def test_uncertain_turn_is_inspected_without_replay(self):
        self.wire.break_response = True
        with self.assertRaises(RuntimeError):
            self.session.infer(*self.obs)
        self.session.close()
        self.assertEqual([p for p,_ in self.wire.calls],
                         ['chat/completions','sessions/sess_test/turns/1','sessions/sess_test/close'])

    def test_dual_schema_rejected(self):
        self.assertIn('双臂',incompatibility({'session':{'robot_required':True}}))


if __name__ == '__main__':
    unittest.main()
