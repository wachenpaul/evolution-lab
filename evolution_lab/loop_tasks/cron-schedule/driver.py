"""Driver for cron-schedule: calls the candidate's cronsched package (and its CLI)."""
import datetime
import signal
import subprocess
import sys


def _start(op):
    if 'start_dt' in op:
        return datetime.datetime(*op['start_dt'])
    return op['start']


def _plain(value, depth=0):
    if value is None or type(value) in (bool, int, str):
        return value
    if type(value) in (list, tuple) and depth < 3:
        return [_plain(item, depth + 1) for item in value]
    return ['TYPE', type(value).__name__]


def execute(cronsched, op, repo):
    kind = op['op']
    if kind == 'cli':
        process = subprocess.run([sys.executable, '-m', 'cronsched', *op['args']], cwd=str(repo),
                                 capture_output=True, text=True, timeout=60)
        return [process.returncode, process.stdout, process.stderr]
    try:
        if kind == 'parse':
            cronsched.parse(op['expr'])
            return 'ok'
        if kind == 'next':
            return _plain(cronsched.next_times(op['expr'], _start(op), op['n']))
        if kind == 'prev':
            return _plain(cronsched.prev_time(op['expr'], _start(op)))
        if kind == 'matches':
            return _plain(cronsched.matches(op['expr'], _start(op)))
        return ['BADOP']
    except Exception as exc:  # noqa: BLE001 - the exception is the observation
        if isinstance(exc, getattr(cronsched, 'CronError', ())) and isinstance(exc, ValueError):
            return ['ERR', 'CronError', str(exc)]
        return ['ERR', type(exc).__name__, str(exc)[:200]]


CASE_BUDGET = 3.0  # seconds for all operations of a case


class _OutOfTime(BaseException):
    pass


def _alarm(signum, frame):
    raise _OutOfTime


def run(case, repo, assets):
    sys.path.insert(0, str(repo))
    signal.signal(signal.SIGALRM, _alarm)
    signal.setitimer(signal.ITIMER_REAL, CASE_BUDGET)
    results = []
    try:
        import cronsched
        for op in case['ops']:
            results.append(execute(cronsched, op, repo))
    except _OutOfTime:
        results += [['TIMEOUT']] * (len(case['ops']) - len(results))
    except BaseException as exc:  # noqa: BLE001
        if not results:
            return {'import_error': f'{type(exc).__name__}: {exc}'}
        results += [['ERR', type(exc).__name__, '']] * (len(case['ops']) - len(results))
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
    return {'results': results}
