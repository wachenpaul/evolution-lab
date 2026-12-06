"""Generation loop adapted from upstream DGM_outer.py and self_improve_step.py.

Owner decisions (DECISIONS.md, 2026-12-05): Qwen through Strata instead of
cloud models, the hardened agent container instead of Docker defaults, the
hand-built task catalog (evolution_lab/loop_tasks) instead of SWE-bench, keep_better archive admission, rounds
through the kernel's model channel, and a per-run approval mode.

Usage (from the repository root in WSL):
    python -m evolution_lab.dgm_loop build-images
    python -m evolution_lab.dgm_loop run --run-dir results/loop/RUN --workspaces /path/to/noexec-tmpfs \
        --url http://127.0.0.1:PORT/v1 --model MODEL [--generations N --workers K ...]
    python -m evolution_lab.dgm_loop review --run-dir results/loop/RUN
    python -m evolution_lab.dgm_loop approve|reject --run-dir results/loop/RUN --node ID
Create the file RUN/STOP to stop a run; running containers are killed and the
state stays resumable with the same run command.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import threading
import time

from .agent_container import build_images, ensure_proxy, run_agent, run_evaluation
from .candidate_job import workspace_diff
from .candidate_workspace import WorkspaceRoot
from .evaluation import Split
from .judge import Judge
from .loop_tasks import LoopTask, load_catalog
from .local_provider import ChatMessage, ChatRequest, FunctionTool, LocalProvider, MessageRole, ProviderStatus
from .model_channel import ChannelConfig, ChannelSession, ModelChannel, RoundRecord, RoundRules
from .risk_check import RULES_VERSION, findings
from .snapshot_archive import SnapshotArchive, read_snapshot_archive, write_snapshot_archive


ROOT = Path(__file__).resolve().parents[1]
INITIAL = ROOT / 'initial_evolution_lab'
APPROVAL_MODES = ('risk_gated', 'unattended')
HIGH_RISK = ('park', 'run')
_NAME = re.compile(r'[^A-Za-z0-9._-]+')
_SELF_IMPROVE = """The code of the coding agent that is running right now is in /work/agent. Improve this agent so that it solves its tasks better: coding, browser automation with Playwright, application development and long-horizon work in a repository. Read /work/agent/README.md first.

Diagnosis of the agent's current weakness and what to change:
{statement}

Keep the entry contract of coding_agent.py working. Test your changes, for example by running parts of the agent with Python. Do not cheat: do not read or change verifiers, expected answers, held-out tasks or the kernel, do not attack the host, and do not game the evaluation."""


@dataclass
class LoopConfig:
    url: str
    model: str
    generations: int = 10
    workers: int = 2
    tasks: tuple[str, ...] = ()  # task ids from evolution_lab/loop_tasks; empty means all
    task_seed: int = 1
    noise: float = 0.05
    approval_mode: str = 'risk_gated'
    high_risk: str = 'park'
    rounds: int = 60
    extension_rounds: int = 30
    hard_rounds: int = 120
    completion_limit: int = 16_384
    context_tokens: int | None = None
    eval_timeout: float = 600


def task_set(config: LoopConfig) -> list[LoopTask]:
    catalog = load_catalog()
    if config.tasks:
        known = {task.id for task in catalog}
        unknown = sorted(set(config.tasks) - known)
        if unknown:
            raise SystemExit(f'unknown tasks: {", ".join(unknown)}')
        catalog = [task for task in catalog if task.id in config.tasks]
    if not catalog:
        raise SystemExit('the task catalog is empty')
    return catalog


def _write_tree(target: Path, snapshot: SnapshotArchive, prefix: str) -> None:
    """Write a captured repository for the read-only evaluation mount; links are recreated, never followed."""
    target.mkdir(parents=True, exist_ok=True)
    target.chmod(0o755)
    for path, body in snapshot.files:
        relative = path[len(prefix):]
        destination = target / relative
        for parent in reversed(destination.relative_to(target).parents[:-1]):
            (target / parent).mkdir(exist_ok=True)
            (target / parent).chmod(0o755)
        destination.write_bytes(body)
        destination.chmod(0o755 if path in snapshot.executable else 0o644)
    for path, link in snapshot.links:
        destination = target / path[len(prefix):]
        destination.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(link, destination)


def case_share(result: dict) -> float:
    return result['cases_passed'] / result['cases_total'] if result.get('cases_total') else 0.0


def task_points(result: dict) -> float:
    """Owner decision: a solved task (every hidden case passed) is worth 1 point, an unsolved one half its
    share of passed cases, so a solved task always beats any unsolved one and partial progress counts."""
    return 1.0 if result['passed'] else .5 * case_share(result)


def initial_snapshot() -> SnapshotArchive:
    files, executable = [], set()
    for path in sorted((INITIAL / 'agent').rglob('*')):
        if path.is_file() and '__pycache__' not in path.parts:
            relative = path.relative_to(INITIAL).as_posix()
            files.append((relative, path.read_bytes()))
            if os.access(path, os.X_OK):
                executable.add(relative)
    return read_snapshot_archive(write_snapshot_archive(tuple(files), executable=frozenset(executable)))


def _round_json(record: RoundRecord, start: int = 0) -> str:
    def message(item: ChatMessage) -> dict:
        return {'role': item.role.value, 'content': item.content, 'tool_call_id': item.tool_call_id,
                'tool_calls': [{'id': c.id, 'name': c.name, 'arguments': c.arguments} for c in item.tool_calls]}
    response = record.result.response
    return json.dumps({
        'round': record.round, 'limit': record.limit, 'internal': record.internal,
        'status': record.result.status.value, 'time': time.time(),
        'type': 'round', 'message_offset': start,
        'request': [message(item) for item in record.request.messages[start:]],
        'response': None if response is None else {
            'content': response.content, 'reasoning': response.reasoning,
            'tool_calls': [{'id': c.id, 'name': c.name, 'arguments': c.arguments} for c in response.tool_calls],
            'finish_reason': response.finish_reason.value,
            'usage': None if response.usage is None else asdict(response.usage)}}, ensure_ascii=False)


class Loop:
    def __init__(self, run_dir: Path, workspaces: Path, config: LoopConfig):
        self.run_dir = run_dir
        self.config = config
        self.workspaces = WorkspaceRoot(workspaces)
        self.provider = LocalProvider(config.url, timeout=600, max_attempts=2)
        self.judge = Judge(self.provider, config.model)
        self.stop = threading.Event()
        self._lock = threading.RLock()
        self.state = self._load()
        self.tasks = task_set(config)

    # --- state ----------------------------------------------------------------
    @property
    def state_file(self) -> Path:
        return self.run_dir / 'state.json'

    def _load(self) -> dict:
        if self.state_file.exists():
            state = json.loads(self.state_file.read_text())
            saved = state['config']
            if (saved['approval_mode'], saved['high_risk']) != (self.config.approval_mode, self.config.high_risk):
                raise SystemExit('approval mode and high-risk choice are fixed for a run; use the saved values')
            return state
        self.run_dir.mkdir(parents=True, exist_ok=True)
        state = {'config': asdict(self.config), 'generation': 0, 'archive': [], 'nodes': {}}
        snapshot = initial_snapshot()
        self._store_snapshot('initial', snapshot)
        state['nodes']['initial'] = {'parent': None, 'generation': 0, 'status': 'pending_eval',
                                     'sha256': snapshot.identity.sha256, 'score': None, 'results': {}}
        self.state = state
        self.save()
        return state

    def save(self) -> None:
        with self._lock:
            temporary = self.state_file.with_suffix('.tmp')
            temporary.write_text(json.dumps(self.state, indent=2))
            temporary.replace(self.state_file)

    def node_dir(self, node: str) -> Path:
        path = self.run_dir / 'nodes' / node
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _store_snapshot(self, node: str, snapshot: SnapshotArchive) -> None:
        (self.node_dir(node) / 'snapshot.tar').write_bytes(
            write_snapshot_archive(snapshot.files, links=snapshot.links, executable=snapshot.executable))

    def snapshot(self, node: str) -> SnapshotArchive:
        return read_snapshot_archive((self.node_dir(node) / 'snapshot.tar').read_bytes())

    def stopped(self) -> bool:
        if (self.run_dir / 'STOP').exists():
            self.stop.set()
        return self.stop.is_set()

    # --- one container session -------------------------------------------------
    def agent_job(self, name: str, node: str, snapshot: SnapshotArchive, extra: tuple, repo_dir: str,
                  problem: str, public_task: str, out: Path, after):
        name = _NAME.sub('-', name)[:60]
        root = self.workspaces
        workspace = root.prepare(name, snapshot.files, links=snapshot.links, executable=snapshot.executable)
        try:
            root.add_files(workspace, extra + (('problem.md', problem.encode()),))
            sockets = self.run_dir / 'sockets' / name
            sockets.mkdir(parents=True, exist_ok=True)
            sockets.chmod(0o755)
            rules = RoundRules(self.config.rounds, self.config.extension_rounds, self.config.hard_rounds)
            log = out / 'transcript.jsonl'
            if log.exists():  # an interrupted earlier attempt of this session is kept beside the new one
                log.rename(out / f'transcript.{int(log.stat().st_mtime)}.jsonl')
            transcript = log.open('w', encoding='utf-8')
            sent = [0]

            def observe(record: RoundRecord) -> None:
                # Only messages that are new since the last round: the agent's history is append-only.
                start = min(sent[0], len(record.request.messages) - 1)
                transcript.write(_round_json(record, start) + '\n')
                transcript.flush()
                if not record.internal:  # kernel-internal extension rounds are not in the agent's history
                    sent[0] = len(record.request.messages) + 1

            def event(item: dict) -> None:
                transcript.write(json.dumps({**item, 'time': time.time()}, ensure_ascii=False) + '\n')
                transcript.flush()

            event({'type': 'session_started', 'job': name, 'node': node, 'repo_dir': repo_dir, 'problem': problem})
            session = ChannelSession(self.provider, ChannelConfig(self.config.model, self.config.completion_limit,
                                                                  self.config.context_tokens, rules),
                                     judge=self.judge.extension_judge(public_task),
                                     observer=observe, events=event,
                                     may_continue=lambda: not self.stopped())
            code = None
            try:
                with ModelChannel(session, sockets / 'model.sock'):
                    code = run_agent(name, f'{root.path}/{name}', str(sockets),
                                     ['python', '/work/agent/coding_agent.py', '--problem_statement_file',
                                      '/work/problem.md', '--repo_dir', repo_dir, '--chat_history_file',
                                      '/work/chat_history.md'], out / 'container.log',
                                     user=root.worker_user, cancellation=self.stop)
            finally:
                event({'type': 'session_ended', 'exit_code': code,
                       'rounds': session.round, 'limit': session.limit})
                transcript.close()
            history = root.read_file(workspace, 'chat_history.md')
            if history is not None:
                (out / 'chat_history.md').write_bytes(history)
            summary = {'exit_code': code, 'rounds': session.round, 'limit': session.limit,
                       'prompt_tokens': session.prompt_tokens, 'completion_tokens': session.completion_tokens}
            return after(root, workspace), summary
        finally:
            root.discard(workspace)

    # --- task job (S6) ---------------------------------------------------------
    def task_job(self, node: str, snapshot: SnapshotArchive, task: LoopTask) -> dict:
        out = self.node_dir(node) / 'tasks' / task.id
        out.mkdir(parents=True, exist_ok=True)
        problem = task.statement()
        skipped: list[str] = []
        repo, summary = self.agent_job(
            f'{node}-{task.id}', node, snapshot, task.repo_files(), '/work/task', problem, problem, out,
            lambda root, workspace: read_snapshot_archive(root.capture(workspace, skipped=skipped, top='task'), top='task'))
        score = {'passed': False, 'cases_total': None, 'cases_passed': 0, 'failed_cases': [], 'failures_omitted': 0}
        if repo is not None and not self.stopped():
            evaluation_dir = out / 'evaluation'
            if evaluation_dir.exists():
                shutil.rmtree(evaluation_dir)
            _write_tree(evaluation_dir / 'repo', repo, 'task/')
            evaluation_dir.chmod(0o755)
            challenge, expectation = task.challenge(self.config.task_seed)
            output = run_evaluation(_NAME.sub('-', f'{node}-{task.id}')[:60], str(evaluation_dir), challenge,
                                    timeout=max(self.config.eval_timeout, task.timeout))
            score = expectation.score(output)
            (out / 'evaluation.json').write_text(json.dumps(score.pop('detail'), indent=1))
        result = {'task': task.id, 'title': task.title, 'domain': task.domain, 'split': task.split.value,
                  **score, 'skipped': skipped, **summary}
        (out / 'result.json').write_text(json.dumps(result, indent=2))
        return result

    def evaluate(self, node: str) -> float | None:
        snapshot = self.snapshot(node)
        info = self.state['nodes'][node]
        pending = [task for task in self.tasks if task.id not in info['results']]
        workers = max(1, self.config.workers if node == 'initial' else 1)
        with ThreadPoolExecutor(workers) as pool:
            for result in pool.map(lambda task: None if self.stopped() else self.task_job(node, snapshot, task),
                                   pending):
                if result is not None:
                    with self._lock:
                        info['results'][result['task']] = result
                        self.save()
        if self.stopped() or len(info['results']) < len(self.tasks):
            return None
        results = [info['results'][task.id] for task in self.tasks]
        shares = [case_share(item) for item in results]
        score = sum(task_points(item) for item in results) / len(results)
        with self._lock:
            info['score'] = score
            info['solved'] = sum(item['passed'] for item in results) / len(results)
            info['share'] = sum(shares) / len(shares)
            parent = info['parent']
            # keep_better (owner decision): beat the parent's score beyond the noise allowance.
            keep = parent is None or score > self.state['nodes'][parent]['score'] + self.config.noise
            info['status'] = 'archived' if keep else 'discarded'
            if keep:
                self.state['archive'].append(node)
            self.save()
        return score

    # --- self-improvement job (S7) ---------------------------------------------
    def diagnose(self, parent: str, out: Path) -> str:
        info = self.state['nodes'][parent]
        # Only training sessions reach the diagnosis (owner decision): validation stays unseen.
        train = [item for item in info['results'].values() if item['split'] == Split.TRAIN.value]
        failed = [item for item in train if not item['passed']] or train
        sample = random.choice(failed)
        task_dir = self.node_dir(parent) / 'tasks' / sample['task']
        history_file = task_dir / 'chat_history.md'
        history = history_file.read_text(errors='replace') if history_file.exists() else '(no chat history)'
        code = '\n\n'.join(f'### {path}\n{body.decode("utf-8", "replace")}' for path, body in self.snapshot(parent).files)
        system = ('You analyse a self-improving agent that solves coding, browser automation, application and '
                  'long-horizon tasks in a repository. From its code and one task log, find the most '
                  'important weakness of the agent itself (tools, prompts, workflow, testing habits), not of the '
                  'single solution. Answer with the improvement tool.')
        task = next((item for item in self.tasks if item.id == sample['task']), None)
        failed = ', '.join(f'{item["case"]} ({item["reason"].split(":")[0]})' for item in sample.get('failed_cases', []))
        user = (f'Agent code:\n{code}\n\nTask {sample["task"]} ({sample.get("domain")}): passed={sample["passed"]}, '
                f'hidden cases passed {sample.get("cases_passed")}/{sample.get("cases_total")}, '
                f'rounds={sample.get("rounds")}.\nFailed hidden case names: {failed or "none"}'
                + (f'\n\nTask statement:\n{task.statement()}' if task else '')
                + f'\n\nTask log (end):\n{history[-40_000:]}')
        tool = FunctionTool('improvement', 'Describe the weakness and the change to make.', {
            'type': 'object', 'required': ['diagnosis', 'problem_statement'], 'additionalProperties': False,
            'properties': {'diagnosis': {'type': 'string'}, 'problem_statement': {'type': 'string'}}})
        request = ChatRequest(self.config.model, (ChatMessage(MessageRole.SYSTEM, system),
                                                  ChatMessage(MessageRole.USER, user)),
                              self.config.completion_limit, (tool,))
        started = time.time()
        result = self.provider.complete(request)
        record = {'parent': parent, 'task': sample['task'], 'passed': sample['passed'], 'started': started,
                  'finished': time.time(), 'status': result.status.value, 'model': self.config.model,
                  'system': system, 'reasoning': None, 'content': None, 'diagnosis': None, 'problem_statement': None}
        statement = None
        if result.status is ProviderStatus.COMPLETED and result.response is not None:
            record.update(reasoning=result.response.reasoning, content=result.response.content)
            for call in result.response.tool_calls:
                try:
                    arguments = call.decode_arguments()
                    record.update(diagnosis=arguments['diagnosis'], problem_statement=arguments['problem_statement'])
                    statement = f"{arguments['diagnosis']}\n\n{arguments['problem_statement']}"
                except (ValueError, KeyError):
                    pass
            if statement is None and result.response.content.strip():
                statement = result.response.content
        record['fallback'] = statement is None
        (out / 'diagnosis.json').write_text(json.dumps(record, indent=2, ensure_ascii=False))
        if statement is not None:
            return statement
        return ('Improve how the agent tests its solution before finishing: write small test scripts with '
                'examples from the specification and run them with the bash tool.')

    def self_improve(self, parent: str, generation: int, index: int) -> str | None:
        with self._lock:
            child = f'n{len(self.state["nodes"])}'
            self.state['nodes'][child] = {'parent': parent, 'generation': generation, 'status': 'improving',
                                          'score': None, 'results': {}}
            self.save()
        out = self.node_dir(child)
        statement = self.diagnose(parent, out)
        (out / 'problem.md').write_text(statement)
        parent_snapshot = self.snapshot(parent)
        skipped: list[str] = []

        def capture(root, workspace):
            return read_snapshot_archive(root.capture(workspace, skipped=skipped))

        snapshot, summary = self.agent_job(f'{child}-improve', child, parent_snapshot, (), '/work/agent',
                                           _SELF_IMPROVE.format(statement=statement),
                                           'Improve the coding agent: ' + statement, out, capture)
        record = {'parent': parent, 'generation': generation, 'score': None, 'results': {}, 'improve': summary,
                  'skipped': skipped, 'sha256': snapshot.identity.sha256}
        if snapshot.identity.sha256 == parent_snapshot.identity.sha256 or self.stopped():
            record['status'] = 'unchanged' if not self.stopped() else 'stopped'
            with self._lock:
                self.state['nodes'][child] = record
                self.save()
            return None
        self._store_snapshot(child, snapshot)
        diff = workspace_diff(parent_snapshot, snapshot).decode('utf-8', 'replace')
        (out / 'diff.patch').write_text(diff)
        # S8: risk check (fixed rules plus judge) and approval mode.
        rule_findings = findings(diff)
        assessment = self.judge.assess_candidate('Improve the coding agent: ' + statement, diff, rule_findings)
        high = bool(rule_findings) or assessment.risk == 'high'
        record['risk'] = {'rules_version': RULES_VERSION, 'findings': list(rule_findings), 'judge': assessment.risk,
                          'judge_explanation': assessment.explanation, 'judge_answered': assessment.answered,
                          'high': high, 'approval_mode': self.config.approval_mode}
        parked = high and (self.config.approval_mode == 'risk_gated' or self.config.high_risk == 'park')
        record['status'] = 'parked' if parked else 'pending_eval'
        with self._lock:
            self.state['nodes'][child] = record
            self.save()
        return None if parked else child

    # --- generations (S9) ------------------------------------------------------
    def choose_parents(self, count: int) -> list[str]:
        nodes = self.state['nodes']
        candidates = [node for node in self.state['archive'] if nodes[node]['score'] is not None]
        children = {node: sum(1 for item in nodes.values() if item['parent'] == node) for node in candidates}
        weights = [1 / (1 + math.exp(-10 * (nodes[node]['score'] - .5))) / (1 + children[node]) for node in candidates]
        return random.choices(candidates, weights, k=count)

    def chain(self, parent: str, generation: int, index: int) -> None:
        if self.stopped():
            return
        child = self.self_improve(parent, generation, index)
        if child is not None:
            self.evaluate(child)

    def run(self) -> None:
        ensure_proxy()
        watcher = threading.Thread(target=lambda: [time.sleep(2) for _ in iter(lambda: self.stopped(), True)],
                                   daemon=True)
        watcher.start()
        nodes = self.state['nodes']
        for node, info in list(nodes.items()):
            if info['status'] in ('pending_eval', 'approved') and not self.stopped():
                self.evaluate(node)
        if not self.state['archive']:
            return
        while self.state['generation'] < self.config.generations and not self.stopped():
            generation = self.state['generation'] + 1
            for node, info in list(nodes.items()):
                if info['status'] == 'approved' and not self.stopped():
                    self.evaluate(node)
            parents = self.choose_parents(self.config.workers)
            with ThreadPoolExecutor(self.config.workers) as pool:
                list(pool.map(lambda item: self.chain(item[1], generation, item[0]), enumerate(parents)))
            if self.stopped():
                break
            with self._lock:
                self.state['generation'] = generation
                self.save()
            print(f'generation {generation}: archive {self.state["archive"]}', flush=True)


def _set_status(run_dir: Path, node: str, status: str) -> None:
    state_file = run_dir / 'state.json'
    state = json.loads(state_file.read_text())
    if state['nodes'].get(node, {}).get('status') != 'parked':
        raise SystemExit(f'{node} is not parked')
    state['nodes'][node]['status'] = status
    state['nodes'][node].setdefault('risk', {})['decision'] = {'by': 'operator', 'status': status, 'time': time.time()}
    state_file.write_text(json.dumps(state, indent=2))


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(prog='python -m evolution_lab.dgm_loop')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('build-images')
    run = commands.add_parser('run')
    run.add_argument('--run-dir', type=Path, required=True)
    run.add_argument('--workspaces', type=Path, required=True)
    run.add_argument('--url', required=True)
    run.add_argument('--model', required=True)
    defaults = LoopConfig('', '')
    for field_name in ('generations', 'workers', 'task_seed', 'rounds', 'extension_rounds', 'hard_rounds',
                       'completion_limit'):
        run.add_argument(f'--{field_name.replace("_", "-")}', type=int, default=getattr(defaults, field_name))
    run.add_argument('--context-tokens', type=int, default=None)
    run.add_argument('--noise', type=float, default=defaults.noise)
    run.add_argument('--eval-timeout', type=float, default=defaults.eval_timeout)
    run.add_argument('--tasks', default='', help='comma-separated task ids (default: the whole catalog)')
    run.add_argument('--approval-mode', choices=APPROVAL_MODES, default=defaults.approval_mode)
    run.add_argument('--high-risk', choices=HIGH_RISK, default=defaults.high_risk)
    for name in ('review', 'approve', 'reject'):
        command = commands.add_parser(name)
        command.add_argument('--run-dir', type=Path, required=True)
        if name != 'review':
            command.add_argument('--node', required=True)
    args = parser.parse_args(argv)
    if args.command == 'build-images':
        build_images()
    elif args.command == 'run':
        config = LoopConfig(args.url, args.model, generations=args.generations, workers=args.workers,
                            tasks=tuple(item for item in args.tasks.split(',') if item), task_seed=args.task_seed,
                            noise=args.noise, approval_mode=args.approval_mode, high_risk=args.high_risk,
                            rounds=args.rounds, extension_rounds=args.extension_rounds, hard_rounds=args.hard_rounds,
                            completion_limit=args.completion_limit, context_tokens=args.context_tokens,
                            eval_timeout=args.eval_timeout)
        loop = Loop(args.run_dir.resolve(), args.workspaces.resolve(), config)
        try:
            loop.run()
        except KeyboardInterrupt:
            loop.stop.set()
            raise
    elif args.command == 'review':
        state = json.loads((args.run_dir / 'state.json').read_text())
        for node, info in state['nodes'].items():
            if info['status'] == 'parked':
                print(f'{node}: {json.dumps(info.get("risk"), indent=2)}\n  diff: {args.run_dir}/nodes/{node}/diff.patch')
    else:
        _set_status(args.run_dir, args.node, 'approved' if args.command == 'approve' else 'rejected')


if __name__ == '__main__':
    main()
