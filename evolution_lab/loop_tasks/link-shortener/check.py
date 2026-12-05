"""Hidden check for link-shortener: scenarios are replayed against the candidate and a trusted model."""
import importlib.util
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, filename))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


_load('shortener_model', 'model.py')
_load('shortener_harness', 'harness.py')
scenarios = _load('shortener_scenarios', 'scenarios.py')

STRICT = ('location', 'www-authenticate', 'allow', 'retry-after', 'x-ratelimit-limit', 'x-ratelimit-remaining',
          'x-ratelimit-reset')
LENIENT = ('content-type', 'cache-control', 'content-disposition')


def scrub(value):
    if isinstance(value, dict):
        return {k: scrub(v) for k, v in value.items() if not (k == 'message' and 'code' in value)}
    if isinstance(value, list):
        return [scrub(v) for v in value]
    return value


def find_difference(got, want, path=''):
    if isinstance(want, dict) and isinstance(got, dict):
        for key in sorted(set(want) | set(got)):
            if key not in got:
                return path + '/' + key + ' missing'
            if key not in want:
                return path + '/' + key + ' unexpected'
            difference = find_difference(got[key], want[key], path + '/' + key)
            if difference:
                return difference
        return None
    if isinstance(want, list) and isinstance(got, list):
        if len(want) != len(got):
            return path + ' length differs'
        for index, (a, b) in enumerate(zip(got, want)):
            difference = find_difference(a, b, '%s[%d]' % (path, index))
            if difference:
                return difference
        return None
    if type(got) is not type(want) or got != want:
        return path + ' value differs'
    return None


def label(step, index):
    if 'method' in step:
        return 'step %d %s %s' % (index, step['method'], '/'.join(step['path'].split('?')[0].split('/')[:3]))
    return 'step %d %s' % (index, step.get('ui') or step.get('burst') or 'restart')


def compare(case, observation, expected):
    if observation.get('startup'):
        return 'startup: ' + str(observation['startup'])
    got_steps = observation.get('steps', [])
    for index, want in enumerate(expected['steps']):
        step = case['steps'][index]
        name = label(step, index)
        if index >= len(got_steps):
            return 'missing: no observation for %s' % name
        got = got_steps[index]
        if 'restart_failed' in got:
            return 'restart: app did not come back (%s)' % got['restart_failed']
        if 'exception' in got:
            return 'exception: %s raised %s' % (name, got['exception'])
        if 'ui_error' in got:
            return 'page: %s failed (%s)' % (name, got['ui_error'])
        if 'ui' in want or 'burst' in want or 'restart' in want:
            if got != want:
                category = 'page' if 'ui' in want else 'concurrency' if 'burst' in want else 'restart'
                difference = find_difference(got.get('ui', got), want.get('ui', want)) if 'ui' in want else ''
                return '%s: %s differs %s' % (category, name, difference)
            continue
        if got['status'] != want['status']:
            return 'status: %s' % name
        for key in STRICT:
            if got['headers'].get(key) != want['headers'].get(key):
                return 'header: %s %s' % (name, key)
        for key in LENIENT:
            if key in want['headers'] and got['headers'].get(key) != want['headers'][key]:
                return 'header: %s %s' % (name, key)
        if 'gen_ok' in want and got.get('gen_ok') is not True:
            return 'generated-code: %s' % name
        difference = find_difference(scrub(got['body']), scrub(want['body']))
        if difference:
            return 'body: %s %s' % (name, difference.split('/')[1] if difference.startswith('/') else difference)
    return None


def build(rng):
    cases, expected = [], {}
    for name, builder in scenarios.CASES:
        case_rng = random.Random(rng.random())
        scenario = builder(case_rng, name)
        case, want = scenario.case()
        cases.append(case)
        expected[name] = want
    return cases, expected, {}
