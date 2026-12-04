import threading
import unittest

from evolution_lab.benchmarks import CaseRequest, Difficulty, Family, generate_case
from evolution_lab.evaluation import Split, Verdict
from evolution_lab.fixture_agent import AgentBudget, AgentOutcome, evaluate_fixture
from evolution_lab.local_provider import InferenceResult, MessageRole, ProviderStatus
from evolution_lab.provider_protocol import ChatResponse, FinishReason, TokenUsage, ToolCall


MODEL = 'synthetic-model'


def reply(*, calls=(), content=None, usage=TokenUsage(6, 4, 10), finish=None):
    reason = finish or (FinishReason.TOOL_CALLS if calls else FinishReason.STOP)
    return InferenceResult(ProviderStatus.COMPLETED, 1, ChatResponse(
        content or '', '', '', calls, reason, usage, MODEL, 'request-id',
    ))


class FixtureModel:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.requests = []

    def complete(self, request, *, deadline, cancellation):
        self.requests.append(request)
        return next(self.responses)


class FixtureAgentTests(unittest.TestCase):
    def setUp(self):
        self.case = generate_case(CaseRequest(Family.ISSUE_TRIAGE, Difficulty.L1, 7, Split.LOCKED_HOLDOUT))
        self.assignee = dict(self.case.public_task.inputs)['assignee']
        self.budget = AgentBudget(max_turns=3, max_tool_calls=2, reported_token_limit=100,
                                  completion_limit=32, wall_seconds=2)

    def evaluate(self, provider, **opts):
        return evaluate_fixture(self.case, provider, model=MODEL, budget=self.budget, **opts)

    def test_completes_through_allowlisted_tool_and_independent_verification(self):
        action = ToolCall('claim-1', 'claim', '{"value":"' + self.assignee + '"}')
        provider = FixtureModel(reply(calls=(action,)), reply(content='Completed.'))
        result = self.evaluate(provider)
        self.assertEqual((result.outcome, result.evaluation.verdict), (AgentOutcome.EVALUATED, Verdict.PASS))
        self.assertEqual((result.turns, result.tool_calls, result.reported_tokens), (2, 1, 20))
        first, second = provider.requests
        self.assertEqual([tool.name for tool in first.tools], ['claim'])
        self.assertNotIn(self.case.trusted_case.case_id, str(first))
        self.assertNotIn('other_issue_status', str(first))
        self.assertEqual([item.role for item in second.messages],
                         [MessageRole.SYSTEM, MessageRole.USER, MessageRole.ASSISTANT, MessageRole.TOOL])
        self.assertEqual(second.messages[-1].tool_call_id, action.id)

    def test_candidate_claim_cannot_replace_the_verifier(self):
        provider = FixtureModel(reply(content='I completed the task successfully.'))
        result = self.evaluate(provider)
        self.assertEqual(result.evaluation.verdict, Verdict.FAIL)
        self.assertEqual(result.evaluation.score, .5)

    def test_invalid_args_are_reported_without_private_details(self):
        provider = FixtureModel(reply(calls=(ToolCall('claim-1', 'claim', '{"value":true}'),)), reply())
        result = self.evaluate(provider)
        self.assertEqual(result.evaluation.verdict, Verdict.FAIL)
        self.assertEqual(provider.requests[1].messages[-1].content, '{"accepted":false}')

    def test_unknown_tool_duplicate_call_and_missing_usage_fail_closed(self):
        valid = ToolCall('used', 'claim', '{"value":"' + self.assignee + '"}')
        examples = (
            (FixtureModel(reply(calls=(ToolCall('used', 'undeclared', '{"value":"queue-a"}'),))), AgentOutcome.PROTOCOL_ERROR),
            (FixtureModel(reply(calls=(valid,)), reply(calls=(valid,))), AgentOutcome.PROTOCOL_ERROR),
            (FixtureModel(reply(calls=(valid,), usage=None)), AgentOutcome.USAGE_UNAVAILABLE),
        )
        for provider, expected in examples:
            with self.subTest(expected=expected):
                result = self.evaluate(provider)
                self.assertEqual(result.outcome, expected)
                self.assertIsNone(result.evaluation)

    def test_cancellation_and_budget_overrun_do_not_release_results(self):
        cancel = threading.Event()
        cancel.set()
        offline = FixtureModel()
        self.assertEqual(self.evaluate(offline, cancellation=cancel).outcome, AgentOutcome.CANCELLED)
        self.assertEqual(offline.requests, [])
        provider = FixtureModel(reply(usage=TokenUsage(91, 10, 101)))
        result = self.evaluate(provider)
        self.assertEqual((result.outcome, result.reported_tokens), (AgentOutcome.BUDGET_EXHAUSTED, 101))
        self.assertIsNone(result.evaluation)


if __name__ == '__main__':
    unittest.main()
