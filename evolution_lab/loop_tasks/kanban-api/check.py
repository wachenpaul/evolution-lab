"""Hidden check for kanban-api: scenarios are replayed against the candidate app and a trusted model."""
import importlib.util
import os
import random
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, filename))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


_load('kanban_model', 'model.py')
_load('kanban_harness', 'harness.py')
scenarios = _load('kanban_scenarios', 'scenarios.py')
from kanban_harness import Scenario  # noqa: E402


def route_of(step):
    return step.get('method', '?') + ' ' + re.sub(r'\d+', ':id', step.get('path', '').split('?')[0])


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


def compare(case, observation, expected):
    if observation.get('startup'):
        return 'startup: ' + str(observation['startup'])
    got_steps, want_steps = observation.get('steps', []), expected['steps']
    for index, want in enumerate(want_steps):
        step = case['steps'][index]
        label = 'step %d %s' % (index, route_of(step) if 'method' in step else list(step)[0])
        if index >= len(got_steps):
            return 'missing: no observation for %s' % label
        got = got_steps[index]
        if 'restart_failed' in got:
            return 'restart: app did not come back (%s)' % got['restart_failed']
        if 'exception' in got:
            return 'exception: %s raised %s' % (label, got['exception'])
        if 'restart' in want or 'scan' in want:
            if got != want:
                return 'scan: %s found plain-text secrets' % label if 'scan' in want else 'restart: %s' % label
            continue
        if got['status'] != want['status']:
            return 'status: %s' % label
        if got['headers'] != want['headers']:
            names = sorted(set(got['headers']) ^ set(want['headers'])
                           or [k for k in want['headers'] if got['headers'].get(k) != want['headers'][k]])
            return 'headers: %s (%s)' % (label, ', '.join(names))
        difference = find_difference(scrub(got['body']), scrub(want['body']))
        if difference:
            return 'body: %s at %s' % (label, difference)
    return None


def build(rng):
    cases, expected = [], {}
    for name, function in scenarios.ALL:
        scenario = Scenario(random.Random(rng.getrandbits(64)), name)
        function(scenario, scenario.rng)
        case, want = scenario.case()
        cases.append(case)
        expected[name] = want
    return cases, expected, {}
