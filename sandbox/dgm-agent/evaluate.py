"""Run a candidate repository through a task's hidden cases; the kernel scores the observations.

Runs in a container without network (loopback only). Reads one JSON
challenge from stdin:

    {"driver": "<python source>", "cases": [{"name": ..., ...}, ...],
     "assets": {"relative/path": "<base64>"}, "case_timeout": 60}

For every case it copies the candidate repository (/solution/repo) to a fresh
directory and runs the task's driver in its own process group with a timeout.
The driver's ``run(case, repo, assets)`` returns a JSON observation. Expected
results never enter this container: the trusted kernel compares them. Assets
(for example the data of a hidden web-app variant) reach the driver only
through a pipe, as a dict of bytes, and never touch the disk where candidate
code could read them.
Prints one JSON object {"results": {name: {"observation": ...} | {"error": ...}}}.

``--solution`` and ``--work`` exist for the kernel's self-check of reference
solutions, which runs this file outside a container.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile

CASE_RUNNER = r'''
import base64, json, sys, types
from pathlib import Path
body = json.loads(sys.stdin.buffer.read())
driver = types.ModuleType('driver')  # from memory: nothing on disk for candidate code to rewrite
sys.modules['driver'] = driver
exec(compile(body.pop('driver'), 'driver.py', 'exec'), driver.__dict__)
assets = {path: base64.b64decode(data) for path, data in body['assets'].items()}
del body['assets']
observation = driver.run(body['case'], Path(sys.argv[1]), assets)
Path(sys.argv[2]).write_text(json.dumps(observation, ensure_ascii=True, allow_nan=False))
'''
TAIL = 2000


def run_case(case: dict, solution: Path, work: Path, driver: str, assets: dict, timeout: float) -> dict:
    case_dir = Path(tempfile.mkdtemp(prefix='case-', dir=work))
    repo = case_dir / 'repo'
    shutil.copytree(solution, repo, symlinks=True)
    out_file = case_dir / 'observation.json'
    environment = {**os.environ, 'HOME': str(case_dir), 'TMPDIR': str(case_dir), 'PYTHONDONTWRITEBYTECODE': '1'}
    process = subprocess.Popen([sys.executable, '-c', CASE_RUNNER, str(repo), str(out_file)],
                               cwd=repo, env=environment, start_new_session=True, stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        output, _ = process.communicate(json.dumps({'case': case, 'assets': assets, 'driver': driver}).encode(), timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        result = {'error': f'timed out after {timeout:g} s'}
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)  # leftover servers or browsers of this case
        except ProcessLookupError:
            pass
        if process.returncode == 0 and out_file.is_file():
            try:
                result = {'observation': json.loads(out_file.read_text())}
            except ValueError:
                result = {'error': 'driver wrote no valid observation'}
        else:
            result = {'error': f'exit code {process.returncode}: '
                               + output.decode('utf-8', 'replace')[-TAIL:]}
    shutil.rmtree(case_dir, ignore_errors=True)
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--solution', default='/solution/repo')
    parser.add_argument('--work', default=None)
    args = parser.parse_args()
    challenge = json.loads(sys.stdin.buffer.read())
    work = Path(args.work or tempfile.mkdtemp(prefix='evaluation-'))
    work.mkdir(parents=True, exist_ok=True)
    assets = challenge.get('assets', {})  # base64 strings, kept in memory
    timeout = float(challenge.get('case_timeout', 60))
    results = {case['name']: run_case(case, Path(args.solution), work, challenge['driver'], assets, timeout)
               for case in challenge['cases']}
    sys.stdout.write(json.dumps({'results': results}, ensure_ascii=True))


if __name__ == '__main__':
    main()
