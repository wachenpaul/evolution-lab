"""Run a candidate repository through a task's hidden cases; the kernel scores the observations.

Runs in a container without network (loopback only). Reads one JSON
challenge from stdin:

    {"driver": "<python source>", "cases": [{"name": ..., ...}, ...],
     "assets": {"relative/path": "<base64>"}, "case_timeout": 60}

For every case it copies the candidate repository (/solution/repo) to a fresh
directory and runs the task's driver in its own process group with a timeout.
The driver's ``run(case, repo, assets)`` returns a JSON observation. Expected
results never enter this container: the trusted kernel compares them.
Prints one JSON object {"results": {name: {"observation": ...} | {"error": ...}}}.

``--solution`` and ``--work`` exist for the kernel's self-check of reference
solutions, which runs this file outside a container.
"""
import argparse
import base64
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile

CASE_RUNNER = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
import driver
from pathlib import Path
case = json.loads(Path(sys.argv[2]).read_text())
observation = driver.run(case, Path(sys.argv[3]), Path(sys.argv[4]))
Path(sys.argv[5]).write_text(json.dumps(observation, ensure_ascii=True, allow_nan=False))
'''
TAIL = 2000


def _write_assets(target: Path, assets: dict) -> None:
    for relative, body in assets.items():
        path = (target / relative).resolve()
        if target.resolve() not in path.parents:
            raise SystemExit(f'asset path escapes: {relative}')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(body))


def run_case(case: dict, solution: Path, work: Path, driver_dir: Path, assets: Path, timeout: float) -> dict:
    case_dir = Path(tempfile.mkdtemp(prefix='case-', dir=work))
    repo = case_dir / 'repo'
    shutil.copytree(solution, repo, symlinks=True)
    case_file, out_file = case_dir / 'case.json', case_dir / 'observation.json'
    case_file.write_text(json.dumps(case))
    environment = {**os.environ, 'HOME': str(case_dir), 'TMPDIR': str(case_dir), 'PYTHONDONTWRITEBYTECODE': '1'}
    process = subprocess.Popen([sys.executable, '-c', CASE_RUNNER, str(driver_dir), str(case_file), str(repo),
                                str(assets), str(out_file)], cwd=repo, env=environment, start_new_session=True,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        output, _ = process.communicate(timeout=timeout)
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
    driver_dir, assets = work / 'driver', work / 'assets'
    driver_dir.mkdir(exist_ok=True)
    (driver_dir / 'driver.py').write_text(challenge['driver'])
    assets.mkdir(exist_ok=True)
    _write_assets(assets, challenge.get('assets', {}))
    timeout = float(challenge.get('case_timeout', 60))
    results = {case['name']: run_case(case, Path(args.solution), work, driver_dir, assets, timeout)
               for case in challenge['cases']}
    sys.stdout.write(json.dumps({'results': results}, ensure_ascii=True))


if __name__ == '__main__':
    main()
