import io
import json
import re
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from evolution_lab import inference_probe as p


def profile_metadata(**changes):
    return {
        'schema_version': 1,
        'model_sha256': 'a' * 64,
        'template_sha256': 'b' * 64,
        'engine': 'llama.cpp',
        'engine_build': 'b1234',
        'quantization': 'UD-Q4_K_XL',
        'kv_cache': 'f16',
        'mtp_depth': 0,
    } | changes


class MockHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.0'
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.server.mode == 'redirect':
            self.send_response(302)
            self.send_header('Location', 'http://example.invalid/')
            self.end_headers()
            return
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps({'data': [{'id': p.DEFAULT_MODEL}]}).encode())

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
        self.end_headers()
        ticket = re.search(r'T-\d{6}', request['messages'][0]['content']).group()
        def emit(delta=None, finish=None, usage=None):
            obj = {'model': p.DEFAULT_MODEL if self.server.mode != 'wrong_model' else 'different',
                   'choices': [] if usage else [{'index': 0, 'delta': delta or {}, 'finish_reason': finish}]}
            if usage:
                obj['usage'] = usage
            self.wfile.write(('data: '+json.dumps(obj, ensure_ascii=False)+'\n\n').encode())
            self.wfile.flush()
        with self.server.lock:
            self.server.active += 1
            self.server.peak = max(self.server.peak, self.server.active)
        try:
            time.sleep(.025)
            emit({'reasoning_content': 'Prüfung ✓'})
            if self.server.mode == 'malformed':
                self.wfile.write(b'data: {invalid\n\n')
                return
            if request.get('tools'):
                emit({'tool_calls': [{'index': 0, 'id': 'call-'+ticket, 'function': {'name':'record_', 'arguments':'{"ticket":"'}}]})
                tool_suffix = 'other' if self.server.mode == 'wrong_tool' else 'ticket'
                arguments = 'WRONG' if self.server.mode == 'wrong_args' else ticket
                if self.server.mode != 'malformed_tool_args':
                    arguments += '"}'
                emit({'tool_calls': [{'index': 0, 'function': {'name': tool_suffix, 'arguments': arguments}}]})
                emit(finish='tool_calls')
            else:
                answer = ':30' if 'sum(x*x' in request['messages'][0]['content'] else ':C'
                emit({'content': ticket})
                emit({'content': answer}, finish='length' if self.server.mode == 'length' else 'stop')
            if self.server.mode == 'partial_usage':
                emit(usage={'completion_tokens': 0, 'prompt_tokens_details': {'cached_tokens': 0}})
            elif self.server.mode != 'missing_usage':
                emit(usage={'prompt_tokens': 100, 'completion_tokens': 20})
            if self.server.mode != 'truncated':
                self.wfile.write(b'data: [DONE]\n\n')
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            with self.server.lock:
                self.server.active -= 1


class ProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), MockHandler)
        cls.server.lock = threading.Lock()
        cls.server.active = cls.server.peak = 0
        cls.server.mode = 'ok'
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f'http://127.0.0.1:{cls.server.server_port}/v1'
        cls.client = p.Client(cls.url, 3)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        self.server.mode = 'ok'
        self.server.peak = 0

    def test_endpoint_validation(self):
        self.assertEqual(p.local_url(self.url+'/'), self.url)
        for url in ('https://127.0.0.1:8888/v1','http://192.168.1.1:8888/v1',
                    'http://127.0.0.1:8888/v1?x=y','http://evil@127.0.0.1:8888/v1',
                    'http://127.0.0.1/v1','http://127.0.0.1:8888/v2'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                p.local_url(url)

    def test_redirect_rejected(self):
        self.server.mode = 'redirect'
        with self.assertRaises(p.ProtocolError):
            self.client.models()

    def test_models(self):
        self.assertEqual(self.client.models(), [p.DEFAULT_MODEL])

    def test_coding(self):
        result = p.run_one(self.client, p.DEFAULT_MODEL, p.fixture(0), 512)
        self.assertTrue(result['correct'])
        self.assertEqual(result['completion_tokens'], 20)
        self.assertIsNotNone(result['first_output_event_s'])
        self.assertNotIn('content', result)

    def test_browser(self):
        self.assertTrue(p.run_one(self.client, p.DEFAULT_MODEL, p.fixture(1),512)['correct'])

    def test_fragmented_tool_call(self):
        self.assertTrue(p.run_one(self.client,p.DEFAULT_MODEL,p.fixture(2),512)['correct'])

    def test_wrong_arguments(self):
        self.server.mode='wrong_args'
        result = p.run_one(self.client, p.DEFAULT_MODEL, p.fixture(2), 512)
        self.assertEqual(result['status'], 'ok')
        self.assertFalse(result['correct'])

    def test_wrong_tool(self):
        self.server.mode = 'wrong_tool'
        result = p.run_one(self.client, p.DEFAULT_MODEL, p.fixture(2), 512)
        self.assertEqual(result['status'], 'ok')
        self.assertFalse(result['correct'])

    def test_malformed_tool_arguments_are_a_protocol_error(self):
        self.server.mode = 'malformed_tool_args'
        result = p.run_one(self.client, p.DEFAULT_MODEL, p.fixture(2), 512)
        self.assertEqual(result['status'], 'error')
        self.assertEqual(result['error_type'], 'ProtocolError')

    def test_tool_fixture_uses_its_declared_function(self):
        case = p.fixture(2)
        case['tools'][0]['function']['name'] = 'synthetic_ticket'
        call = {'id': 'fixture', 'name': 'record_ticket', 'arguments': json.dumps({'ticket': case['tag']})}
        result = {'finish_reason': 'tool_calls', 'tool_calls': [call], 'content': ''}
        self.assertFalse(p.check_result(result, case))
        call['name'] = 'synthetic_ticket'
        self.assertTrue(p.check_result(result, case))
        result['content'] = 'Ticket recorded.'
        self.assertFalse(p.check_result(result, case))

    def test_wrong_model(self):
        self.server.mode='wrong_model'
        result = p.run_one(self.client, p.DEFAULT_MODEL, p.fixture(0), 512)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['reported_model'], 'different')
        self.assertFalse(result['correct'])

    def test_length_not_success(self):
        self.server.mode='length'
        result = p.run_one(self.client,p.DEFAULT_MODEL,p.fixture(0),512)
        self.assertFalse(result['correct'])
        self.assertEqual(result['finish_reason'],'length')

    def test_truncated_stream(self):
        self.server.mode='truncated'
        result=p.run_one(self.client,p.DEFAULT_MODEL,p.fixture(0),512)
        self.assertEqual(result['status'],'error')
        self.assertEqual(result['error_type'], 'ProtocolError')
        self.assertIsNone(result['completion_tokens'])

    def test_malformed_stream(self):
        self.server.mode='malformed'
        result = p.run_one(self.client, p.DEFAULT_MODEL, p.fixture(0), 512)
        self.assertEqual(result['status'], 'error')
        self.assertEqual(result['error_type'], 'ProtocolError')

    def test_missing_usage(self):
        self.server.mode='missing_usage'
        result=p.run_one(self.client,p.DEFAULT_MODEL,p.fixture(0),512)
        self.assertTrue(result['correct'])
        self.assertIsNone(result['completion_tokens'])
        self.assertIsNone(result['e2e_completion_tps'])

    def test_partial_usage_preserves_reported_zero_and_missing_fields(self):
        self.server.mode = 'partial_usage'
        case = p.fixture(0)
        complete = self.client.complete({'messages': [{'content': case['prompt']}]})
        self.assertEqual(complete['usage'], {'completion_tokens': 0,
                                             'prompt_tokens_details': {'cached_tokens': 0}})
        self.assertEqual(complete['reasoning'], 'Prüfung ✓')
        result = p.run_one(self.client, p.DEFAULT_MODEL, case, 512)
        self.assertTrue(result['correct'])
        self.assertIsNone(result['prompt_tokens'])
        self.assertEqual(result['completion_tokens'], 0)
        self.assertNotIn('reasoning', result)

    def test_stream_keeps_transport_line_and_byte_limits(self):
        for bound, limit in (('MAX_LINE', 32), ('MAX_BYTES', 300)):
            with self.subTest(bound=bound), patch.object(p, bound, limit):
                result = p.run_one(self.client, p.DEFAULT_MODEL, p.fixture(0), 512)
                self.assertEqual(result['status'], 'error')
                self.assertEqual(result['error_type'], 'ProtocolError')

    def test_parallel_isolation_and_aggregate(self):
        result=p.trial(self.client,p.DEFAULT_MODEL,4,0,512,0)
        self.assertEqual(result['valid'],24)
        self.assertEqual(self.server.peak,4)
        self.assertEqual(result['peak_client_inflight'],4)
        self.assertEqual(len({r['ticket'] for r in result['results']}),24)
        self.assertAlmostEqual(result['aggregate_reported_completion_tps'],480/result['wall_s'])

    def test_aggregate_unknown_if_usage_missing(self):
        self.server.mode='missing_usage'
        result=p.trial(self.client,p.DEFAULT_MODEL,4,0,512,0)
        self.assertIsNone(result['aggregate_reported_completion_tps'])
        self.assertEqual(result['missing_usage'],24)

    def test_peak_overlap(self):
        self.assertEqual(p.peak_overlap([(0,2),(1,3),(2,4)]),2)
        self.assertEqual(p.peak_overlap([]),0)

    def test_fixture_sustained(self):
        c=p.fixture(0,0,3)
        self.assertEqual(c['expected'],'T-000000,0001,1\nT-000000,0002,4\nT-000000,0003,9')
        self.assertTrue(p.check_result({'finish_reason':'stop','tool_calls':[],'content':c['expected']},c))

    def test_exclusive_report(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'report.json'
            p.write_report(f,{'value':None})
            with self.assertRaises(FileExistsError):
                p.write_report(f,{'value':0})
            self.assertEqual(json.loads(f.read_text()),{'value':None})

    def test_preflight_cli(self):
        with tempfile.TemporaryDirectory() as d, patch.object(p,'hardware',return_value={}):
            f=Path(d)/'report.json'
            self.assertEqual(p.main(['preflight','--url',self.url,'--output',str(f)]),0)
            report = json.loads(f.read_text())
            self.assertTrue(report['model_present'])
            self.assertNotIn('profile_metadata', report)

    def test_preflight_declared_profile(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(p, 'hardware', return_value={}):
            report_path = Path(directory) / 'report.json'
            profile_path = Path(directory) / 'profile.json'
            metadata = profile_metadata()
            profile_path.write_text(json.dumps(metadata), encoding='utf-8')
            code = p.main(['preflight', '--url', self.url, '--output', str(report_path),
                           '--profile-metadata', str(profile_path)])
            self.assertEqual(code, 0)
            report = json.loads(report_path.read_text(encoding='utf-8'))
            self.assertEqual(report['profile_metadata'], dict(metadata, provenance='operator_declared'))
            self.assertNotIn(str(profile_path), json.dumps(report))

    def test_profile_metadata_accepts_the_selected_strata_engine(self):
        metadata = profile_metadata(engine='strata', engine_build='0.1.74')
        with tempfile.TemporaryDirectory() as directory:
            profile_path = Path(directory) / 'profile.json'
            profile_path.write_text(json.dumps(metadata), encoding='utf-8')
            loaded = p.load_profile_metadata(profile_path, mode='preflight')
        self.assertEqual(loaded['engine'], 'strata')

    def test_profile_metadata_rejects_invalid_values(self):
        invalid = [
            profile_metadata(schema_version=True), profile_metadata(schema_version=2),
            profile_metadata(model_sha256='a' * 63), profile_metadata(template_sha256='g' * 64),
            profile_metadata(engine='unknown'), profile_metadata(engine_build='engine path /tmp/build'),
            profile_metadata(quantization='untrusted\nmultiline'), profile_metadata(kv_cache=[]),
            profile_metadata(mtp_depth=True), profile_metadata(mtp_depth=4),
            profile_metadata(initial_cache_state='unknown'),
            {key: value for key, value in profile_metadata().items() if key != 'mtp_depth'},
        ]
        with tempfile.TemporaryDirectory() as directory:
            profile_path = Path(directory) / 'profile.json'
            for entry in invalid:
                with self.subTest(entry=entry):
                    profile_path.write_text(json.dumps(entry), encoding='utf-8')
                    with self.assertRaises(ValueError):
                        p.load_profile_metadata(profile_path, mode='preflight')

    def test_profile_metadata_rejects_invalid_json_and_duplicates(self):
        raw_inputs = [b'{invalid', b'\xff', b' ' * (16 * 1024),
                      b'{"schema_version": 1, "schema_version": 1}']
        with tempfile.TemporaryDirectory() as directory:
            profile_path = Path(directory) / 'profile.json'
            for raw in raw_inputs:
                with self.subTest(size=len(raw)):
                    profile_path.write_bytes(raw)
                    with self.assertRaises(ValueError):
                        p.load_profile_metadata(profile_path, mode='preflight')

    def test_invalid_profile_aborts_before_io_and_redacts_values(self):
        with (tempfile.TemporaryDirectory() as directory, patch.object(p, 'Client') as client,
              patch.object(p, 'hardware') as hardware, redirect_stderr(io.StringIO()) as stderr):
            report_path = Path(directory) / 'report.json'
            profile_path = Path(directory) / 'profile.json'
            profile_path.write_text(json.dumps(profile_metadata(secret_input='secret-value')), encoding='utf-8')
            with self.assertRaises(SystemExit) as exc:
                p.main(['preflight', '--url', self.url, '--output', str(report_path),
                        '--profile-metadata', str(profile_path)])
            self.assertEqual(exc.exception.code, 2)
            client.assert_not_called()
            hardware.assert_not_called()
            self.assertFalse(report_path.exists())
            self.assertIn('profile metadata has missing or unknown fields', stderr.getvalue())
            self.assertNotIn('secret_input', stderr.getvalue())
            self.assertNotIn('secret-value', stderr.getvalue())
            self.assertNotIn(str(profile_path), stderr.getvalue())

    def test_bakeoff_profile_requires_initial_cache_state(self):
        with tempfile.TemporaryDirectory() as directory:
            profile_path = Path(directory) / 'profile.json'
            profile_path.write_text(json.dumps(profile_metadata()), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'initial_cache_state'):
                p.load_profile_metadata(profile_path, mode='bakeoff')
            for state in ('cold', 'warm'):
                with self.subTest(state=state):
                    profile_path.write_text(json.dumps(profile_metadata(initial_cache_state=state)), encoding='utf-8')
                    self.assertEqual(p.load_profile_metadata(profile_path, mode='bakeoff')['initial_cache_state'], state)

    def test_bakeoff_explicit_confirmation(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(SystemExit) as ex:
            p.main(['bakeoff','--url',self.url,'--output',str(Path(d)/'report.json')])
        self.assertEqual(ex.exception.code,2)

    def test_bakeoff_cli(self):
        with tempfile.TemporaryDirectory() as d, patch.object(p,'hardware',return_value={}):
            f=Path(d)/'report.json'
            code=p.main(['bakeoff','--url',self.url,'--output',str(f),'--confirm-bakeoff','--concurrency','1','2','--repeats','1'])
            report=json.loads(f.read_text())
            self.assertEqual(code,0)
            self.assertNotIn('profile_metadata', report)
            self.assertEqual(len(report['trials']),2)
            self.assertEqual(sum(t['valid'] for t in report['trials']),48)

    def test_bakeoff_declared_profile(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(p, 'hardware', return_value={}):
            report_path = Path(directory) / 'report.json'
            profile_path = Path(directory) / 'profile.json'
            metadata = profile_metadata(initial_cache_state='cold')
            profile_path.write_text(json.dumps(metadata), encoding='utf-8')
            code = p.main(['bakeoff', '--url', self.url, '--output', str(report_path), '--confirm-bakeoff',
                           '--concurrency', '1', '--repeats', '1', '--profile-metadata', str(profile_path)])
            self.assertEqual(code, 0)
            report = json.loads(report_path.read_text(encoding='utf-8'))
            self.assertEqual(report['profile_metadata'], dict(metadata, provenance='operator_declared'))
            self.assertEqual(len(report['warmup']), 3)
            self.assertEqual(len(report['trials']), 1)
            self.assertEqual(report['trials'][0]['valid'], 24)


if __name__ == '__main__':
    unittest.main()
