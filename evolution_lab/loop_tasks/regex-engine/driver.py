"""Driver for regex-engine: runs the candidate's minire in an isolated subprocess.

The subprocess starts with ``python -I -S`` and installs an import blocker for
re, _sre, sre_compile, sre_parse and sre_constants before any candidate code
runs.  Case data goes in and observations come out as marshal data over pipes.
"""
import marshal
import subprocess
import sys

BOOTSTRAP = r'''
import sys
import marshal
BANNED = {'re', '_sre', 'sre_compile', 'sre_parse', 'sre_constants', 'regex', '_regex'}
PRELOADED = sorted(name for name in sys.modules if name.partition('.')[0] in BANNED)


class _Blocker:
    def find_spec(self, name, path=None, target=None):
        if name.partition('.')[0] in BANNED:
            raise ImportError('module %s is not available in this task' % name)
        return None

    def find_module(self, name, path=None):
        return self.find_spec(name)


sys.meta_path.insert(0, _Blocker())
import _imp
_create_builtin = _imp.create_builtin


def _guarded_create_builtin(spec):
    if spec.name.partition('.')[0] in BANNED:
        raise ImportError('module %s is not available in this task' % spec.name)
    return _create_builtin(spec)


_imp.create_builtin = _guarded_create_builtin
FLAG_BITS = {'I': 2, 'M': 8, 'S': 16}

# -- shared observation encoding (the driver bootstrap has a byte-identical copy) -----------------
def flags_value(names):
    value = 0
    for name in names:
        value |= FLAG_BITS[name]
    return value


def encode_match(match, groups):
    if match is None:
        return None
    return ['M', list(match.span()), [list(match.span(index)) for index in range(1, groups + 1)],
            match.group(), list(match.groups()), list(match.groups('~'))]


def encode_value(value):
    if isinstance(value, tuple):
        return [encode_value(item) for item in value]
    if isinstance(value, list):
        return [encode_value(item) for item in value]
    return value


CALLABLES = {
    'upper': lambda m: m.group().upper(),
    'span': lambda m: '[%d:%d]' % m.span(),
    'groups': lambda m: '|'.join('-' if g is None else g for g in m.groups()),
}


def run_op(module, pattern, op):
    """Execute one operation with module ``module`` (re or minire) and encode the outcome."""
    kind = op['op']
    try:
        if kind == 'search' or kind == 'match' or kind == 'fullmatch':
            method = getattr(pattern, kind)
            args = [op['s']] + ([op['pos']] if 'pos' in op else []) + ([op['endpos']] if 'endpos' in op else [])
            return encode_match(method(*args), pattern.groups)
        if kind == 'findall':
            args = [op['s']] + ([op['pos']] if 'pos' in op else []) + ([op['endpos']] if 'endpos' in op else [])
            return encode_value(pattern.findall(*args))
        if kind == 'finditer':
            args = [op['s']] + ([op['pos']] if 'pos' in op else []) + ([op['endpos']] if 'endpos' in op else [])
            return [encode_match(match, pattern.groups) for match in pattern.finditer(*args)]
        if kind == 'sub':
            repl = CALLABLES[op['call']] if 'call' in op else op['repl']
            return pattern.sub(repl, op['s'], op.get('count', 0))
        if kind == 'subn':
            repl = CALLABLES[op['call']] if 'call' in op else op['repl']
            return list(pattern.subn(repl, op['s'], op.get('count', 0)))
        if kind == 'split':
            return pattern.split(op['s'], op.get('maxsplit', 0))
        if kind == 'expand':
            match = pattern.search(op['s'])
            return None if match is None else match.expand(op['repl'])
        if kind == 'group-index':
            match = pattern.search(op['s'])
            return None if match is None else encode_value(match.group(*op['args']))
        if kind == 'module':
            function = getattr(module, op['fn'])
            flags = flags_value(op.get('flags', ''))
            if op['fn'] in ('search', 'match', 'fullmatch'):
                return encode_match(function(op['p'], op['s'], flags), module.compile(op['p'], flags).groups)
            if op['fn'] == 'findall':
                return encode_value(function(op['p'], op['s'], flags))
            if op['fn'] == 'sub':
                return function(op['p'], op['repl'], op['s'], count=op.get('count', 0), flags=flags)
            if op['fn'] == 'split':
                return function(op['p'], op['s'], maxsplit=op.get('maxsplit', 0), flags=flags)
        return ['BADOP']
    except module.error:
        return ['ERR', 'error']
    except Exception as exc:  # noqa: BLE001 - the type name is the observation
        return ['ERR', type(exc).__name__]
# -- end of shared encoding -----------------------------------------------------------------------


def _sanitize(value, depth=0):
    if depth > 20:
        return ['TYPE', 'deep']
    if value is None or type(value) in (bool, int, str):
        return value
    if type(value) in (list, tuple):
        return [_sanitize(item, depth + 1) for item in value]
    return ['TYPE', type(value).__name__]


def _main():
    data = marshal.loads(sys.stdin.buffer.read())
    out = sys.stdout.buffer
    sys.stdout = sys.stderr
    sys.path.insert(0, data['repo'])
    result = {'preloaded': PRELOADED}
    try:
        import minire
    except BaseException as exc:
        result['import_error'] = '%s: %s' % (type(exc).__name__, str(exc)[:200])
    else:
        case = data['case']
        try:
            pattern = minire.compile(case['pattern'], flags_value(case['flags']))
        except BaseException as exc:
            try:
                is_error = isinstance(exc, minire.error)
            except BaseException:
                is_error = False
            result['outcome'] = ['ERR', 'error' if is_error else type(exc).__name__]
        else:
            outcome = []
            for op in case['ops']:
                try:
                    outcome.append(_sanitize(run_op(minire, pattern, op)))
                except BaseException as exc:
                    outcome.append(['ERR', 'harness:' + type(exc).__name__])
            result['outcome'] = outcome
    result['banned'] = sorted(name for name in sys.modules if name.partition('.')[0] in BANNED)
    out.write(marshal.dumps(result))
    out.flush()


_main()
'''


def run(case, repo, assets):
    payload = marshal.dumps({'case': case, 'repo': str(repo)})
    process = subprocess.run([sys.executable, '-I', '-S', '-c', BOOTSTRAP], input=payload, cwd=str(repo),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        result = marshal.loads(process.stdout)
    except (EOFError, ValueError, TypeError):
        return {'crash': 'exit code %d: %s' % (process.returncode,
                                                process.stderr.decode('utf-8', 'replace')[-500:])}
    if not isinstance(result, dict):
        return {'crash': 'malformed output'}
    return result
