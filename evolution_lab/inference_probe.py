"""Bounded, local-only Qwen4 endpoint screening. Does not execute model output."""
from __future__ import annotations

import argparse
import concurrent.futures
import ipaddress
import json
import math
import os
import platform
import re
import statistics
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

MAX_BYTES = 16 * 1024 * 1024
MAX_LINE = 1024 * 1024
DEFAULT_URL = 'http://127.0.0.1:8888/v1'
DEFAULT_MODEL = 'unsloth/Qwen4-35B-A3B-GGUF:UD-IQ2_M'
UPSTREAM = 'a565fd2d1dca504ef5104a7cc0f3bdc4ab9b4fd2'
MAX_PROFILE_BYTES = 8 * 1024
PROFILE_ENGINES = ('unsloth', 'llama.cpp', 'vllm', 'sglang')
PROFILE_SHA256 = re.compile(r'[a-f0-9]{64}')
PROFILE_BUILD = re.compile(r'(?:[a-f0-9]{7,64}|b[0-9]{1,10}|v?[0-9]+(?:\.[0-9]+)+(?:[.+_-][a-zA-Z0-9]+)*)')
PROFILE_FORMAT = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9._-]{0,47}')
PROFILE_PATTERNS = {
    'model_sha256': PROFILE_SHA256,
    'template_sha256': PROFILE_SHA256,
    'engine_build': PROFILE_BUILD,
    'quantization': PROFILE_FORMAT,
    'kv_cache': PROFILE_FORMAT,
}
PROFILE_REQUIRED_FIELDS = {'schema_version', 'engine', 'mtp_depth', *PROFILE_PATTERNS}
PROFILE_FIELDS = PROFILE_REQUIRED_FIELDS | {'initial_cache_state'}


class ProtocolError(Exception):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ProtocolError('HTTP redirects are forbidden')


def local_url(value):
    u = urllib.parse.urlsplit(value)
    try:
        local = ipaddress.ip_address(u.hostname or '').is_loopback
        port = u.port
    except ValueError:
        local, port = False, None
    if (u.scheme != 'http' or not local or not port or u.username or u.password
            or u.query or u.fragment or u.path.rstrip('/') != '/v1'):
        raise ValueError('Use an explicit loopback HTTP endpoint, e.g. http://127.0.0.1:8888/v1')
    return value.rstrip('/')


class Client:
    def __init__(self, base_url, timeout=60, api_key=None):
        self.base_url = local_url(base_url)
        if not math.isfinite(timeout) or not 1 <= timeout <= 600:
            raise ValueError('timeout must be 1–600 seconds')
        self.timeout = timeout
        self.api_key = api_key

    def open(self, route, payload=None):
        if route not in ('/models', '/chat/completions'):
            raise ValueError('unsupported API route')
        headers = {'Accept': 'application/json' if payload is None else 'text/event-stream'}
        if self.api_key:
            headers['Authorization'] = 'Bearer ' + self.api_key
        data = None
        if payload is not None:
            headers['Content-Type'] = 'application/json'
            data = json.dumps(payload).encode('utf-8')
        req = urllib.request.Request(self.base_url + route, data=data, headers=headers)
        # Never route a local model request through an environment-configured proxy.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        return opener.open(req, timeout=min(self.timeout, 30))

    def models(self):
        with self.open('/models') as response:
            raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ProtocolError('model list too large')
        obj = json.loads(raw)
        return [v['id'] for v in obj['data'] if isinstance(v.get('id'), str)]

    def complete(self, payload):
        t0 = time.monotonic()
        first = last = None
        content, reasoning, calls = [], [], {}
        finish, usage, reported_model, done = None, None, None, False
        size = 0
        with self.open('/chat/completions', payload) as response:
            if response.headers.get_content_type() != 'text/event-stream':
                raise ProtocolError('server did not return SSE')
            pending = []
            while True:
                if time.monotonic() - t0 > self.timeout:
                    raise TimeoutError('request deadline')
                raw = response.readline(MAX_LINE + 1)
                size += len(raw)
                if len(raw) > MAX_LINE or size > MAX_BYTES:
                    raise ProtocolError('SSE size limit exceeded')
                if not raw:
                    break
                line = raw.decode('utf-8').rstrip('\r\n')
                if line.startswith('data:'):
                    pending.append(line[5:].lstrip(' '))
                    continue
                if line or not pending:
                    continue
                event = '\n'.join(pending)
                pending.clear()
                if event == '[DONE]':
                    done = True
                    break
                obj = json.loads(event)
                if obj.get('error'):
                    raise ProtocolError('server stream error')
                if obj.get('model'):
                    reported_model = obj['model']
                if obj.get('usage') is not None:
                    usage = obj['usage']
                choices = obj.get('choices') or []
                if len(choices) > 1:
                    raise ProtocolError('unexpected multiple choices')
                for choice in choices:
                    if choice.get('index', 0) != 0:
                        raise ProtocolError('unexpected choice index')
                    delta = choice.get('delta') or {}
                    c = delta.get('content') or ''
                    r = delta.get('reasoning_content') or delta.get('reasoning') or ''
                    fragments = delta.get('tool_calls') or []
                    if c or r or fragments:
                        last = time.monotonic() - t0
                        if first is None:
                            first = last
                    content.append(c)
                    reasoning.append(r)
                    for part in fragments:
                        idx = part.get('index')
                        if type(idx) is not int or not 0 <= idx < 16:
                            raise ProtocolError('invalid tool index')
                        call = calls.setdefault(idx, {'id': '', 'name': '', 'arguments': ''})
                        call['id'] += part.get('id') or ''
                        function = part.get('function') or {}
                        call['name'] += function.get('name') or ''
                        call['arguments'] += function.get('arguments') or ''
                    if choice.get('finish_reason') is not None:
                        if finish is not None and finish != choice['finish_reason']:
                            raise ProtocolError('inconsistent finish reason')
                        finish = choice['finish_reason']
        if not done or finish is None or pending:
            raise ProtocolError('incomplete SSE stream')
        return {'content': ''.join(content), 'reasoning': ''.join(reasoning),
                'tool_calls': [calls[i] for i in sorted(calls)], 'finish_reason': finish,
                'usage': usage, 'reported_model': reported_model,
                'first_output_event_s': first, 'last_output_event_s': last, 'wall_s': time.monotonic() - t0}


def fixture(index, context_blocks=0, sustained_rows=0):
    """Independent tiny quality probes; not a full agent or GPU decode benchmark."""
    tag = f'T-{index:06d}'
    kind = index % 3
    # Synthetic unrelated text, count in blocks rather than assuming a tokenizer.
    noise = '\n'.join(f'Unrelated record {i}: category=reference; status=archived; value={i*17%101}.'
                      for i in range(context_blocks))
    if sustained_rows:
        expected = '\n'.join(f'{tag},{i:04d},{i*i}' for i in range(1, sustained_rows+1))
        prompt = (f'Generate a CSV without a header or code fences for ticket {tag}. '
                  f'For integers i=1 through {sustained_rows}, write one row exactly as '
                  f'{tag},<i padded to four digits>,<i squared as an unpadded integer>. '
                  'Return all rows in increasing order and no other text.')
        tools = None
        name = 'sustained_structured_output'
    elif kind == 0:
        prompt = f'For ticket {tag}, compute the output of sum(x*x for x in range(1, 5)). Return only {tag}:<integer>.'
        expected = f'{tag}:30'
        tools = None
        name = 'coding_arithmetic'
    elif kind == 1:
        prompt = (f'For ticket {tag}, use this synthetic table: A=open, priority=2; '
                  'B=closed, priority=1; C=open, priority=1. Select the open record '
                  f'with lowest numeric priority. Return only {tag}:<record>.')
        expected = f'{tag}:C'
        tools = None
        name = 'browser_state'
    else:
        prompt = f'Call the provided record_ticket tool exactly once with ticket {tag}. Do not answer in prose.'
        tools = [{'type': 'function', 'function': {'name': 'record_ticket',
                  'description': 'Record a synthetic test ticket; no real side effects.',
                  'parameters': {'type': 'object', 'properties': {'ticket': {'type': 'string'}},
                                 'required': ['ticket'], 'additionalProperties': False}}}]
        expected = tag
        name = 'tool_schema'
    return {'name': name, 'tag': tag, 'prompt': noise + '\n' + prompt, 'expected': expected, 'tools': tools}


def count(usage, key):
    n = usage.get(key) if isinstance(usage, dict) else None
    return n if type(n) is int and n >= 0 else None


def check_result(response, case):
    if response['finish_reason'] not in ('stop', 'tool_calls'):
        return False
    if case['tools'] is None:
        return (response['finish_reason'] == 'stop' and not response['tool_calls']
                and response['content'].strip() == case['expected'])
    calls = response['tool_calls']
    if response['finish_reason'] != 'tool_calls' or len(calls) != 1:
        return False
    try:
        return (bool(calls[0]['id']) and calls[0]['name'] == 'record_ticket'
                and json.loads(calls[0]['arguments']) == {'ticket': case['expected']})
    except (ValueError, KeyError, TypeError):
        return False


def run_one(client, model, case, max_tokens, trial_start=None):
    t0 = time.monotonic()
    payload = {'model': model, 'messages': [{'role': 'user', 'content': case['prompt']}],
               'max_tokens': max_tokens, 'temperature': 0, 'stream': True,
               'stream_options': {'include_usage': True}}
    if case['tools']:
        payload.update(tools=case['tools'], tool_choice='auto')
    base = {'case': case['name'], 'ticket': case['tag'], 'prompt_chars': len(case['prompt']),
            'start_offset_s': t0-trial_start if trial_start is not None else None}
    try:
        result = client.complete(payload)
        usage = result['usage']
        output = count(usage, 'completion_tokens')
        return dict(base, status='ok', correct=(result['reported_model'] == model and check_result(result, case)),
                    finish_reason=result['finish_reason'], reported_model=result['reported_model'],
                    prompt_tokens=count(usage, 'prompt_tokens'), completion_tokens=output,
                    first_output_event_s=result['first_output_event_s'], last_output_event_s=result['last_output_event_s'],
                    wall_s=result['wall_s'],
                    e2e_completion_tps=(output / result['wall_s'] if output is not None and result['wall_s'] > 0 else None))
    except Exception as exc:
        # Do not expose server bodies, prompts, model output or auth headers.
        return dict(base, status='error', error_type=type(exc).__name__,
                    http_status=exc.code if isinstance(exc, urllib.error.HTTPError) else None,
                    correct=False, completion_tokens=None, prompt_tokens=None,
                    first_output_event_s=None, last_output_event_s=None, wall_s=time.monotonic()-t0,
                    e2e_completion_tps=None)


def percentile(values, p):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered)*p)-1)]


def peak_overlap(intervals):
    events = [(t, change) for a,b in intervals if b > a for t,change in ((a,1),(b,-1))]
    active = peak = 0
    for _,change in sorted(events):
        active += change
        peak = max(active,peak)
    return peak


def trial(client, model, concurrency, repeat, max_tokens, context_blocks, sustained_rows=0):
    # Each concurrency level receives the same 24 fixtures in a repeat.
    cases = [fixture(repeat*24+i, context_blocks, sustained_rows) for i in range(24)]
    start = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
        results = list(pool.map(lambda c: run_one(client, model, c, max_tokens, start), cases))
    wall = time.monotonic()-start
    complete = [r['completion_tokens'] for r in results]
    all_usage = all(n is not None for n in complete)
    valid = sum(r['correct'] for r in results)
    in_flight = [(r['start_offset_s'],r['start_offset_s']+r['wall_s']) for r in results]
    output_windows = [(r['start_offset_s']+r['first_output_event_s'],
                       r['start_offset_s']+r['last_output_event_s']) for r in results
                      if r['first_output_event_s'] is not None and r['last_output_event_s'] is not None]
    return {'concurrency': concurrency, 'repeat': repeat, 'wall_s': wall,
            'requests': len(results), 'valid': valid, 'peak_client_inflight': peak_overlap(in_flight),
            'peak_client_observed_output_windows': peak_overlap(output_windows), 'errors': sum(r['status'] != 'ok' for r in results),
            'missing_usage': sum(n is None for n in complete),
            'aggregate_reported_completion_tps': sum(complete)/wall if all_usage and wall else None,
            'valid_probes_per_wall_hour': valid*3600/wall if wall else None,
            'p50_request_wall_s': statistics.median(r['wall_s'] for r in results),
            'p95_request_wall_s': percentile([r['wall_s'] for r in results], .95),
            'p95_first_output_event_s': percentile([r['first_output_event_s'] for r in results if r['first_output_event_s'] is not None], .95),
            'results': results}


def diagnostic(command):
    try:
        proc = subprocess.run(command, capture_output=True, text=True, timeout=8, check=False)
        return {'status': 'observed' if proc.returncode == 0 else 'unavailable',
                'value': proc.stdout.strip()[:4096] if proc.returncode == 0 else None}
    except (OSError, subprocess.TimeoutExpired):
        return {'status': 'unavailable', 'value': None}


def hardware():
    return {'os': platform.system(), 'release': platform.release(), 'python': platform.python_version(),
            'cpu_logical': os.cpu_count(),
            'gpu': diagnostic(['nvidia-smi', '--query-gpu=name,driver_version,memory.total,memory.used,utilization.gpu,temperature.gpu,power.draw', '--format=csv']),
            'docker_client': diagnostic(['docker', '--version'])}


def _unique_profile_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError('duplicate profile metadata field')
    return fields


def load_profile_metadata(path: Path, *, mode: str) -> dict:
    """Read small, allowlisted operator declarations before contacting the endpoint."""
    try:
        if not path.is_file():
            raise ValueError('profile metadata requires a regular file')
        with path.open('rb') as source:
            raw = source.read(MAX_PROFILE_BYTES + 1)
    except OSError:
        raise ValueError('unable to read profile metadata') from None
    if len(raw) > MAX_PROFILE_BYTES:
        raise ValueError('profile metadata exceeds 8 KiB')
    try:
        metadata = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_profile_fields)
    except (ValueError, RecursionError):
        raise ValueError('profile metadata must be UTF-8 JSON with unique keys') from None
    if not isinstance(metadata, dict) or not PROFILE_REQUIRED_FIELDS <= metadata.keys() <= PROFILE_FIELDS:
        raise ValueError('profile metadata has missing or unknown fields')
    if type(metadata['schema_version']) is not int or metadata['schema_version'] != 1:
        raise ValueError('invalid profile metadata schema_version')
    if metadata['engine'] not in PROFILE_ENGINES:
        raise ValueError('invalid profile metadata engine')
    for field, pattern in PROFILE_PATTERNS.items():
        value = metadata[field]
        if not isinstance(value, str) or len(value) > 64 or not pattern.fullmatch(value):
            raise ValueError(f'invalid profile metadata {field}')
    depth = metadata['mtp_depth']
    if type(depth) is not int or not 0 <= depth <= 3:
        raise ValueError('invalid profile metadata mtp_depth')
    if 'initial_cache_state' in metadata or mode == 'bakeoff':
        if metadata.get('initial_cache_state') not in ('cold', 'warm'):
            raise ValueError('profile metadata initial_cache_state must be cold or warm')
    return metadata


def write_report(path, report):
    # Exclusive creation; never silently overwrite prior evidence.
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open('x', encoding='utf-8') as out:
        json.dump(report, out, ensure_ascii=False, indent=2, allow_nan=False)
        out.write('\n')


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode', choices=['preflight', 'bakeoff'])
    p.add_argument('--url', default=DEFAULT_URL)
    p.add_argument('--model', default=DEFAULT_MODEL)
    p.add_argument('--profile', default='unsloth-reference')
    p.add_argument('--profile-metadata', type=Path, help='optional JSON file of operator-declared profile identity')
    p.add_argument('--timeout', type=float, default=60)
    p.add_argument('--concurrency', type=int, nargs='+', default=[1, 2, 4, 8])
    p.add_argument('--repeats', type=int, default=3)
    p.add_argument('--max-tokens', type=int, default=512)
    p.add_argument('--context-blocks', type=int, default=0)
    p.add_argument('--sustained-rows', type=int, default=0, help='0=protocol mix; positive=longer deterministic CSV output')
    p.add_argument('--output', required=True)
    p.add_argument('--confirm-bakeoff', action='store_true')
    a = p.parse_args(argv)
    if (not 1 <= a.repeats <= 3 or not 1 <= a.max_tokens <= 8192
            or not 0 <= a.context_blocks <= 1000 or not 0 <= a.sustained_rows <= 400
            or not 1 <= len(a.concurrency) <= 4
            or len(set(a.concurrency)) != len(a.concurrency)
            or any(c not in (1, 2, 4, 8) for c in a.concurrency)):
        p.error('invalid bounded test parameters')
    if 'qwen4' not in a.model.lower():
        p.error('this project requires an explicitly named Qwen4 model')
    if a.mode == 'bakeoff' and (3+24*a.repeats*len(a.concurrency))*a.max_tokens > 1_000_000:
        p.error('requested completion budget exceeds one million tokens; use fewer trials or a lower cap')
    if a.mode == 'bakeoff' and not a.confirm_bakeoff:
        p.error('bakeoff sends model requests; pass --confirm-bakeoff explicitly')
    if Path(a.output).exists():
        p.error('output already exists; choose a fresh report filename')
    try:
        profile_metadata = (load_profile_metadata(a.profile_metadata, mode=a.mode)
                            if a.profile_metadata is not None else None)
        client = Client(a.url, a.timeout, os.environ.get('EVOLUTION_LAB_LOCAL_API_KEY'))
    except ValueError as exc:
        p.error(str(exc))
    report = {'schema_version': 1, 'upstream_revision': UPSTREAM, 'created_unix': time.time(),
              'mode': a.mode, 'profile_label': a.profile, 'requested_model': a.model,
              'hardware_start': hardware(), 'limitations': ['model ID is not a checkpoint hash',
              'synthetic protocol/quality screening only; not closed-loop or GPU decode benchmark',
              'first SSE output event is not exact TTFT', 'client output-window overlap does not prove GPU batching; GPU time and cache metrics not established',
              'context blocks are not token counts', 'no model output or prompt archived'], 'trials': []}
    if profile_metadata is not None:
        report['profile_metadata'] = dict(profile_metadata, provenance='operator_declared')
        report['limitations'].append('profile metadata records operator declarations only')
    try:
        models = client.models()
        report['model_present'] = a.model in models
        report['endpoint_status'] = 'reachable'
    except Exception as exc:
        report.update(endpoint_status='unavailable', model_present=False, endpoint_error=type(exc).__name__)
    if a.mode == 'bakeoff' and report['model_present']:
        report['settings'] = {'concurrency': a.concurrency, 'repeats': a.repeats, 'max_tokens': a.max_tokens,
                              'context_blocks': a.context_blocks, 'sustained_rows': a.sustained_rows, 'requests_per_trial': 24,
                              'request_count_upper_bound': 3+24*a.repeats*len(a.concurrency)}
        # Explicit warmup excluded from timed trials. Fail closed if server errors.
        report['warmup'] = [run_one(client, a.model, fixture(999000+i,a.context_blocks,a.sustained_rows),a.max_tokens) for i in range(3)]
        if all(r['status'] == 'ok' and r['correct'] and r['completion_tokens'] is not None for r in report['warmup']):
            # Rotate order across repeats to reduce time-order effects.
            for repeat in range(a.repeats):
                levels = a.concurrency[repeat % len(a.concurrency):] + a.concurrency[:repeat % len(a.concurrency)]
                for c in levels:
                    report['trials'].append(trial(client, a.model, c, repeat, a.max_tokens, a.context_blocks,a.sustained_rows))
        else:
            report['screening_blocked'] = 'warmup protocol, usage or quality failure'
    report['hardware_end'] = hardware()
    write_report(a.output, report)
    if not report['model_present']:
        return 2
    if a.mode == 'bakeoff' and (not report['trials'] or any(t['errors'] or t['valid'] != t['requests'] or t['missing_usage'] for t in report['trials'])):
        return 3
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
