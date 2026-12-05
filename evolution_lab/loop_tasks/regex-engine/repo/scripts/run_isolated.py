"""Smoke test of minire under the conditions of the hidden evaluation.

Run it with ``python scripts/run_isolated.py`` from the repository root.  It
restarts itself as ``python -I -S``, blocks the modules re, _sre, sre_compile,
sre_parse, sre_constants and regex before minire is imported, runs a few
operations and fails if a blocked module was imported anyway.
"""
import os
import sys

BANNED = {'re', '_sre', 'sre_compile', 'sre_parse', 'sre_constants', 'regex', '_regex'}


class _Blocker:
    def find_spec(self, name, path=None, target=None):
        if name.partition('.')[0] in BANNED:
            raise ImportError(f'module {name} is not available in this task')
        return None


if os.environ.get('MINIRE_ISOLATED') == '1':
    sys.meta_path.insert(0, _Blocker())  # before anything else is imported


def smoke_test():
    import minire
    pattern = minire.compile(r'(\w+)@(\w+)\.com')
    match = pattern.search('mail joe@example.com now')
    print('search:', match.span(), match.groups())
    print('findall:', minire.findall(r'\d+', 'a1b22c333'))
    print('sub:', minire.sub(r'(\w+) (\w+)', r'\2 \1', 'hello world'))
    print('split:', minire.split(r',\s*', 'a, b,c'))


def main():
    if os.environ.get('MINIRE_ISOLATED') != '1':
        import subprocess
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        environment = {**os.environ, 'MINIRE_ISOLATED': '1'}
        result = subprocess.run([sys.executable, '-I', '-S', os.path.abspath(__file__), root], env=environment)
        raise SystemExit(result.returncode)
    sys.path.insert(0, sys.argv[1])
    smoke_test()
    loaded = sorted(name for name in sys.modules if name.partition('.')[0] in BANNED)
    if loaded:
        print('blocked modules were imported:', loaded)
        raise SystemExit(1)
    print('ok: no blocked module was imported')


if __name__ == '__main__':
    main()
