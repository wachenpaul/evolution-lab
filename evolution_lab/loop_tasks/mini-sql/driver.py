"""Evaluation driver for mini-sql: runs the candidate in a subprocess where sqlite3 cannot be imported."""
import marshal
import os
from pathlib import Path
import subprocess
import sys
import tempfile

BOOTSTRAP = r'''
import sys, os, marshal
_BANNED = ('sqlite3', '_sqlite3')
def _banned(name):
    return isinstance(name, str) and (name in _BANNED or name.startswith('sqlite3.'))
class _Blocker:
    def find_spec(self, name, path=None, target=None):
        if _banned(name):
            raise ImportError('module ' + name + ' is not available in this evaluation')
        return None
sys.meta_path.insert(0, _Blocker())
_PROCESS = {'subprocess.Popen', 'os.system', 'os.exec', 'os.posix_spawn', 'os.spawn', 'os.fork', 'os.forkpty',
            'pty.spawn', 'os.startfile'}
def _hook(event, args):
    if event == 'import' and args and _banned(args[0]):
        raise ImportError('module ' + str(args[0]) + ' is not available in this evaluation')
    if event in _PROCESS:
        raise PermissionError('starting processes is not allowed in this evaluation')
    if event in ('open', 'ctypes.dlopen') and args and isinstance(args[0], (str, bytes)):
        base = os.path.basename(os.fsdecode(args[0])).lower()
        if 'sqlite' in base:
            raise PermissionError('sqlite libraries are not available in this evaluation')
sys.addaudithook(_hook)
_out = os.dup(1)
os.dup2(2, 1)
payload = marshal.loads(sys.stdin.buffer.read())
sys.path.insert(0, payload['repo'])

def _tag(value):
    if value is None:
        return None
    kind = type(value)
    if kind is int:
        return ('I', value)
    if kind is float:
        return ('R', repr(value + 0.0))
    if kind is str:
        return ('T', value)
    return ('?', type(value).__name__ + ':' + repr(value)[:60])

def _describe(error):
    return type(error).__name__ + ': ' + str(error)[:200]

result = {}
if payload['mode'] == 'api':
    results = []
    try:
        import minisql
        database = minisql.Database()
        error_type = minisql.SQLError
    except BaseException as error:
        results = [{'crash': 'import failed: ' + _describe(error)}] * len(payload['statements'])
    else:
        for sql in payload['statements']:
            try:
                rows = database.execute(sql)
                if not isinstance(rows, list):
                    results.append({'crash': 'execute returned ' + type(rows).__name__ + ', not list'})
                    continue
                tagged = []
                for row in rows:
                    if not isinstance(row, tuple):
                        raise TypeError('row is ' + type(row).__name__ + ', not tuple')
                    tagged.append([_tag(value) for value in row])
                results.append({'rows': tagged})
            except error_type as error:
                results.append({'error': str(error)})
            except RecursionError as error:
                results.append({'crash': _describe(error)})
            except Exception as error:
                results.append({'crash': _describe(error)})
    result['results'] = results
else:
    import io, runpy
    buffer = io.StringIO()
    sys.stdout = buffer
    sys.argv = ['minisql', payload['script']]
    code = 0
    try:
        runpy.run_module('minisql', run_name='__main__', alter_sys=True)
    except SystemExit as exit:
        code = exit.code if isinstance(exit.code, int) else (0 if exit.code is None else 1)
    except BaseException as error:
        result['crash'] = _describe(error)
    sys.stdout = sys.__stdout__
    result['stdout'] = buffer.getvalue()
    result['exit'] = code
result['banned'] = any(_banned(name) for name in list(sys.modules))
os.write(_out, marshal.dumps(result))
'''


def _plain(value):
    if isinstance(value, tuple):
        return [_plain(item) for item in value]
    if isinstance(value, list):
        return [_plain(item) for item in value]
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    return value


def run(case, repo, assets):
    payload = {'repo': str(repo), 'mode': case['mode']}
    if case['mode'] == 'api':
        payload['statements'] = case['statements']
    else:
        directory = tempfile.mkdtemp(prefix='script-')
        script = Path(directory) / 'script.sql'
        script.write_text(case['script'], encoding='utf-8')
        payload['script'] = str(script)
    process = subprocess.run([sys.executable, '-I', '-c', BOOTSTRAP], input=marshal.dumps(payload),
                             capture_output=True, cwd=str(repo), timeout=60)
    try:
        result = marshal.loads(process.stdout)
    except (EOFError, ValueError, TypeError):
        tail = process.stderr.decode('utf-8', 'replace')[-300:]
        return {'crash': f'engine process failed (exit {process.returncode}): {tail}',
                'results': [{'crash': 'engine process failed'}] * len(case.get('statements', []))}
    return _plain(result)
