import io
from dataclasses import replace
from pathlib import Path
import tarfile
import tempfile
import threading
import time
import unittest

from evolution_lab.archive import ActivityArchive
from evolution_lab.control import ControlError, ControlLedger
from evolution_lab.evaluation import Split, Verdict
from evolution_lab.run_manifest import AdmissionBudget, RunManifest
from evolution_lab.sandbox import FixtureRequest, PinnedSandboxImage
from evolution_lab.sandbox_lifecycle import FixtureHostApproval
from evolution_lab.snapshot_archive import read_snapshot_archive
from evolution_lab.snapshot_job import SnapshotBatch, SnapshotJob, SnapshotJobOutcome, execute_snapshot_batch, execute_snapshot_job
from test_sandbox import IMAGE_ID
from test_sandbox_lifecycle import FixtureBackend


def export(contents):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode='w', format=tarfile.USTAR_FORMAT) as tar:
        entry = tarfile.TarInfo('agent/config.txt')
        entry.size = len(contents)
        tar.addfile(entry, io.BytesIO(contents))
    return buffer.getvalue()


class SnapshotJobTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name)
        self.ledger = ControlLedger(self.directory / 'control.db')
        self.archive = ActivityArchive(self.directory)
        self.backend = FixtureBackend()
        self.backend.output = export(b'reviewed candidate')
        self.host = FixtureHostApproval(PinnedSandboxImage(IMAGE_ID), '1' * 64, '2' * 64)
        self.job = SnapshotJob('snapshot-fixture', FixtureRequest('snapshot.export'), Split.TRAIN, 5)
        self.manifest = self.manifest_for(self.job)

    def manifest_for(self, job):
        return RunManifest('1' * 40, read_snapshot_archive(self.backend.output).identity.sha256, '3' * 64,
                           '4' * 64, job.fingerprint(self.host.image), '5' * 64, self.host.host_policy_sha256,
                           42, AdmissionBudget(5, 5, 1, 60))

    def prepare(self, *, report=None, start=True):
        view = self.ledger.create('run', manifest=self.manifest, token_limit=5, step_limit=5, max_jobs=1, wall_seconds=60)
        view = self.ledger.preflight('run', expected_revision=view['revision'],
                                     report_ref=report or self.host.preflight_report_sha256, passed=True)
        if start:
            self.ledger.command('run', command_id='start', actor='operator', action='start',
                                expected_revision=view['revision'], reason='Approved synthetic fixture')

    def execute(self, **kwargs):
        return execute_snapshot_job(self.ledger, 'run', self.manifest, self.job, self.host, self.backend,
                                    archive=self.archive, **kwargs)

    def test_reserved_fixture_publishes_exact_verified_snapshot_and_releases_budget(self):
        self.prepare()
        result = self.execute()
        self.assertEqual((result.outcome, result.evaluation.verdict),
                         (SnapshotJobOutcome.VERIFIED, Verdict.PASS))
        artifact = self.archive.artifacts('run')[0]
        self.assertEqual(artifact.snapshot_sha256, self.manifest.candidate_sha256)
        self.assertEqual(self.archive.read_artifact('run', artifact.id)[1], self.backend.output)
        view = self.ledger.view('run')
        self.assertEqual((view['active_or_unknown_jobs'], view['steps_used'], view['tokens_used']), (0, 1, 0))
        with self.assertRaises(ControlError):
            self.execute()

    def test_admission_checks_host_approval_and_never_uses_an_unstarted_run(self):
        self.prepare(report='wrong-preflight', start=False)
        with self.assertRaises(ValueError):
            self.execute()
        self.assertEqual(self.backend.calls, [])
        self.assertEqual(self.ledger.jobs('run'), [])

    def test_archived_holdout_artifact_has_no_public_projection(self):
        self.job = SnapshotJob('private-fixture', FixtureRequest('snapshot.export'), Split.LOCKED_HOLDOUT, 5)
        self.manifest = self.manifest_for(self.job)
        self.prepare()
        self.assertEqual(self.execute().evaluation.verdict, Verdict.PASS)
        self.assertEqual(self.archive.artifacts('run'), ())
        self.assertEqual(self.archive.replay_training('run'), ())

    def test_failed_or_unclean_output_never_yields_artifact(self):
        self.prepare()
        self.backend.output = export(b'different')
        result = self.execute()
        self.assertEqual((result.outcome, result.evaluation.verdict), (SnapshotJobOutcome.FAILED, Verdict.FAIL))
        self.assertEqual(self.archive.artifacts('run'), ())
        self.assertEqual(self.ledger.jobs('run')[0]['status'], 'FAILED')

    def test_uncertain_cleanup_preserves_reservation_and_closes_admission(self):
        self.prepare()
        self.backend.remove_error = True
        result = self.execute()
        self.assertEqual(result.outcome, SnapshotJobOutcome.RECOVERY_REQUIRED)
        self.assertEqual(self.ledger.jobs('run')[0]['status'], 'UNKNOWN')
        control = self.ledger.view('run')
        self.assertEqual((control['state'], control['steps_reserved']), ('RECOVERY_REQUIRED', 1))
        self.assertEqual(self.archive.artifacts('run'), ())

    def test_cancelled_execution_settles_without_a_result(self):
        self.prepare()
        cancelled = threading.Event()
        self.backend.on_attach = cancelled.set
        result = self.execute(cancellation=cancelled)
        self.assertEqual(result.outcome, SnapshotJobOutcome.CANCELLED)
        self.assertEqual(self.ledger.jobs('run')[0]['status'], 'CANCELLED')
        self.assertEqual(self.archive.artifacts('run'), ())

    def test_worker_observes_committed_stop_independently_of_the_control_client(self):
        self.prepare()
        start = self.backend.start_attached

        def attach(identifier, stdin, **limits):
            view = self.ledger.view('run')
            self.ledger.command('run', command_id='stop', actor='operator', action='stop', confirmed=True,
                                expected_revision=view['revision'], reason='Stop bounded fixture')
            time.sleep(.06)
            self.assertTrue(limits['cancellation'].is_set())
            return start(identifier, stdin, **limits)

        self.backend.start_attached = attach
        result = self.execute()
        self.assertEqual(result.outcome, SnapshotJobOutcome.CANCELLED)
        self.assertEqual(self.ledger.view('run')['state'], 'STOPPING')
        self.assertEqual(self.archive.artifacts('run'), ())
        self.assertEqual([event.kind.value for event in self.archive.replay('run')], ['job_started', 'job_cancelled'])

    def test_batch_cannot_admit_queued_jobs_after_the_operator_stop(self):
        jobs = (self.job, replace(self.job, job_id='second-fixture'))
        batch = SnapshotBatch(jobs, 2)
        manifest = replace(self.manifest, benchmark_suite_sha256=batch.fingerprint(self.host.image),
                           budget=AdmissionBudget(2, 2, 2, 60))
        view = self.ledger.create('run', manifest=manifest, token_limit=2, step_limit=2, max_jobs=2, wall_seconds=60)
        view = self.ledger.preflight('run', expected_revision=view['revision'], report_ref=self.host.preflight_report_sha256,
                                     passed=True)
        view = self.ledger.command('run', command_id='start', actor='operator', action='start',
                                   expected_revision=view['revision'], reason='Approved bounded batch')
        with self.assertRaises(ValueError):
            execute_snapshot_batch(self.ledger, 'run', manifest, SnapshotBatch(tuple(reversed(jobs)), 2),
                                   self.host, self.backend)
        self.ledger.command('run', command_id='stop', actor='operator', action='stop',
                            expected_revision=view['revision'], confirmed=True, reason='Stop queued work')
        result = execute_snapshot_batch(self.ledger, 'run', manifest, batch, self.host, self.backend, archive=self.archive)
        self.assertEqual(result.outcomes, tuple((job.job_id, SnapshotJobOutcome.ADMISSION_CLOSED) for job in jobs))
        self.assertEqual(self.backend.calls, [])
        self.assertEqual(self.ledger.jobs('run'), [])
        events = [(event.job_id, event.kind.value) for event in self.archive.replay('run')]
        self.assertEqual(sorted(events), sorted([(job.job_id, kind) for job in jobs
                                                 for kind in ('job_queued', 'job_cancelled')]))


if __name__ == '__main__':
    unittest.main()
