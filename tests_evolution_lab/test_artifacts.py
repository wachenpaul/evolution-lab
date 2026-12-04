import io
from pathlib import Path
import sqlite3
import tarfile
import tempfile
import unittest

from fastapi.testclient import TestClient

from evolution_lab.api import create_app
from evolution_lab.archive import ActivityArchive, ActivityDraft, ActivityKind
from evolution_lab.artifacts import ArtifactInfo, ArtifactKind
from evolution_lab.control import ControlLedger
from evolution_lab.evaluation import Split


TOKEN = 'local-artifacts-test-operator-token'
ORIGIN = 'http://127.0.0.1:8765'
AUTH = {'Authorization': f'Bearer {TOKEN}'}


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name)
        self.archive = ActivityArchive(self.directory)
        self.ledger = ControlLedger(self.directory / 'control.db')
        for run in ('run', 'unrelated'):
            self.ledger.create(run, manifest={'fixture': True}, token_limit=1, step_limit=1,
                               max_jobs=1, wall_seconds=10)
        self.client = TestClient(create_app(self.ledger, token=TOKEN, activity_archive=self.archive),
                                 base_url=ORIGIN)

    def post(self, name, kind, contents, *, split=None, run='run'):
        job_id = f'job-{split.value}' if split else None
        info = ArtifactInfo(name, kind)
        return self.archive.append(ActivityDraft(run, ActivityKind.ARTIFACT, job_id=job_id, split=split),
                                   payload=contents, artifact=info)

    def test_operator_download_and_inert_preview_are_scoped_to_the_published_run(self):
        body = b'<script>throw new Error("never execute")</script>'
        self.post('test-report.txt', ArtifactKind.TEXT, body)
        self.post('other-report.txt', ArtifactKind.TEXT, b'unrelated', run='unrelated')
        route = '/api/v1/runs/run/artifacts'
        self.assertEqual(self.client.get(route).status_code, 401)
        records = self.client.get(route, headers=AUTH).json()['items']
        self.assertEqual([row['name'] for row in records], ['test-report.txt'])
        self.assertEqual(records[0]['size'], len(body))

        payload = self.client.get(f'{route}/{records[0]["id"]}', headers=AUTH)
        self.assertEqual(payload.content, body)
        self.assertEqual(payload.headers['content-type'], 'application/octet-stream')
        self.assertEqual(payload.headers['content-disposition'], 'attachment; filename="test-report.txt"')
        self.assertEqual(payload.headers['x-content-type-options'], 'nosniff')
        preview = self.client.get(f'{route}/1?preview=true', headers=AUTH)
        self.assertEqual(preview.content, body)
        self.assertTrue(preview.headers['content-type'].startswith('text/plain'))
        self.assertIn('sandbox', preview.headers['content-security-policy'])

    def test_held_artifacts_and_untyped_blobs_stay_out_of_operator_projection(self):
        private = self.post('sealed.txt', ArtifactKind.TEXT, b'holdout evidence', split=Split.LOCKED_HOLDOUT)
        self.archive.append(ActivityDraft('run', ActivityKind.ARTIFACT), payload=b'unpublished content')
        self.post('training.txt', ArtifactKind.TEXT, b'training evidence', split=Split.TRAIN)
        records = self.archive.artifacts('run')
        self.assertEqual([(item.id, item.info.name) for item in records], [(2, 'training.txt')])
        self.assertNotEqual(records[0].id, private.sequence)
        response = self.client.get('/api/v1/runs/run/artifacts/1', headers=AUTH)
        self.assertEqual(response.status_code, 404)
        no_token = TestClient(create_app(self.ledger, activity_archive=self.archive), base_url=ORIGIN)
        self.assertEqual(no_token.get('/api/v1/runs/run/artifacts').status_code, 403)

    def test_refuses_paths_html_and_invalid_snapshot_and_keeps_quota_unchanged(self):
        for name, kind, value in [
            ('../report.txt', ArtifactKind.TEXT, b'report'),
            ('report.html', ArtifactKind.TEXT, b'html'),
            ('bad.tar', ArtifactKind.SNAPSHOT, b'invalid tar'),
            ('fake.png', ArtifactKind.PNG, b'invalid png'),
            ('broken.txt', ArtifactKind.TEXT, b'\xff'),
        ]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.post(name, kind, value)
        self.assertEqual(self.archive.usage().events, 0)
        self.assertEqual(self.archive.usage().blob_bytes, 0)

    def test_migrates_activity_archive_and_downloads_a_verified_snapshot(self):
        self.archive.append(ActivityDraft('run', ActivityKind.RUN_STARTED))
        with sqlite3.connect(self.directory / ActivityArchive.DATABASE) as db:
            db.execute('DROP TABLE artifacts')
            db.execute('DROP TABLE experience_steps')
            db.execute('PRAGMA user_version=1')
        self.archive = ActivityArchive(self.directory)
        package = io.BytesIO()
        with tarfile.open(fileobj=package, mode='w', format=tarfile.USTAR_FORMAT) as tar:
            item = tarfile.TarInfo('agent/config.txt')
            item.size = 2
            tar.addfile(item, io.BytesIO(b'ok'))
        self.post('candidate.tar', ArtifactKind.SNAPSHOT, package.getvalue())
        artifact = self.archive.artifacts('run')[0]
        self.assertEqual(artifact.id, 2)
        self.assertEqual(len(artifact.snapshot_sha256), 64)
        ref = '/api/v1/runs/run/artifacts/2'
        self.assertEqual(self.client.get(ref, headers=AUTH).content, package.getvalue())
        self.assertEqual(self.client.get(ref + '?preview=true', headers=AUTH).status_code, 415)


if __name__ == '__main__':
    unittest.main()
