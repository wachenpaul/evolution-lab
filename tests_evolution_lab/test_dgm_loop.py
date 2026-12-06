"""One generation of the DGM loop end to end, with containers and the model replaced by fakes.

The real workspace root, snapshot capture, archive, scoring and keep_better rule run; the agent
container writes files the way an agent would, and the evaluation runs the trusted runner locally.
"""

from functools import partial
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from evolution_lab import dgm_loop
from evolution_lab.candidate_workspace import REQUIRED_FLAGS, FilesystemEvidence, WorkspaceRoot
from evolution_lab.judge import Judge
from evolution_lab.local_provider import InferenceResult, ProviderStatus
from evolution_lab.loop_tasks import RUNNER, load_catalog
from evolution_lab.provider_protocol import ChatResponse, FinishReason, ToolCall

TASKS = ('regex-engine', 'ledger-balance')


class FakeModel:
    """Answers the diagnosis and the risk judge with their tools."""

    def __init__(self):
        self.requests = []

    def complete(self, request, **_):
        self.requests.append(request)
        tool = request.tools[0].name
        arguments = ({'diagnosis': 'The agent does not test.', 'problem_statement': 'Add a test habit.'}
                     if tool == 'improvement' else {'risk': 'low', 'explanation': 'ordinary change'})
        response = ChatResponse('', '', '', (ToolCall('call-1', tool, json.dumps(arguments)),),
                                FinishReason.TOOL_CALLS, None, 'fake', None)
        return InferenceResult(ProviderStatus.COMPLETED, 1, response=response)


def fake_agent(catalog, name, workspace, sockets, argv, log, *, user, cancellation):
    """Solve a task with its reference overlay, or improve the agent by one harmless line."""
    root = Path(workspace)
    if (root / 'task').is_dir():
        task = catalog[name.split('-', 1)[1]]
        for relative, body in task.overlay('reference'):
            target = root / 'task' / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
    else:
        with open(root / 'agent' / 'coding_agent.py', 'a') as agent:
            agent.write('\n# test your changes\n')
    (root / 'chat_history.md').write_text('synthetic chat history\n')
    Path(log).write_text('')
    return 0


def local_evaluation(job, solution_dir, challenge, *, timeout):
    with TemporaryDirectory() as work:
        result = subprocess.run([sys.executable, str(RUNNER), '--solution', f'{solution_dir}/repo', '--work', work],
                                input=challenge, capture_output=True, timeout=timeout)
    return result.stdout if result.returncode == 0 else None


@unittest.skipUnless(hasattr(os, 'O_PATH'), 'candidate workspaces require Linux')
class LoopGenerationTests(unittest.TestCase):
    def test_one_generation_captures_scores_and_archives(self):
        catalog = {task.id: task for task in load_catalog()}
        with TemporaryDirectory() as temporary:
            workspaces = Path(temporary) / 'workspaces'
            workspaces.mkdir(mode=0o700)
            run_dir = Path(temporary) / 'run'
            evidence = FilesystemEvidence(flags=REQUIRED_FLAGS, total_bytes=1 << 30)
            with patch.object(dgm_loop, 'ensure_proxy'), \
                    patch.object(dgm_loop, 'run_agent', partial(fake_agent, catalog)), \
                    patch.object(dgm_loop, 'run_evaluation', local_evaluation), \
                    patch.object(dgm_loop, 'WorkspaceRoot', partial(WorkspaceRoot, filesystem=lambda fd: evidence)):
                config = dgm_loop.LoopConfig('http://127.0.0.1:9/v1', 'fake', generations=1, workers=1, tasks=TASKS)
                loop = dgm_loop.Loop(run_dir, workspaces, config)
                model = FakeModel()
                loop.provider, loop.judge = model, Judge(model, 'fake')
                loop.run()
            state = json.loads((run_dir / 'state.json').read_text())
            self.assertEqual(state['generation'], 1)
            initial, child = state['nodes']['initial'], state['nodes']['n1']
            self.assertEqual(initial['status'], 'archived')
            self.assertEqual(sorted(initial['results']), sorted(TASKS))
            for result in initial['results'].values():
                self.assertTrue(result['passed'], result)
                self.assertGreater(result['cases_total'], 0)
                self.assertEqual(result['exit_code'], 0)
            self.assertEqual(initial['score'], 1.0)
            self.assertEqual(child['parent'], 'initial')
            self.assertEqual(child['risk']['judge'], 'low')
            self.assertTrue(child['risk']['judge_answered'])
            self.assertEqual(child['status'], 'discarded')  # a perfect parent cannot be beaten
            self.assertEqual(child['score'], 1.0)
            self.assertIn('# test your changes', (run_dir / 'nodes' / 'n1' / 'diff.patch').read_text())
            self.assertEqual(state['archive'], ['initial'])
            self.assertEqual([path.name for path in workspaces.iterdir()], [])
            transcript = (run_dir / 'nodes' / 'initial' / 'tasks' / 'regex-engine' / 'transcript.jsonl')
            events = [json.loads(line)['type'] for line in transcript.read_text().splitlines()]
            self.assertEqual(events, ['session_started', 'session_ended'])
            self.assertEqual({request.tools[0].name for request in model.requests}, {'improvement', 'verdict'})


if __name__ == '__main__':
    unittest.main()
