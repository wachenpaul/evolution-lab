"""Browser broker and model sessions against real headless Chromium.

Set EVOLUTION_LAB_CHROMIUM to a headless Chromium executable, or install
Playwright's chromium-headless-shell. The tests skip when neither is found.
"""

import glob
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import time
import unittest

from evolution_lab.agent_fixture_job import AgentFixtureJob, execute_agent_fixture_job
from evolution_lab.archive import ActivityArchive, ActivityKind
from evolution_lab.benchmarks import CaseRequest, Difficulty, Family, generate_case
from evolution_lab.browser_agent import BROWSER_TOOLS, evaluate_browser_fixture
from evolution_lab.browser_broker import FIXTURE_URL, ChromiumLauncher
from evolution_lab.browser_fixture import BrowserFixture
from evolution_lab.control import ControlLedger
from evolution_lab.evaluation import Split, Verdict
from evolution_lab.fixture_agent import AgentBudget, AgentOutcome
from evolution_lab.local_provider import InferenceResult, MessageRole, ProviderStatus
from evolution_lab.provider_protocol import ChatResponse, FinishReason, TokenUsage, ToolCall
from evolution_lab.run_manifest import AdmissionBudget, RunManifest


MODEL = 'browser-model'
_DGM = 'a565fd2d1dca504ef5104a7cc0f3bdc4ab9b4fd2'


def find_chromium() -> Path | None:
    configured = os.environ.get('EVOLUTION_LAB_CHROMIUM')
    if configured:
        return Path(configured)
    roots = [os.environ.get('PLAYWRIGHT_BROWSERS_PATH'), os.path.expanduser('~/.cache/ms-playwright')]
    for root in filter(None, roots):
        found = sorted(glob.glob(f'{root}/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell'))
        if found:
            return Path(found[-1])
    return None


CHROMIUM = find_chromium()


def live_group_members(group: int) -> list[int]:
    """Processes of a group that still run; unreaped zombies hold no resources."""
    members = []
    for entry in os.listdir('/proc'):
        if entry.isdigit():
            try:
                stat = Path(f'/proc/{entry}/stat').read_text()
            except OSError:
                continue
            fields = stat.rsplit(')', 1)[1].split()
            if int(fields[2]) == group and fields[0] != 'Z':
                members.append(int(entry))
    return members


def reply(*, calls=(), content='', usage=TokenUsage(6, 4, 10)):
    reason = FinishReason.TOOL_CALLS if calls else FinishReason.STOP
    return InferenceResult(ProviderStatus.COMPLETED, 1, ChatResponse(content, '', '', calls, reason, usage, MODEL, 'id'))


class PageReadingModel:
    """A scripted model that only uses the public task and page observations."""

    def __init__(self, plan, *, after_each=None):
        self.plan = list(plan)
        self.requests = []
        self.pending = []
        self.calls = 0
        self.after_each = after_each

    def page(self, request):
        message = request.messages[-1]
        data = json.loads(message.content)
        return data['page']

    def complete(self, request, *, deadline, cancellation):
        self.requests.append(request)
        if self.after_each is not None:
            self.after_each(len(self.requests))
        if not self.pending and self.plan:
            action, value = self.plan.pop(0)
            elements = self.page(request)['elements']
            words = action.replace('_', ' ')
            field = next(item for item in elements if item['tag'] in ('input', 'select') and words in item['label'].lower())
            button = next(item for item in elements if item['tag'] == 'button' and words in item['label'].lower())
            kind = 'browser_select' if field['tag'] == 'select' else 'browser_fill'
            text = str(value).lower() if type(value) is bool else str(value)
            self.pending = [(kind, {'index': field['index'], 'value': text}), ('browser_click', {'index': button['index']})]
        if self.pending:
            name, arguments = self.pending.pop(0)
            self.calls += 1
            return reply(calls=(ToolCall(f'call-{self.calls}', name, json.dumps(arguments)),))
        return reply(content='Done.')


class BrowserLimitTests(unittest.TestCase):
    def test_observation_and_actions_are_unlimited_by_default_and_optional_caps_hold(self):
        from unittest.mock import patch
        import evolution_lab.browser_agent as agent
        import evolution_lab.browser_broker as broker
        self.assertIsNone(broker.MAX_ELEMENTS)
        self.assertIsNone(broker.MAX_VALUE)
        self.assertNotIn('maximum', BROWSER_TOOLS[1].parameters['properties']['index'])
        self.assertTrue(broker.valid_action_arguments(10_000, 'x' * 100_000))
        self.assertFalse(broker.valid_action_arguments(-1, 'x'))
        self.assertFalse(broker.valid_action_arguments(True, 'x'))
        page = {'title': 't', 'text': 'y' * 100_000, 'elements': [{'index': i} for i in range(1000)]}
        self.assertEqual(json.loads(agent._encode(True, page))['page'], page)
        with patch.object(broker, 'MAX_ELEMENTS', 200), patch.object(broker, 'MAX_VALUE', 512):
            self.assertFalse(broker.valid_action_arguments(200, 'x'))
            self.assertFalse(broker.valid_action_arguments(0, 'x' * 513))
        with patch.object(agent, 'MAX_OBSERVATION_BYTES', 16 * 1024):
            self.assertLessEqual(len(agent._encode(True, page)), 16 * 1024)


@unittest.skipIf(CHROMIUM is None, 'headless Chromium is not installed')
class BrowserBrokerTests(unittest.TestCase):
    def setUp(self):
        self.launcher = ChromiumLauncher(CHROMIUM)
        self.case = generate_case(CaseRequest(Family.ISSUE_TRIAGE, Difficulty.L2, 42, Split.TRAIN))
        self.budget = AgentBudget(max_turns=12, max_tool_calls=10, reported_token_limit=4000,
                                  completion_limit=128, wall_seconds=60)

    def test_model_solves_the_task_through_real_browser_actions(self):
        model = PageReadingModel(self.case._reference)
        result = evaluate_browser_fixture(self.case, model, model=MODEL, budget=self.budget, launcher=self.launcher)
        self.assertEqual(result.outcome, AgentOutcome.EVALUATED)
        self.assertEqual(result.evaluation.verdict, Verdict.PASS)
        self.assertEqual(result.tool_calls, 2 * len(self.case._reference))
        first = model.requests[0]
        self.assertEqual([tool.name for tool in first.tools], [tool.name for tool in BROWSER_TOOLS])
        self.assertNotIn(self.case.trusted_case.case_id, str(first))
        self.assertEqual(first.messages[-1].role, MessageRole.USER)

    def test_claims_without_actions_fail_independent_verification(self):
        result = evaluate_browser_fixture(self.case, PageReadingModel(()), model=MODEL, budget=self.budget,
                                          launcher=self.launcher)
        self.assertEqual(result.evaluation.verdict, Verdict.FAIL)

    def test_out_of_contract_arguments_end_the_session(self):
        for arguments in ({'index': '0', 'value': 'x'}, {'index': 0}, {'index': 0, 'value': 'x', 'script': 'x'},
                          {'index': -1, 'value': 'x'}):
            with self.subTest(arguments=arguments):
                call = ToolCall('bad', 'browser_fill', json.dumps(arguments))

                class Model:
                    def complete(self, request, *, deadline, cancellation):
                        return reply(calls=(call,))

                result = evaluate_browser_fixture(self.case, Model(), model=MODEL, budget=self.budget,
                                                  launcher=self.launcher)
                self.assertEqual(result.outcome, AgentOutcome.PROTOCOL_ERROR)

    def test_page_cannot_reach_any_other_origin(self):
        fixture = BrowserFixture(self.case)
        with self.launcher.open(fixture, deadline=time.monotonic() + 30) as browser:
            self.assertEqual(browser.fixture_requests, 1)
            for url in ('http://127.0.0.1:8765/api/v1/health', 'https://example.com/', 'file:///etc/hostname'):
                browser._evaluate(f'location.href = {json.dumps(url)}')
                browser._settle()
            self.assertGreaterEqual(browser.blocked_requests, 2)
            href = browser._evaluate('location.href')
            self.assertNotIn('example.com', href)
            self.assertNotIn('127.0.0.1', href)
            browser._evaluate(f'location.href = {json.dumps(FIXTURE_URL)}')
            browser._settle()
            page = browser.observe()
            self.assertIn('Issue triage', page['title'])

    def test_session_processes_end_with_the_session(self):
        fixture = BrowserFixture(self.case)
        browser = self.launcher.open(fixture, deadline=time.monotonic() + 30)
        pid = browser._pid
        profile = browser._profile
        self.assertTrue(live_group_members(pid))
        browser.close()
        self.assertEqual(live_group_members(pid), [])
        self.assertFalse(Path(profile).exists())

    def test_cancellation_stops_the_session_without_a_verdict(self):
        cancel = Event()
        model = PageReadingModel(self.case._reference, after_each=lambda count: count == 2 and cancel.set())
        result = evaluate_browser_fixture(self.case, model, model=MODEL, budget=self.budget, launcher=self.launcher,
                                          cancellation=cancel)
        self.assertEqual(result.outcome, AgentOutcome.CANCELLED)
        self.assertIsNone(result.evaluation)


@unittest.skipIf(CHROMIUM is None, 'headless Chromium is not installed')
class BrowserAgentJobTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        work = Path(temporary.name)
        (work / 'activity').mkdir()
        self.ledger = ControlLedger(work / 'ledger.db')
        self.archive = ActivityArchive(work / 'activity')
        self.launcher = ChromiumLauncher(CHROMIUM)
        case = generate_case(CaseRequest(Family.CALENDAR_BOOKING, Difficulty.L1, 21, Split.TRAIN))
        budget = AgentBudget(max_turns=8, max_tool_calls=6, reported_token_limit=4000, completion_limit=128,
                             wall_seconds=60)
        self.job = AgentFixtureJob('browser-calendar', case, MODEL, budget, surface='browser')
        self.approval = '4' * 64
        self.manifest = RunManifest(_DGM, '0' * 64, '0' * 64, '0' * 64, self.job.sha256, '5' * 64, '6' * 64,
                                    case.request.seed, AdmissionBudget(4000, 14, 1, 120))
        run = self.ledger.create('browser', manifest=self.manifest, token_limit=4000, step_limit=14, max_jobs=1,
                                 wall_seconds=120)
        run = self.ledger.preflight('browser', expected_revision=run['revision'], report_ref=self.approval, passed=True)
        self.ledger.command('browser', action='start', command_id='start', actor='test', reason='Start',
                            expected_revision=run['revision'])

    def test_browser_surface_is_part_of_the_job_identity(self):
        actions = AgentFixtureJob(self.job.job_id, self.job.case, MODEL, self.job.budget)
        self.assertNotEqual(actions.sha256, self.job.sha256)
        with self.assertRaises(ValueError):
            AgentFixtureJob('triage', generate_case(CaseRequest(Family.NORMALIZE_TAGS, Difficulty.L1, 1, Split.TRAIN)),
                            MODEL, self.job.budget, surface='browser')

    def test_ledger_job_runs_chromium_and_records_turns_and_tools(self):
        events = []

        class Recorder:
            def record(self, event):
                events.append(event)

        model = PageReadingModel(self.job.case._reference)
        with self.assertRaises(ValueError):
            execute_agent_fixture_job(self.ledger, 'browser', self.manifest, self.job, self.approval, model)
        result = execute_agent_fixture_job(self.ledger, 'browser', self.manifest, self.job, self.approval, model,
                                           archive=self.archive, browser=self.launcher, observer=Recorder())
        self.assertEqual(result.evaluation.verdict, Verdict.PASS)
        job, = self.ledger.jobs('browser')
        self.assertEqual((job['status'], job['tokens_used']), ('COMPLETED', result.reported_tokens))
        self.assertEqual(self.archive.replay('browser')[-1].kind, ActivityKind.JOB_FINISHED)
        self.assertEqual([event.kind for event in events].count('turn'), result.turns)
        tools = [event for event in events if event.kind == 'tool']
        self.assertEqual([event.step for event in tools], list(range(1, result.tool_calls + 1)))
        self.assertTrue(all(event.status == 'accepted' for event in tools))


if __name__ == '__main__':
    unittest.main()
