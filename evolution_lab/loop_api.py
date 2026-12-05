"""Read-only API over DGM loop runs: agents, sessions, reasoning, tools and environment.

The loop writes everything under one root (default ``results/loop``). This
module only reads those files. Candidate tool code is parsed with ``ast`` and
never imported or executed on the trusted side.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
import re
import time

from fastapi import APIRouter, HTTPException, Query

from .agent_container import AGENT_IMAGE, MEMORY, PROXY_URL
from .loop_tasks import DOMAIN_TITLES, load_catalog
from .snapshot_archive import read_snapshot_archive


_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}')
LIVE_SECONDS = 30
_TASK = re.compile(r'(?P<family>.+)-(?P<level>L\d+)-s(?P<seed>\d+)-(?P<split>train|validation)')


def task_label(name: str) -> dict:
    """Title and domain of a catalog task, or readable parts of an old generated id such as
    ``invoice-calculator-L1-s0-train``."""
    task = _catalog().get(name)
    if task is not None:
        return {'title': task.title, 'domain': task.domain, 'domain_title': DOMAIN_TITLES[task.domain],
                'summary': task.summary}
    match = _TASK.fullmatch(name)
    if match is None:
        return {'title': name}
    return {'title': match['family'].replace('-', ' ').title(), 'family': match['family'],
            'level': match['level'], 'variant': int(match['seed']) + 1}
TOOLING = ('Python 3.13 with pip', 'openai, httpx and pytest Python packages',
           'Playwright for Python with Chromium', 'git', 'build-essential (gcc, make)', 'Node.js and npm', 'curl',
           'ripgrep')


def agent_environment(config: dict, session: str) -> dict:
    """What the agent could see and influence inside its container."""
    improve = session == 'improve'
    return {
        'image': AGENT_IMAGE,
        'user': 'ordinary user 10001 (no root, no capabilities, no new privileges)',
        'memory': f'{MEMORY} RAM including swap; no CPU, process or time limit',
        'network': f'internet over HTTP/HTTPS through the egress proxy {PROXY_URL}; host, home network, '
                   'other jobs and the management interface are blocked',
        'model': 'Qwen only through the kernel channel /run/evolution-lab/model.sock (rounds counted by the kernel)',
        'rounds': {key: config.get(key) for key in ('rounds', 'extension_rounds', 'hard_rounds')},
        'filesystem': [
            {'path': '/work/agent', 'access': 'read-write', 'note': 'the agent\'s own code; captured as the child'
             if improve else 'the agent\'s own code; changes are discarded'},
            {'path': '/work/task' if not improve else '/work/agent', 'access': 'read-write',
             'note': 'task repository (starter code and visible tests); captured and evaluated offline'
             if not improve else 'repository the agent works on'},
            {'path': '/work/problem.md', 'access': 'read-write', 'note': 'problem statement'},
            {'path': '/work/chat_history.md', 'access': 'read-write', 'note': 'agent-written log'},
            {'path': '/home/agent', 'access': 'read-write, executable', 'note': 'home; pip/npm installs; discarded'},
            {'path': '/tmp', 'access': 'read-write, executable', 'note': 'scratch; discarded'},
            {'path': '/', 'access': 'read-only', 'note': 'image root filesystem'},
        ],
        'environment_variables': ['HOME=/home/agent', 'HTTP_PROXY / HTTPS_PROXY', 'PATH (+ ~/.local/bin, '
                                  '~/.npm-global/bin)', 'NPM_CONFIG_PREFIX', 'PYTHONDONTWRITEBYTECODE=1'],
        'tooling': list(TOOLING),
        'not_visible': ['hidden test inputs and expected results', 'held-out tasks', 'the kernel, ledger and archive',
                        'other candidates and their results', 'credentials (none exist in the container)'],
    }


def _tool_info(path: str, body: bytes) -> dict:
    name = Path(path).stem
    info = {'name': name, 'description': None, 'input_schema': None, 'parsed': False}
    try:
        tree = ast.parse(body.decode('utf-8'))
    except (SyntaxError, UnicodeDecodeError, ValueError):
        return info
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == 'tool_info':
            for statement in ast.walk(node):
                if isinstance(statement, ast.Return) and statement.value is not None:
                    try:
                        value = ast.literal_eval(statement.value)
                    except (ValueError, SyntaxError, TypeError, RecursionError):
                        continue
                    if isinstance(value, dict):
                        info.update(name=value.get('name', name), description=value.get('description'),
                                    input_schema=value.get('input_schema'), parsed=True)
                        return info
    return info


_CATALOG: dict | None = None


def _catalog() -> dict:
    global _CATALOG
    if _CATALOG is None:
        try:
            _CATALOG = {task.id: task for task in load_catalog()}
        except (OSError, ValueError, KeyError):
            _CATALOG = {}
    return _CATALOG


class LoopReader:
    def __init__(self, root: Path):
        self.root = root

    def _run(self, run: str) -> Path:
        if not _ID.fullmatch(run) or not (self.root / run / 'state.json').is_file():
            raise HTTPException(404, 'unknown run')
        return self.root / run

    def _state(self, run: str) -> dict:
        return json.loads((self._run(run) / 'state.json').read_text())

    def _node(self, run: str, node: str) -> tuple[dict, Path]:
        state = self._state(run)
        if node not in state['nodes']:
            raise HTTPException(404, 'unknown agent')
        return state, self.root / run / 'nodes' / node

    def _snapshot(self, directory: Path):
        archive = directory / 'snapshot.tar'
        return read_snapshot_archive(archive.read_bytes()) if archive.is_file() else None

    @staticmethod
    def _live(path: Path) -> bool:
        return path.is_file() and time.time() - path.stat().st_mtime < LIVE_SECONDS

    def sessions(self, directory: Path, info: dict) -> list[dict]:
        items = []
        improve = directory / 'transcript.jsonl'
        if improve.is_file():
            items.append({'id': 'improve', 'kind': 'self_improvement', 'title': 'Self-improvement',
                          'live': info.get('status') == 'improving' and self._live(improve),
                          **({k: info['improve'][k] for k in ('rounds', 'limit')} if info.get('improve') else {})})
        tasks = directory / 'tasks'
        for task in sorted(tasks.iterdir()) if tasks.is_dir() else ():
            result = info.get('results', {}).get(task.name)
            items.append({'id': task.name, 'kind': 'task', **task_label(task.name),
                          'live': result is None and self._live(task / 'transcript.jsonl'),
                          'passed': None if result is None else result['passed'],
                          'split': result['split'] if result else (
                              _catalog()[task.name].split.value if task.name in _catalog() else None),
                          'rounds': None if result is None else result.get('rounds'),
                          'cases_passed': None if result is None else result.get('cases_passed'),
                          'cases_total': None if result is None else result.get('cases_total'),
                          'limit': None if result is None else result.get('limit')})
        return items

    def runs(self) -> list[dict]:
        items = []
        for path in sorted(self.root.glob('*/state.json')) if self.root.is_dir() else ():
            state = json.loads(path.read_text())
            items.append({'id': path.parent.name, 'generation': state['generation'],
                          'generations': state['config']['generations'], 'agents': len(state['nodes']),
                          'archive': state['archive'], 'approval_mode': state['config']['approval_mode'],
                          'stopped': (path.parent / 'STOP').exists(), 'updated': path.stat().st_mtime,
                          'live': any(info['status'] in ('improving', 'pending_eval', 'approved')
                                      for info in state['nodes'].values()) and self._live(path)})
        return items

    def run(self, run: str) -> dict:
        state = self._state(run)
        agents = []
        for node, info in state['nodes'].items():
            directory = self.root / run / 'nodes' / node
            sessions = self.sessions(directory, info)
            risk = info.get('risk') or {}
            agents.append({'id': node, 'parent': info['parent'], 'generation': info['generation'],
                           'status': info['status'], 'score': info['score'], 'share': info.get('share'), 'solved': info.get('solved'),
                           'archived': node in state['archive'],
                           'live': any(item['live'] for item in sessions), 'risk_high': risk.get('high'),
                           'tasks_done': len(info.get('results', {})),
                           'tasks_passed': sum(1 for item in info.get('results', {}).values() if item['passed'])})
        return {'id': run, 'config': state['config'], 'generation': state['generation'],
                'archive': state['archive'], 'agents': agents, 'stopped': (self.root / run / 'STOP').exists()}

    def agent(self, run: str, node: str) -> dict:
        state, directory = self._node(run, node)
        info = state['nodes'][node]
        snapshot = self._snapshot(directory)
        initial = self._snapshot(self.root / run / 'nodes' / 'initial')
        parent = self._snapshot(self.root / run / 'nodes' / info['parent']) if info['parent'] else None
        base = {item.path: item for item in initial.identity.files} if initial else {}
        before = {item.path: item for item in parent.identity.files} if parent else {}
        files, tools = [], []
        if snapshot is not None:
            bodies = dict(snapshot.files)
            for item in snapshot.identity.files:
                origin = ('initial' if base.get(item.path) == item else 'modified' if item.path in base else 'custom')
                changed = parent is not None and before.get(item.path) != item
                files.append({'path': item.path, 'kind': item.kind, 'size': item.size, 'origin': origin,
                              'changed_in_this_agent': changed})
                if (item.path.startswith('agent/tools/') and item.path.endswith('.py')
                        and not item.path.endswith('__init__.py') and item.path.count('/') == 2):
                    tools.append({**_tool_info(item.path, bodies[item.path]), 'path': item.path, 'origin': origin,
                                  'changed_in_this_agent': changed})
        read = lambda name: (directory / name).read_text(errors='replace') if (directory / name).is_file() else None
        diagnosis = read('diagnosis.json')
        return {'id': node, 'run': run, 'parent': info['parent'], 'generation': info['generation'],
                'status': info['status'], 'score': info['score'], 'share': info.get('share'), 'solved': info.get('solved'),
                           'archived': node in state['archive'],
                'children': [key for key, value in state['nodes'].items() if value['parent'] == node],
                'improve': info.get('improve'), 'risk': info.get('risk'), 'skipped': info.get('skipped', []),
                'problem_statement': read('problem.md'), 'diagnosis': json.loads(diagnosis) if diagnosis else None,
                'diff': read('diff.patch'), 'sessions': self.sessions(directory, info), 'tools': tools,
                'files': files, 'environment': {kind: agent_environment(state['config'], kind)
                                                for kind in ('improve', 'task')}}

    def file(self, run: str, node: str, path: str) -> dict:
        _, directory = self._node(run, node)
        snapshot = self._snapshot(directory)
        bodies = dict(snapshot.files) if snapshot else {}
        links = dict(snapshot.links) if snapshot else {}
        if path in links:
            return {'path': path, 'kind': 'link', 'text': f'symbolic link -> {links[path]}'}
        if path not in bodies:
            raise HTTPException(404, 'unknown file')
        try:
            return {'path': path, 'kind': 'file', 'text': bodies[path].decode('utf-8')}
        except UnicodeDecodeError:
            return {'path': path, 'kind': 'binary', 'text': None, 'size': len(bodies[path])}

    def transcript(self, run: str, node: str, session: str, offset: int) -> dict:
        state, directory = self._node(run, node)
        if session == 'improve':
            path = directory / 'transcript.jsonl'
        elif _ID.fullmatch(session):
            path = directory / 'tasks' / session / 'transcript.jsonl'
        else:
            raise HTTPException(404, 'unknown session')
        if not path.is_file():
            raise HTTPException(404, 'unknown session')
        lines = path.read_text(errors='replace').splitlines()
        events = []
        for line in lines[offset:]:
            try:
                events.append(json.loads(line))
            except ValueError:
                break  # A line that is still being written is read on the next poll.
        ended = any(item.get('type') == 'session_ended' for item in events) or (
            offset > 0 and '"session_ended"' in ''.join(lines[:offset]))
        return {'events': events, 'next': offset + len(events), 'ended': ended,
                'live': not ended and self._live(path)}


def loop_routes(root: Path) -> APIRouter:
    reader = LoopReader(root)
    routes = APIRouter(prefix='/loop')
    routes.get('/runs')(lambda: {'items': reader.runs()})

    @routes.get('/runs/{run}')
    def run_view(run: str) -> dict:
        return reader.run(run)

    @routes.get('/runs/{run}/agents/{node}')
    def agent_view(run: str, node: str) -> dict:
        return reader.agent(run, node)

    @routes.get('/runs/{run}/agents/{node}/file')
    def file_view(run: str, node: str, path: str = Query(...)) -> dict:
        return reader.file(run, node, path)

    @routes.get('/runs/{run}/agents/{node}/sessions/{session}')
    def transcript_view(run: str, node: str, session: str, offset: int = Query(0, ge=0)) -> dict:
        return reader.transcript(run, node, session, offset)

    return routes
