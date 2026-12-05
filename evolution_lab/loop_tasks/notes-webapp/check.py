"""Hidden check for notes-webapp: API scenarios and Playwright scenarios compared with a trusted model."""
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


for _name in ('mdmodel', 'nmodel', 'harness'):
    _load(_name, _name + '.py')
scenarios = _load('notes_scenarios', 'scenarios.py')
from harness import Api, Ui  # noqa: E402


def build(rng):
    cases, expected = [], {}
    for name, kind, function in scenarios.ALL:
        scenario = (Api if kind == 'api' else Ui)(random.Random(rng.getrandbits(64)), name)
        function(scenario, scenario.rng)
        case, want = scenario.case()
        cases.append(case)
        expected[name] = want
    return cases, expected, {}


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


def label(step):
    if 'method' in step:
        return '%s %s' % (step['method'], __import__('re').sub(r'\d+', ':id', step['path']))
    return step.get('do') or list(step)[0]


def compare(case, observation, expected):
    if observation.get('startup'):
        return 'startup: ' + str(observation['startup'])
    got_steps = observation.get('steps', [])
    for index, want in enumerate(expected['steps']):
        step = case['steps'][index]
        where = 'step %d %s' % (index, label(step))
        if index >= len(got_steps):
            return 'missing: no observation for %s' % where
        got = got_steps[index]
        if 'restart_failed' in got:
            return 'restart: app did not come back (%s)' % got['restart_failed']
        if 'exception' in got:
            return 'exception: %s (%s)' % (where, got['exception'][:120])
        if 'status' in want:
            if got.get('status') != want['status']:
                return 'status: %s' % where
            if got['headers'] != want['headers']:
                return 'headers: %s' % where
            difference = find_difference(scrub(got['body']), scrub(want['body']))
            if difference:
                return 'body: %s at %s' % (where, difference)
        else:
            difference = find_difference(got, want)
            if difference:
                return ('page: %s at %s' if case['kind'] == 'ui' else 'result: %s at %s') % (where, difference.split(' ')[0])
    return None
