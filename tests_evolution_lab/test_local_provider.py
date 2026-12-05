import json
import socket
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from evolution_lab.__main__ import main
from evolution_lab.agent_fixture_job import AgentFixtureJob, execute_agent_fixture_job
from evolution_lab.benchmarks import CaseRequest, Difficulty, Family, generate_case
from evolution_lab.coding_proposal import ProposalPlan
from evolution_lab.control import ControlLedger
from evolution_lab.evaluation import Split, Verdict
from evolution_lab.fixture_agent import AgentBudget, AgentOutcome, evaluate_fixture
from evolution_lab.local_provider import (
    ChatMessage,
    ChatRequest,
    FunctionTool,
    LocalProvider,
    MessageRole,
    ProviderStatus,
    ReasoningField,
)
from evolution_lab.provider_protocol import FinishReason, ToolCall
from evolution_lab.run_manifest import AdmissionBudget, RunManifest


MODEL = 'synthetic-model'
REQUEST = ChatRequest(MODEL, (ChatMessage(MessageRole.USER, 'synthetic prompt'),), 32)


def sse(message):
    return b'data: ' + json.dumps(message).encode('utf-8') + b'\n\n'


def answer(content=None, *, finish=None, model=MODEL):
    delta = {} if content is None else {'content': content}
    return sse({'id': 'synthetic-completion', 'model': model, 'choices': [
        {'index': 0, 'delta': delta, 'finish_reason': finish}
    ]})


class MockHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *_):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers['Content-Length']))
        self.close_connection = True
        mode = self.server.mode
        with self.server.lock:
            self.server.requests.append((self.path, json.loads(body), self.headers.get('Host')))
            count = len(self.server.requests)
        self.server.request_received.set()
        try:
            if mode == 'drop_before_headers':
                return
            if mode == 'stall_headers':
                self.server.release.wait(2)
                return
            if mode == 'drip_headers':
                self.wfile.write(b'HTTP/1.1 200 OK\r\nX-Drip: ')
                self._drip(b'a')
                return
            if mode in {'rate_limited', 'redirect', 'service_unavailable'} or (mode == 'retry' and count == 1):
                status = {'redirect': 307, 'service_unavailable': 503}.get(mode, 429)
                self.send_response(status)
                if mode == 'redirect':
                    self.send_header('Location', f'http://127.0.0.1:{self.server.server_port}/unexpected')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
            self.send_header('Connection', 'close')
            if mode == 'chunked':
                self.send_header('Transfer-Encoding', 'chunked')
            self.end_headers()
            if mode == 'chunked':
                body = answer('fixture answer', finish='stop') + b'data: [DONE]\n\n'
                for start in range(0, len(body), 13):
                    chunk = body[start:start + 13]
                    self.wfile.write(f'{len(chunk):x}\r\n'.encode() + chunk + b'\r\n')
                self.wfile.write(b'0\r\n\r\n')
                return
            if mode == 'tool_response':
                self.wfile.write(sse({'model': MODEL, 'choices': [{'index': 0, 'delta': {'tool_calls': [
                    {'index': 0, 'id': 'fixture-call', 'type': 'function',
                     'function': {'name': 'record_test', 'arguments': '{"ticket":"fixture"}'}}
                ]}, 'finish_reason': 'tool_calls'}]}))
                self.wfile.write(b'data: [DONE]\n\n')
                return
            if mode == 'coding_proposal':
                arguments = json.dumps({'source': 'def invoice(example):\n    return 0\n'})
                self.wfile.write(sse({'model': MODEL, 'choices': [{'index': 0, 'delta': {'tool_calls': [
                    {'index': 0, 'id': 'proposal', 'type': 'function',
                     'function': {'name': 'submit_source', 'arguments': arguments}}
                ]}, 'finish_reason': 'tool_calls'}]}))
                self.wfile.write(sse({'choices': [], 'usage': {'prompt_tokens': 8, 'completion_tokens': 12}}))
                self.wfile.write(b'data: [DONE]\n\n')
                return
            if mode == 'fixture_agent':
                if count == 1:
                    task = json.loads(json.loads(body)['messages'][1]['content'])
                    value = dict(task['inputs'])['assignee']
                    self.wfile.write(sse({'model': MODEL, 'choices': [{'index': 0, 'delta': {'tool_calls': [
                        {'index': 0, 'id': 'claim-fixture', 'type': 'function',
                         'function': {'name': 'claim', 'arguments': json.dumps({'value': value})}}
                    ]}, 'finish_reason': 'tool_calls'}]}))
                else:
                    self.wfile.write(answer('Fixture assigned.', finish='stop'))
                self.wfile.write(sse({'choices': [], 'usage': {'prompt_tokens': 8, 'completion_tokens': 2}}))
                self.wfile.write(b'data: [DONE]\n\n')
                return
            self.wfile.write(answer('fixture answer', model='wrong-model' if mode == 'wrong_model' else MODEL))
            self.server.output_sent.set()
            if mode == 'stall_body':
                self.server.release.wait(2)
                return
            if mode == 'drip_body':
                self._drip(b': heartbeat\n\n')
                return
            if mode == 'truncate_after_output':
                return
            self.wfile.write(answer(finish='stop'))
            if mode in {'usage', 'budget_overrun'}:
                self.wfile.write(sse({'choices': [], 'usage': {
                    'prompt_tokens': 8, 'completion_tokens': 33 if mode == 'budget_overrun' else 2,
                }}))
            self.wfile.write(b'data: [DONE]\n\n')
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _drip(self, chunk):
        while not self.server.release.wait(0.01):
            self.wfile.write(chunk)


class LocalProviderTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), MockHandler)
        self.server.lock = threading.Lock()
        self.server.requests = []
        self.server.request_received = threading.Event()
        self.server.output_sent = threading.Event()
        self.server.release = threading.Event()
        self.server.mode = 'usage'
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
        self.thread.start()
        self.url = f'http://127.0.0.1:{self.server.server_port}/v1'
        self.addCleanup(self.thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.release.set)

    def provider(self, **kwargs):
        return LocalProvider(self.url, **({'timeout': .5, 'retry_delay': 0} | kwargs))

    def test_local_stream_quarantines_only_a_reviewable_coding_proposal(self):
        self.server.mode = 'coding_proposal'
        plan = ProposalPlan(Family.INVOICE_CALCULATOR, MODEL, 42, 100, 50, self.url)
        manifest = RunManifest('1' * 40, '1' * 64, '2' * 64, '3' * 64, plan.sha256, '4' * 64,
                               '5' * 64, plan.seed, AdmissionBudget(100, 1, 1, 900))
        with TemporaryDirectory() as work:
            db = Path(work) / 'ledger.db'
            source = Path(work) / 'review.py'
            ledger = ControlLedger(db)
            view = ledger.create('run', manifest=manifest, token_limit=100, step_limit=1, max_jobs=1, wall_seconds=900)
            approved = '6' * 64
            view = ledger.preflight('run', expected_revision=view['revision'], report_ref=approved, passed=True)
            ledger.command('run', action='start', command_id='start', actor='reviewer',
                           expected_revision=view['revision'], reason='Approved synthetic available tool')
            args = ['propose-coding-source', '--family', 'invoice-calculator', '--model', MODEL, '--url', self.url,
                    '--tokens', '100', '--completion-limit', '50', '--db', str(db), '--run', 'run', '--output', str(source)]
            with redirect_stderr(StringIO()):
                self.assertEqual(main(args), 2)
                self.assertEqual(main(args + ['--confirm-proposal', '--url', 'http://127.0.0.1:12345/v1']), 2)
            self.assertEqual(self.server.requests, [])
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(main(args + ['--confirm-proposal']), 0)
            self.assertEqual(json.loads(output.getvalue())['outcome'], 'quarantined')
            self.assertEqual(ledger.jobs('run')[0]['tokens_used'], 20)
            self.assertEqual(source.read_bytes(), b'def invoice(example):\n    return 0\n')
            self.assertEqual(ledger.view('run')['state'], 'COMPLETED')
        request, = self.server.requests
        self.assertEqual([tool['function']['name'] for tool in request[1]['tools']], ['submit_source'])
        self.assertNotIn('locked_holdout', str(request))

    def test_synthetic_agent_loop_uses_typed_transport_and_independent_verifier(self):
        self.server.mode = 'fixture_agent'
        case = generate_case(CaseRequest(Family.ISSUE_TRIAGE, Difficulty.L1, 7, Split.LOCKED_HOLDOUT))
        result = evaluate_fixture(case, self.provider(), model=MODEL, budget=AgentBudget(3, 1, 100, 32, 2))
        self.assertEqual((result.outcome, result.evaluation.verdict), (AgentOutcome.EVALUATED, Verdict.PASS))
        self.assertEqual(result.reported_tokens, 20)
        requests = [item[1] for item in self.server.requests]
        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[1]['messages'][-1], {'role': 'tool', 'content': '{"accepted":true}',
                                                       'tool_call_id': 'claim-fixture'})
        self.assertNotIn(case.trusted_case.case_id, str(requests))

    def test_numeric_loopback_only(self):
        for url in ('http://localhost:9000/v1', 'https://127.0.0.1:9000/v1',
                    'http://127.0.0.1/v1', 'http://127.0.0.1:9000/v1?query',
                    'http://127.0.0.1:9000/v1?', 'http://127.0.0.1:9000/v1#',
                    'http://user@127.0.0.1:9000/v1', 'http://127.0.0.1:9000/other',
                    'http://192.0.2.1:9000/v1', 'http://[::1%25lo]:9000/v1',
                    ' http://127.0.0.1:9000/v1', 'http://127.0.0.1:9000/v\n1'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                LocalProvider(url)
        LocalProvider('http://[::1]:9000/v1')

    def test_ledger_admits_a_loopback_fixture_before_the_first_model_request(self):
        self.server.mode = 'fixture_agent'
        case = generate_case(CaseRequest(Family.ISSUE_TRIAGE, Difficulty.L1, 7, Split.TRAIN))
        job = AgentFixtureJob('issue-fixture', case, MODEL, AgentBudget(3, 1, 100, 8, 2))
        manifest = RunManifest('1' * 40, '2' * 64, '3' * 64, '4' * 64, job.sha256, '5' * 64,
                               '6' * 64, 7, AdmissionBudget(100, 4, 1, 10))
        approved = '7' * 64
        with TemporaryDirectory() as work:
            ledger = ControlLedger(Path(work) / 'ledger.db')
            view = ledger.create('run', manifest=manifest, token_limit=100, step_limit=4, max_jobs=1, wall_seconds=10)
            view = ledger.preflight('run', expected_revision=view['revision'], report_ref=approved, passed=True)
            self.assertEqual(self.server.requests, [])
            ledger.command('run', command_id='start', actor='reviewer', action='start', expected_revision=view['revision'],
                           reason='Approved synthetic available tool')
            result = execute_agent_fixture_job(ledger, 'run', manifest, job, approved, self.provider())
            self.assertEqual((result.outcome, result.evaluation.verdict), (AgentOutcome.EVALUATED, Verdict.PASS))
            self.assertEqual(ledger.jobs('run')[0]['tokens_used'], 20)
            self.assertEqual(len(self.server.requests), 2)

    def test_request_response_and_no_proxy_or_dns(self):
        with (patch.dict('os.environ', {'HTTP_PROXY': 'http://127.0.0.1:1', 'NO_PROXY': ''}),
              patch('socket.getaddrinfo', side_effect=AssertionError('unexpected DNS'))):
            result = self.provider().complete(REQUEST)
        self.assertEqual(result.status, ProviderStatus.COMPLETED)
        self.assertEqual(result.attempts, 1)
        self.assertEqual(result.response.content, 'fixture answer')
        self.assertEqual(result.response.finish_reason, FinishReason.STOP)
        self.assertEqual(result.response.usage.prompt_tokens, 8)
        self.assertEqual(self.server.requests, [('/v1/chat/completions', {
            'model': MODEL, 'messages': [{'role': 'user', 'content': 'synthetic prompt'}],
            'max_tokens': 32, 'stream': True, 'stream_options': {'include_usage': True},
        }, f'127.0.0.1:{self.server.server_port}')])

    def test_tools_and_explicit_reasoning_profile_only_serialize_data(self):
        call = ToolCall('prior', 'record_test', '{"ticket":"fixture"}')
        request = ChatRequest(MODEL, (
            ChatMessage(MessageRole.USER, 'Read test ticket'),
            ChatMessage(MessageRole.ASSISTANT, tool_calls=(call,)),
            ChatMessage(MessageRole.TOOL, 'synthetic observation', tool_call_id='prior'),
        ), 32, tools=(FunctionTool('record_test', 'Synthetic fixture', {'type': 'object'}),),
            reasoning_effort='high', seed=7, temperature=0)
        with self.assertRaises(ValueError):
            self.provider().complete(request)
        self.assertEqual(self.server.requests, [])
        result = self.provider(reasoning_field=ReasoningField.CHAT_TEMPLATE).complete(request)
        self.assertEqual(result.status, ProviderStatus.COMPLETED)
        payload = self.server.requests[0][1]
        self.assertEqual(payload['chat_template_kwargs'], {'reasoning_effort': 'high'})
        self.assertEqual((payload['seed'], payload['temperature']), (7, 0))
        self.assertNotIn('reasoning_effort', payload)
        self.assertEqual(payload['messages'][1]['tool_calls'], [{'id': 'prior', 'type': 'function',
                         'function': {'name': 'record_test', 'arguments': '{"ticket":"fixture"}'}}])
        self.assertEqual(payload['messages'][2]['tool_call_id'], 'prior')
        self.assertEqual(payload['tools'][0]['function']['name'], 'record_test')

    def test_completed_declared_tool_is_returned_as_data(self):
        self.server.mode = 'tool_response'
        result = self.provider().complete(REQUEST)
        self.assertEqual(result.status, ProviderStatus.PROTOCOL_ERROR)
        self.assertIsNone(result.response)
        typed = ChatRequest(MODEL, REQUEST.messages, 32, tools=(FunctionTool('record_test', '', {}),))
        result = self.provider().complete(typed)
        self.assertEqual(result.status, ProviderStatus.COMPLETED)
        self.assertEqual(result.response.finish_reason, FinishReason.TOOL_CALLS)
        self.assertEqual(result.response.tool_calls,
                         (ToolCall('fixture-call', 'record_test', '{"ticket":"fixture"}'),))
        self.assertIsNone(result.response.usage)

    def test_http_chunking_and_sse_framing_are_independent(self):
        self.server.mode = 'chunked'
        result = self.provider().complete(REQUEST)
        self.assertEqual(result.status, ProviderStatus.COMPLETED)
        self.assertEqual(result.response.content, 'fixture answer')

    def test_preexpired_or_cancelled_call_never_connects(self):
        result = self.provider().complete(REQUEST, deadline=time.monotonic() - 1)
        self.assertEqual((result.status, result.attempts), (ProviderStatus.DEADLINE_EXCEEDED, 0))
        cancellation = threading.Event()
        cancellation.set()
        result = self.provider().complete(REQUEST, cancellation=cancellation)
        self.assertEqual((result.status, result.attempts), (ProviderStatus.CANCELLED, 0))
        self.assertEqual(self.server.requests, [])

    def test_deadline_interrupts_silent_and_dripping_headers_and_body(self):
        for mode in ('stall_headers', 'drip_headers', 'stall_body', 'drip_body'):
            with self.subTest(mode=mode):
                self.server.mode = mode
                start = time.monotonic()
                result = self.provider(timeout=1).complete(REQUEST, deadline=start + .10)
                self.assertEqual(result.status, ProviderStatus.DEADLINE_EXCEEDED)
                self.assertEqual(result.attempts, 1)
                self.assertIsNone(result.response)
                self.assertLess(time.monotonic() - start, .65)

    def test_cancellation_interrupts_stalled_headers_and_streaming_body(self):
        for mode in ('stall_headers', 'drip_body'):
            with self.subTest(mode=mode), ThreadPoolExecutor(max_workers=1) as pool:
                self.server.mode = mode
                self.server.request_received.clear()
                self.server.output_sent.clear()
                cancellation = threading.Event()
                future = pool.submit(self.provider(timeout=1.5).complete, REQUEST, cancellation=cancellation)
                ready = self.server.request_received if mode == 'stall_headers' else self.server.output_sent
                self.assertTrue(ready.wait(1))
                start = time.monotonic()
                cancellation.set()
                result = future.result(timeout=.65)
                self.assertEqual(result.status, ProviderStatus.CANCELLED)
                self.assertIsNone(result.response)
                self.assertLess(time.monotonic() - start, .65)

    def test_rate_limit_retry_is_bounded_and_shares_deadline(self):
        self.server.mode = 'retry'
        result = self.provider(max_attempts=2).complete(REQUEST)
        self.assertEqual((result.status, result.attempts), (ProviderStatus.COMPLETED, 2))
        self.server.mode = 'rate_limited'
        result = self.provider(max_attempts=3).complete(REQUEST)
        self.assertEqual((result.status, result.attempts, result.http_status),
                         (ProviderStatus.HTTP_ERROR, 3, 429))
        result = self.provider(timeout=.12, retry_delay=.5).complete(REQUEST)
        self.assertEqual((result.status, result.attempts), (ProviderStatus.DEADLINE_EXCEEDED, 1))

    def test_redirect_ambiguous_failures_and_protocol_errors_are_never_retried(self):
        for mode, status in (('redirect', ProviderStatus.HTTP_ERROR),
                             ('service_unavailable', ProviderStatus.HTTP_ERROR),
                             ('drop_before_headers', ProviderStatus.CONNECTION_ERROR),
                             ('truncate_after_output', ProviderStatus.PROTOCOL_ERROR),
                             ('wrong_model', ProviderStatus.PROTOCOL_ERROR)):
            with self.subTest(mode=mode):
                self.server.mode = mode
                before = len(self.server.requests)
                result = self.provider(max_attempts=3).complete(REQUEST)
                self.assertEqual((result.status, result.attempts), (status, 1))
                self.assertEqual(len(self.server.requests), before + 1)
                self.assertIsNone(result.response)

    def test_reported_budget_overrun_retains_usage_without_output(self):
        self.server.mode = 'budget_overrun'
        result = self.provider(max_attempts=3).complete(REQUEST)
        self.assertEqual((result.status, result.attempts), (ProviderStatus.COMPLETION_LIMIT_EXCEEDED, 1))
        self.assertEqual(result.overrun_usage.completion_tokens, 33)
        self.assertIsNone(result.response)

    def test_connection_refusal_before_any_request_is_retryable(self):
        with socket.socket() as blocked:
            blocked.bind(('127.0.0.1', 0))
            port = blocked.getsockname()[1]
            result = LocalProvider(f'http://127.0.0.1:{port}/v1', timeout=.5, max_attempts=2,
                                   retry_delay=0).complete(REQUEST)
        self.assertEqual((result.status, result.attempts), (ProviderStatus.CONNECTION_ERROR, 2))

    def test_request_validation_requires_no_io(self):
        for request in (ChatRequest(MODEL, (), 32), ChatRequest(MODEL, REQUEST.messages, True),
                        ChatRequest(MODEL, (ChatMessage(MessageRole.TOOL, 'missing correlation'),), 32),
                        ChatRequest(MODEL, REQUEST.messages, 32, seed=True),
                        ChatRequest(MODEL, REQUEST.messages, 32, temperature=float('nan'))):
            with self.subTest(request_type=type(request)), self.assertRaises(ValueError):
                self.provider().complete(request)
        self.assertEqual(self.server.requests, [])

    def test_request_size_and_message_count_are_unlimited_by_default_and_optional_caps_hold(self):
        import evolution_lab.local_provider as module
        from unittest.mock import patch
        self.assertIsNone(module.MAX_REQUEST_BYTES)
        self.assertIsNone(module.MAX_MESSAGES)
        large = ChatRequest(MODEL, (ChatMessage(MessageRole.USER, 'a' * 2 * 1024 * 1024),), 32)
        with patch.object(module, 'MAX_REQUEST_BYTES', 1024 * 1024), self.assertRaises(ValueError):
            self.provider().complete(large)
        many = ChatRequest(MODEL, REQUEST.messages * 3, 32)
        with patch.object(module, 'MAX_MESSAGES', 2), self.assertRaises(ValueError):
            self.provider().complete(many)
        self.assertEqual(self.server.requests, [])
