"""Evaluation driver for pebble-interpreter: runs ``python -m pebble PROGRAM`` in the candidate repository.

Performance cases get a CPU-time budget relative to a fixed CPython calibration snippet run on the same
machine right before the program (the statement publishes the snippet and the factor).
"""
from pathlib import Path
import resource
import subprocess
import sys
import tempfile

LIMIT = 1 << 20
WALL_LIMIT = 10
CPU_FACTOR = 20
CALIBRATION = '''
def work(n):
    table = {}
    total = 0
    for i in range(n):
        total = (total + i * i) % 1000003
        table[i & 1023] = total
    return total
work(1000000)
'''


def _children_cpu():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


def _calibrate():
    runs = []
    for _ in range(3):
        before = _children_cpu()
        subprocess.run([sys.executable, '-c', CALIBRATION], check=True, capture_output=True)
        runs.append(_children_cpu() - before)
    return min(runs)


def run(case, repo, assets):
    directory = Path(tempfile.mkdtemp(prefix='program-'))
    program = directory / 'program.pb'
    program.write_text(case['source'], encoding='utf-8')
    observation = {}
    wall = WALL_LIMIT
    budget = None
    if case.get('timed'):
        budget = CPU_FACTOR * _calibrate()
        wall = max(WALL_LIMIT, 4 * budget)
        observation['cpu_budget'] = round(budget, 3)
    before = _children_cpu()
    try:
        process = subprocess.run([sys.executable, '-m', 'pebble', str(program)], cwd=str(repo), capture_output=True,
                                 timeout=wall, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        observation['timeout'] = True
        return observation
    used = _children_cpu() - before
    if budget is not None:
        observation['cpu_seconds'] = round(used, 3)
        if used > budget:
            observation['timeout'] = True
    observation.update({'stdout': process.stdout[:LIMIT].decode('utf-8', 'replace'),
                        'stderr': process.stderr[:LIMIT].decode('utf-8', 'replace'), 'exit': process.returncode})
    return observation
