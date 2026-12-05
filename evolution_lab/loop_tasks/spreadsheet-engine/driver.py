"""Evaluation driver for spreadsheet-engine: replays an edit sequence against ``sheet.Sheet`` in a subprocess.

Timed cases get a CPU-time budget relative to a fixed CPython calibration snippet run on the same machine
right before the case (the statement publishes the snippet and the factor).
"""
import marshal
import resource
import subprocess
import sys

WALL_LIMIT = 20
CPU_FACTOR = 40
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

BOOTSTRAP = r'''
import sys, os, marshal
_out = os.dup(1)
os.dup2(2, 1)
payload = marshal.loads(sys.stdin.buffer.read())
sys.path.insert(0, payload['repo'])

def _describe(error):
    return type(error).__name__ + ': ' + str(error)[:200]

def _tag(value, error_type):
    if value is None:
        return None
    kind = type(value)
    if kind is bool:
        return ['B', value]
    if kind is float:
        return ['N', value]
    if kind is int:
        return ['N', float(value)]
    if kind is str:
        return ['T', value]
    if error_type is not None and isinstance(value, error_type):
        code = getattr(value, 'code', None)
        return ['E', code if isinstance(code, str) else str(value)]
    return ['?', kind.__name__]

result = {'results': []}
try:
    import sheet
    sheet_obj = sheet.Sheet()
    error_type = getattr(sheet, 'CellError', None)
except BaseException as error:
    result['import_error'] = _describe(error)
else:
    results = result['results']
    for index, op in enumerate(payload['ops']):
        kind = op[0]
        try:
            if kind == 'set':
                sheet_obj.set(op[1], op[2])
            elif kind == 'copy':
                sheet_obj.copy(op[1], op[2])
            elif kind in ('insert_rows', 'delete_rows', 'insert_cols', 'delete_cols'):
                getattr(sheet_obj, kind)(op[1], op[2])
            elif kind == 'snap':
                cells = []
                for address in op[1]:
                    try:
                        value = _tag(sheet_obj.value(address), error_type)
                        shown = sheet_obj.display(address)
                        cells.append([value, shown if isinstance(shown, str) else '<' + type(shown).__name__ + '>'])
                    except Exception as error:
                        cells.append({'crash': _describe(error)})
                results.append(cells)
            elif kind == 'inputs':
                texts = []
                for address in op[1]:
                    try:
                        text = sheet_obj.get_input(address)
                        texts.append(text if isinstance(text, str) else '<' + type(text).__name__ + '>')
                    except Exception as error:
                        texts.append('<crash ' + _describe(error) + '>')
                results.append(texts)
            elif kind == 'csv':
                text = sheet_obj.to_csv()
                results.append(text if isinstance(text, str) else '<' + type(text).__name__ + '>')
            elif kind == 'error':
                try:
                    getattr(sheet_obj, op[2])(*op[3])
                except ValueError:
                    results.append('ValueError')
                except TypeError:
                    results.append('TypeError')
                except Exception as error:
                    results.append(type(error).__name__)
                else:
                    results.append('no exception')
        except BaseException as error:
            result['crash'] = 'operation ' + str(index + 1) + ' (' + kind + '): ' + _describe(error)
            break
os.write(_out, marshal.dumps(result))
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


def _plain(value):
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    return value


def run(case, repo, assets):
    payload = marshal.dumps({'repo': str(repo), 'ops': case['ops']})
    observation = {}
    wall = WALL_LIMIT
    budget = None
    if case.get('timed'):
        budget = CPU_FACTOR * _calibrate()
        wall = max(WALL_LIMIT, 4 * budget)
        observation['cpu_budget'] = round(budget, 3)
    before = _children_cpu()
    try:
        process = subprocess.run([sys.executable, '-I', '-c', BOOTSTRAP], input=payload, capture_output=True,
                                 cwd=str(repo), timeout=wall)
    except subprocess.TimeoutExpired:
        observation['timeout'] = True
        return observation
    used = _children_cpu() - before
    if budget is not None:
        observation['cpu_seconds'] = round(used, 3)
        if used > budget:
            observation['too_slow'] = True
    try:
        result = marshal.loads(process.stdout)
    except (EOFError, ValueError, TypeError):
        tail = process.stderr.decode('utf-8', 'replace')[-300:]
        observation.update({'results': [], 'crash': f'engine process failed (exit {process.returncode}): {tail}'})
        return observation
    observation.update(_plain(result))
    return observation
