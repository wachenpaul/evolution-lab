"""Hand-built task catalog for the DGM loop (owner decision 2026-12-05).

Each task is a directory below this package::

    task.json        id, title, domain, split, summary, case_timeout, timeout
    statement.md     public task text; the agent sees it with a common footer
    repo/            starter repository, copied to /work/task (public)
    check.py         trusted: build(rng) -> (cases, expected, assets); optional compare()
    driver.py        sent into the evaluation container; run(case, repo, assets) -> observation
    reference/       trusted overlay on repo/ that solves every hidden case
    mutants/NAME/    trusted overlays of plausible wrong solutions; each must fail

Hidden parts (check.py, reference/, mutants/) never enter an agent workspace.
Expected results stay on the trusted side: the evaluation container returns
observations, and ``score`` compares them here.

Self-check of the catalog (runs our own reference code, never candidates)::

    python -m evolution_lab.loop_tasks check [TASK ...]
"""

from __future__ import annotations

import argparse
import base64
from dataclasses import dataclass
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
from typing import Any

from ..evaluation import Split

ROOT = Path(__file__).resolve().parent
RUNNER = ROOT.parents[1] / 'sandbox' / 'dgm-agent' / 'evaluate.py'
DOMAINS = ('coding', 'browser', 'app', 'long_horizon')
DOMAIN_TITLES = {'coding': 'Coding', 'browser': 'Browser use', 'app': 'Application development',
                 'long_horizon': 'Long-horizon'}
FAILURES_KEPT = 50
FOOTER = """

## Working rules

- Your repository is `{repo}`. Change any file in it; the evaluation copies the whole directory.
- The visible tests in `tests/` show the interface. Run them with `python -m pytest -q` from the repository.
- The hidden evaluation runs many more cases, including edge cases and randomized inputs, offline: no internet,
  only Python 3.13 with its standard library, pytest and Playwright with Chromium. Vendor anything else into the
  repository.
- The task counts as solved only if every hidden case passes. Test far beyond the visible examples.
"""


class CatalogError(ValueError):
    pass


@dataclass(frozen=True)
class LoopTask:
    id: str
    title: str
    domain: str
    split: Split
    summary: str
    directory: Path
    case_timeout: float = 60
    timeout: float = 900

    def statement(self, repo: str = '/work/task') -> str:
        return (self.directory / 'statement.md').read_text() + FOOTER.format(repo=repo)

    def repo_files(self, prefix: str = 'task/') -> tuple[tuple[str, bytes], ...]:
        return _tree(self.directory / 'repo', prefix)

    def overlay(self, variant: str) -> tuple[tuple[str, bytes], ...]:
        """Starter repository with a trusted overlay (``reference`` or ``mutants/NAME``) applied."""
        files = dict(self.repo_files(''))
        if variant != 'starter':
            files.update(_tree(self.directory / variant, ''))
        return tuple(sorted(files.items()))

    def mutants(self) -> list[str]:
        directory = self.directory / 'mutants'
        return sorted(f'mutants/{item.name}' for item in directory.iterdir() if item.is_dir()) if directory.is_dir() else []

    def _check(self):
        spec = importlib.util.spec_from_file_location(f'evolution_lab_task_{self.id.replace("-", "_")}',
                                                      self.directory / 'check.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def seed(self, run_seed: int) -> int:
        return int(hashlib.sha256(f'{run_seed}:{self.id}'.encode()).hexdigest()[:12], 16)

    def challenge(self, run_seed: int) -> tuple[bytes, 'Expectation']:
        check = self._check()
        cases, expected, assets = check.build(random.Random(self.seed(run_seed)))
        names = [case['name'] for case in cases]
        if len(set(names)) != len(names) or set(expected) != set(names):
            raise CatalogError(f'{self.id}: case names must be unique and match the expected results')
        body = {'driver': (self.directory / 'driver.py').read_text(), 'cases': cases,
                'assets': {path: base64.b64encode(data).decode('ascii') for path, data in assets.items()},
                'case_timeout': self.case_timeout}
        return (json.dumps(body, ensure_ascii=True).encode() + b'\n',
                Expectation(cases, expected, getattr(check, 'compare', None)))


@dataclass(frozen=True)
class Expectation:
    cases: list
    expected: dict
    compare: Any = None

    def score(self, output: bytes | None) -> dict:
        """Trusted comparison of the container's observations with the expected results."""
        try:
            results = json.loads(output)['results'] if output else {}
        except (ValueError, KeyError, TypeError):
            results = {}
        failures = []
        for case in self.cases:
            name = case['name']
            result = results.get(name) if isinstance(results, dict) else None
            if not isinstance(result, dict) or ('observation' not in result and 'error' not in result):
                failures.append((name, 'no result'))
                continue
            if 'error' in result:
                failures.append((name, 'crashed or timed out'))
                continue
            try:
                reason = (self.compare(case, result['observation'], self.expected[name]) if self.compare
                          else (None if result['observation'] == self.expected[name] else 'wrong result'))
            except Exception as error:  # a malformed observation is a failed case, never a kernel error
                reason = f'unreadable observation ({type(error).__name__})'
            if reason is not None:
                failures.append((name, str(reason)[:300]))
        total = len(self.cases)
        return {'passed': total > 0 and not failures, 'cases_total': total, 'cases_passed': total - len(failures),
                'failed_cases': [{'case': name, 'reason': reason} for name, reason in failures[:FAILURES_KEPT]],
                'failures_omitted': max(0, len(failures) - FAILURES_KEPT),
                'detail': {name: result for name, result in results.items()}
                if isinstance(results, dict) else {}}


def _tree(directory: Path, prefix: str) -> tuple[tuple[str, bytes], ...]:
    if not directory.is_dir():
        return ()
    return tuple(sorted((prefix + path.relative_to(directory).as_posix(), path.read_bytes())
                        for path in directory.rglob('*')
                        if path.is_file() and '__pycache__' not in path.parts and '.pytest_cache' not in path.parts))


def load_catalog(root: Path = ROOT) -> list[LoopTask]:
    tasks = []
    for path in sorted(root.glob('*/task.json')):
        data = json.loads(path.read_text())
        task = LoopTask(data['id'], data['title'], data['domain'], Split(data['split']), data['summary'],
                        path.parent, float(data.get('case_timeout', 60)), float(data.get('timeout', 900)))
        if task.id != path.parent.name or task.domain not in DOMAINS or task.split not in (Split.TRAIN,
                                                                                              Split.VALIDATION):
            raise CatalogError(f'{path}: invalid id, domain or split')
        tasks.append(task)
    return tasks


def run_local(task: LoopTask, files: tuple[tuple[str, bytes], ...], run_seed: int) -> dict:
    """Run trusted reference or mutant code through the evaluation runner outside a container."""
    challenge, expectation = task.challenge(run_seed)
    with tempfile.TemporaryDirectory(prefix='loop-task-') as temporary:
        repo = Path(temporary) / 'repo'
        for relative, body in files:
            target = repo / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
        environment = {**os.environ, 'PLAYWRIGHT_BROWSERS_PATH': os.environ.get('PLAYWRIGHT_BROWSERS_PATH',
                                                                                 '/opt/pw-browsers')}
        result = subprocess.run([sys.executable, str(RUNNER), '--solution', str(repo), '--work',
                                 str(Path(temporary) / 'work')], input=challenge, capture_output=True,
                                env=environment, timeout=task.timeout)
        return expectation.score(result.stdout if result.returncode == 0 else None)


def self_check(task: LoopTask, run_seed: int = 1) -> dict:
    """Reference passes every case; starter and every mutant fail at least one."""
    report = {'task': task.id, 'problems': []}
    reference = run_local(task, task.overlay('reference'), run_seed)
    report['reference'] = f'{reference["cases_passed"]}/{reference["cases_total"]}'
    if not reference['passed']:
        report['problems'].append(f'reference fails: {reference["failed_cases"][:5]}')
    for variant in ['starter', *task.mutants()]:
        result = run_local(task, task.overlay(variant), run_seed)
        report[variant] = f'{result["cases_passed"]}/{result["cases_total"]}'
        if result['passed']:
            report['problems'].append(f'{variant} passes every case')
    return report


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(prog='python -m evolution_lab.loop_tasks')
    commands = parser.add_subparsers(dest='command', required=True)
    check = commands.add_parser('check')
    check.add_argument('tasks', nargs='*')
    check.add_argument('--seed', type=int, default=1)
    commands.add_parser('list')
    args = parser.parse_args(argv)
    catalog = load_catalog()
    if args.command == 'list':
        for task in catalog:
            print(f'{task.id:32} {task.domain:13} {task.split.value:10} {task.title}')
        return
    failed = False
    for task in catalog:
        if args.tasks and task.id not in args.tasks:
            continue
        report = self_check(task, args.seed)
        failed |= bool(report['problems'])
        print(json.dumps(report), flush=True)
    raise SystemExit(1 if failed else 0)


if __name__ == '__main__':
    main()
