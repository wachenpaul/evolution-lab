import unittest

from fastapi.testclient import TestClient

from evolution_lab.benchmarks import CaseRequest, Difficulty, Family, generate_case
from evolution_lab.browser_fixture import BrowserFixture, create_browser_fixture_app
from evolution_lab.evaluation import Split, Verdict


ORIGIN = 'http://127.0.0.1:8765'


class BrowserFixtureTests(unittest.TestCase):
    def setUp(self):
        self.case = generate_case(CaseRequest(Family.ISSUE_TRIAGE, Difficulty.L2, 42, Split.LOCKED_HOLDOUT))
        self.fixture = BrowserFixture(self.case)
        self.client = TestClient(create_browser_fixture_app(self.fixture), base_url=ORIGIN)

    def test_page_exposes_public_controls_and_independently_verifies_server_state(self):
        page = self.client.get('/')
        self.assertIn('Issue triage', page.text)
        self.assertNotIn(self.case.trusted_case.case_id, page.text)
        self.assertNotIn('other_issue_status', page.text)
        self.assertEqual(self.fixture.evaluate().verdict, Verdict.FAIL)
        values = dict(self.case.public_task.inputs)
        for action, value in (('claim', values['assignee']), ('prioritize', values['required_priority'])):
            response = self.client.post('/', data={'action': action, 'value': value}, headers={'Origin': ORIGIN})
            self.assertEqual(response.status_code, 200)
        self.assertEqual(self.fixture.evaluate().verdict, Verdict.PASS)

    def test_controls_reject_unlisted_actions_cross_origin_and_large_request(self):
        cases = [
            self.client.post('/', data={'action': 'unlisted', 'value': 'value'}),
            self.client.post('/', data={'action': 'claim', 'value': 'queue-a'},
                             headers={'Origin': 'http://untrusted.invalid'}),
            self.client.post('/', content=b'x' * 17000,
                             headers={'Content-Type': 'application/x-www-form-urlencoded'}),
        ]
        self.assertEqual([case.status_code for case in cases], [422, 403, 413])
        self.assertAlmostEqual(self.fixture.evaluate().score, 1 / 3)
        self.assertEqual(self.client.get('/private').status_code, 404)

    def test_sessions_and_resets_are_independent(self):
        other = BrowserFixture(self.case)
        values = dict(self.case.public_task.inputs)
        for action, value in (('claim', values['assignee']), ('prioritize', values['required_priority'])):
            self.client.post('/', data={'action': action, 'value': value})
        self.assertEqual(self.fixture.evaluate().verdict, Verdict.PASS)
        self.assertEqual(other.evaluate().verdict, Verdict.FAIL)
        self.fixture.reset()
        self.assertEqual(self.fixture.evaluate(), other.evaluate())

    def test_calendar_rejects_noncanonical_values_and_accepts_the_requested_hour(self):
        calendar = generate_case(CaseRequest(Family.CALENDAR_BOOKING, Difficulty.L1, 21, Split.TRAIN))
        fixture = BrowserFixture(calendar)
        client = TestClient(create_browser_fixture_app(fixture), base_url=ORIGIN)
        proposed = dict(calendar.public_task.inputs)['requested_start']
        self.assertEqual(client.post('/', data={'action': 'book_start', 'value': f'{proposed}.5'}).status_code, 422)
        self.assertEqual(client.post('/', data={'action': 'book_start', 'value': proposed}).status_code, 200)
        self.assertEqual(fixture.evaluate().verdict, Verdict.PASS)


if __name__ == '__main__':
    unittest.main()
