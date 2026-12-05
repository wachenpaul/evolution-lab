from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from evolution_lab.__main__ import main
from evolution_lab.benchmarks import CaseRequest, Difficulty, Family, build_suite
from evolution_lab.control import ControlLedger
from evolution_lab.curriculum import BenchmarkDraft, FactoryDecision, FactoryValidation
from evolution_lab.evaluation import Split
from evolution_lab.factory_store import FactoryStore
from evolution_lab.suite_publication import build_approved_training_suite, load_approved_training_suite


class SuitePublicationTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.factory = FactoryStore(self.root / 'factory.db')
        self.plan = (CaseRequest(Family.NORMALIZE_TAGS, Difficulty.L1, 7, Split.TRAIN),)
        self.selected = build_suite(self.plan)
        self.draft = BenchmarkDraft('normalize-tags', 1, 'draft-author', self.selected.sha256)
        self.factory.submit(self.draft, expected_revision=0)

    def approve(self):
        self.factory.record_validation(FactoryValidation(self.draft.sha256, 'validator', '1' * 64, '2' * 64, '3' * 64,
                                                        True, 2, 2, True), expected_revision=1)
        self.factory.decide(FactoryDecision(self.draft.sha256, 'manual-reviewer', '3' * 64, True), expected_revision=2)

    def test_quarantined_or_mismatched_family_cannot_enter_the_training_suite(self):
        with self.assertRaises(ValueError):
            build_approved_training_suite(self.factory, self.plan)
        self.approve()
        for request in (CaseRequest(Family.NORMALIZE_TAGS, Difficulty.L1, 8, Split.TRAIN),
                        CaseRequest(Family.NORMALIZE_TAGS, Difficulty.L1, 7, Split.LOCKED_HOLDOUT)):
            with self.subTest(request=request), self.assertRaises(ValueError):
                build_approved_training_suite(self.factory, (request,))

    def test_approved_plan_round_trips_and_rejects_an_edited_publication(self):
        self.approve()
        output = self.root / 'training-suite.json'
        with redirect_stdout(StringIO()) as text:
            self.assertEqual(main(['publish-training-suite', '--factory-db', str(self.root / 'factory.db'),
                                   '--case', 'normalize-tags', '1', '7', '--output', str(output)]), 0)
        receipt = json.loads(text.getvalue())
        restored = load_approved_training_suite(self.factory, output, receipt['publication_sha256'])
        self.assertEqual(restored.suite.sha256, self.selected.sha256)
        self.assertEqual(restored.suite.training_tasks, self.selected.training_tasks)
        before = output.read_text()
        self.assertNotIn('draft-author', before)
        self.assertNotIn('manual-reviewer', before)
        output.write_text(before.replace('"seed":7', '"seed":8'))
        with self.assertRaises(ValueError):
            load_approved_training_suite(self.factory, output, receipt['publication_sha256'])

    def test_managed_run_prepares_only_the_approved_suite_and_waits_for_start(self):
        self.approve()
        publication = build_approved_training_suite(self.factory, self.plan)
        path = self.root / 'approved.json'
        publication.write(path)
        db = self.root / 'ledger.db'
        with patch.dict(os.environ, {'EVOLUTION_LAB_CONTROL_TOKEN': 'local-test-published-suite-token'}), patch('uvicorn.run'):
            self.assertEqual(main(['serve', '--db', str(db), '--factory-db', str(self.root / 'factory.db'),
                                   '--reference-run', 'approved-reference', '--confirm-fixtures',
                                   '--training-suite', str(path), '--training-suite-sha256', publication.sha256]), 0)
        ledger = ControlLedger(db)
        run = ledger.view('approved-reference')
        self.assertEqual((run['state'], run['manifest']['suite_sha256'], run['manifest']['job_count']),
                         ('READY', self.selected.sha256, 1))
        self.assertEqual(run['manifest']['publication_sha256'], publication.sha256)
        self.assertEqual(ledger.jobs('approved-reference'), [])


if __name__ == '__main__':
    unittest.main()
