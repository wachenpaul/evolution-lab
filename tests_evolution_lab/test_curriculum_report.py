from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fastapi.testclient import TestClient

from evolution_lab.__main__ import main
from evolution_lab.api import create_app
from evolution_lab.archive import ActivityArchive
from evolution_lab.control import ControlLedger


class CurriculumReportTests(unittest.TestCase):
    def test_reference_run_reopens_independent_frontier_and_anchor_counts(self):
        token = 'local-test-curriculum-operator-token'
        with TemporaryDirectory() as work, redirect_stdout(StringIO()):
            db = Path(work) / 'ledger.db'
            self.assertEqual(main(['run-fixtures', '--db', str(db), '--archive-dir', work,
                                   'reference-run', '--confirm']), 0)
            app = create_app(ControlLedger(db), token=token, activity_archive=ActivityArchive(Path(work)))
            client = TestClient(app, base_url='http://127.0.0.1:8765')
            path = '/api/v1/runs/reference-run/curriculum'
            self.assertEqual(client.get(path).status_code, 401)
            response = client.get(path, headers={'Authorization': f'Bearer {token}'})
            self.assertEqual(response.status_code, 200)
            record = response.json()
            self.assertRegex(record['source_sha256'], r'^[0-9a-f]{64}$')
            report = record['report']
            self.assertEqual(report['eligible_cases'], 45)
            self.assertEqual(report['minimum_fresh_cases'], 8)
            self.assertEqual(len(report['frontiers']), 15)
            row = report['frontiers'][0]
            self.assertEqual((row['capability'], row['difficulty']), ('calendar-booking', 1))
            self.assertEqual(row['assessment']['action'], 'collect_more')
            self.assertEqual(row['assessment']['anchor_passes'], 1)
            self.assertEqual(row['assessment']['passes'], 2)
            self.assertNotIn('calendar-booking-v1-L1-train-7', response.text)


if __name__ == '__main__':
    unittest.main()
