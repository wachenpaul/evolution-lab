from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from evolution_lab.api import create_app
from evolution_lab.archive import ActivityArchive, ActivityDraft, ActivityKind
from evolution_lab.control import ControlLedger
from evolution_lab.evaluation import Split
from evolution_lab.experience import Finding, Tool, ToolMetadata, mine_experience


ORIGIN = 'http://127.0.0.1:8765'
TOKEN = 'local-experience-test-operator-token'


class ArchivedExperienceTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        directory = Path(work.name)
        self.archive = ActivityArchive(directory)
        self.ledger = ControlLedger(directory / 'control.db')
        self.ledger.create('run', manifest={'fixture': True}, token_limit=1,
                           step_limit=1, max_jobs=1, wall_seconds=10)

    def trace(self, job, split, *, approved=False, incomplete=False):
        for step in (1, 2):
            event = ActivityDraft('run', ActivityKind.TOOL_RESULT, job_id=job, turn_id='turn',
                                  step=step, split=split)
            metadata = None if incomplete and step == 2 else ToolMetadata(
                Tool.READ_FILE, 2.5, subject_sha256='1' * 64)
            self.archive.append(event, payload=b'raw-private-working-transcript', experience=metadata)
        self.archive.append(ActivityDraft('run', ActivityKind.JOB_FINISHED, job_id=job, split=split))
        if approved:
            self.archive.approve_training('run', job)

    def test_only_complete_approved_training_becomes_a_cited_opportunity(self):
        self.trace('private-holdout', Split.LOCKED_HOLDOUT)
        self.trace('unreleased', Split.TRAIN)
        self.trace('approved', Split.TRAIN, approved=True)
        self.trace('incomplete', Split.TRAIN, approved=True, incomplete=True)
        traces = self.archive.approved_traces('run')
        self.assertEqual(len(traces), 1)
        result = mine_experience(traces)[0]
        self.assertEqual(result.kind, Finding.REPEATED_READ)
        self.assertEqual(result.observed_seconds, 5)
        self.assertEqual(result.sources[0].events, (1, 2))
        self.assertNotIn('private-holdout', str(traces))

    def test_api_exposes_actionable_finding_and_does_not_send_raw_trace(self):
        self.trace('approved', Split.TRAIN, approved=True)
        client = TestClient(create_app(self.ledger, token=TOKEN, activity_archive=self.archive), base_url=ORIGIN)
        route = '/api/v1/runs/run/experience'
        self.assertEqual(client.get(route).status_code, 401)
        shown = client.get(route, headers={'Authorization': f'Bearer {TOKEN}'})
        row = shown.json()['items'][0]
        self.assertEqual(row['kind'], 'repeated_read')
        self.assertEqual(row['sources'][0]['events'], [1, 2])
        self.assertNotIn('raw-private-working-transcript', shown.text)


if __name__ == '__main__':
    unittest.main()
