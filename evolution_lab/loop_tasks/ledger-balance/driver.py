"""Driver for ledger-balance: writes the case's journal files and calls the candidate's plainledger."""
import datetime
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def _write_books(case):
    root = Path(tempfile.mkdtemp(prefix='books-')) / 'books'
    for relative, text in case['files'].items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding='utf-8')
    return root


def _date(text):
    return datetime.date.fromisoformat(text) if text else None


def _text(value):
    return value if type(value) is str else ['TYPE', type(value).__name__]


def _report(ledger, journal, op):
    begin, end = _date(op.get('begin')), _date(op.get('end'))
    accounts = tuple(op.get('accounts', ()))
    if op['report'] == 'balance':
        return _text(ledger.balance_report(journal, op.get('depth'), op.get('empty', False), accounts, begin, end))
    return _text(ledger.register_report(journal, accounts, begin, end))


def _api(case, root):
    import plainledger
    error_type = getattr(plainledger, 'LedgerError', None)
    try:
        journal = plainledger.load(str(root / case['main']))
    except Exception as exc:  # noqa: BLE001 - the exception is the observation
        name = 'LedgerError' if error_type is not None and isinstance(exc, error_type) else type(exc).__name__
        return {'load': ['ERR', name, str(exc)[:500]], 'results': []}
    results = []
    for op in case['ops']:
        try:
            results.append(['OK', _report(plainledger, journal, op)])
        except Exception as exc:  # noqa: BLE001
            results.append(['ERR', type(exc).__name__, str(exc)[:200]])
    return {'load': ['OK'], 'results': results}


def run(case, repo, assets):
    sys.path.insert(0, str(repo))
    root = _write_books(case)
    try:
        observation = _api(case, root)
    except BaseException as exc:  # noqa: BLE001 - e.g. the package cannot be imported
        return {'import_error': f'{type(exc).__name__}: {exc}'[:300]}
    if 'cli' in case:
        try:
            process = subprocess.run([sys.executable, '-m', 'plainledger', '-f', str(root / case['main']), *case['cli']],
                                     cwd=str(repo), capture_output=True, text=True, timeout=30,
                                     env={**os.environ, 'PYTHONPATH': str(repo)})
            observation['cli'] = [process.returncode, process.stdout, process.stderr]
        except subprocess.TimeoutExpired:
            observation['cli'] = ['TIMEOUT', '', '']
    return observation
