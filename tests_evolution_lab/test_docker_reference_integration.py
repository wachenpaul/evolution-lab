"""Opt-in release smoke checks with repository-built scratch images only."""

from contextlib import redirect_stdout
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from io import StringIO
import hashlib
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from threading import Event, Lock
import time
import unittest

from evolution_lab.__main__ import main
from evolution_lab.archive import ActivityArchive
from evolution_lab.backup import create_backup, restore_backup
from evolution_lab.benchmarks import Difficulty, Family
from evolution_lab.capabilities import CapabilityKey
from evolution_lab.capability_pilot import CapabilityPilotOutcome, Operation, PILOT_NAMES, execute_capability_pilot, prepare_capability_context, reference_pilot
from evolution_lab.coding_image import prepare_coding_context
from evolution_lab.coding_fixtures import generate_coding_case
from evolution_lab.coding_job import CodingJob, CodingOutcome, FAMILIES, execute_coding_job, training_coding_job
from evolution_lab.coding_proposal import ProposalOutcome, ProposalPlan, propose_coding_source
from evolution_lab.control import ControlLedger
from evolution_lab.docker_backend import LocalDockerBackend, _run_command
from evolution_lab.evaluation import Split
from evolution_lab.evidence import AssessmentPlan, ComparisonPolicy, EvidenceOutcome, Screen, compare_assessment
from evolution_lab.fixture_image import FIXTURE_SOURCES, build_static_fixture_context
from evolution_lab.ledger_fixture import run_ledger_fixture
from evolution_lab.local_provider import InferenceResult, ProviderStatus
from evolution_lab.metrics import MetricStore
from evolution_lab.mutation_reviews import MutationReviewStore, ReviewError
from evolution_lab.provider_protocol import ChatResponse, FinishReason, TokenUsage, ToolCall
from evolution_lab.run_manifest import AdmissionBudget, RunManifest
from evolution_lab.sandbox import FixtureRequest, PinnedSandboxImage, prepare_fixture
from evolution_lab.sandbox_lifecycle import FixtureHostApproval, FixtureLifecycleOutcome
from evolution_lab.snapshot_fixture_image import CANDIDATE_SHA256, prepare_image_context, reference_batch, reference_job
from evolution_lab.snapshot_job import SnapshotBatch, SnapshotJob, SnapshotJobOutcome, execute_snapshot_batch, execute_snapshot_job


_DGM = 'a565fd2d1dca504ef5104a7cc0f3bdc4ab9b4fd2'
_ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.environ.get('EVOLUTION_LAB_CHECK_DOCKER') == '1', 'opt-in to local Docker reference fixtures')
class DockerReferenceIntegrationTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix='evolution-docker-release-')
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.config = self.work / 'docker'
        self.config.mkdir()
        self.build_config = self.work / 'docker-build'
        self.build_config.mkdir()
        self.archive_path = self.work / 'activity'
        self.archive_path.mkdir()
        docker = shutil.which('docker')
        if docker is None:
            self.fail('opt-in release check requires a local Docker client')
        self.docker = Path(docker).resolve()
        self.backend = LocalDockerBackend(self.docker, self.config)
        self.db = self.work / 'ledger.db'
        self.ledger = ControlLedger(self.db)
        self.archive = ActivityArchive(self.archive_path)

    def build(self, label, prepare):
        context = self.work / label
        prepare(context)
        identity = self.work / f'{label}.id'
        command = (str(self.docker), '--host=unix:///var/run/docker.sock', '--config', str(self.build_config),
                   'build', '--platform=linux/amd64', '--network=none', '--pull=false', '--iidfile', str(identity), str(context))
        built = _run_command(command, max_bytes=64 * 1024, deadline=time.monotonic() + 30)
        self.assertEqual(built.status, 0, 'local scratch fixture build must succeed')
        return PinnedSandboxImage(identity.read_text().strip())

    def approved_run(self, run_id, image, job, candidate_sha256, steps):
        inspection = self.backend.inspect_image(image.image_id, deadline=time.monotonic() + 5, cancellation=None)
        fixtures = getattr(job, 'jobs', (job,))
        slots = getattr(job, 'slots', 1)
        for fixture in fixtures:
            prepare_fixture(image, fixture.request, inspection)
        report_sha = hashlib.sha256(json.dumps(inspection, sort_keys=True).encode()).hexdigest()
        policy_sha = hashlib.sha256((_ROOT / 'evolution_lab' / 'sandbox.py').read_bytes()).hexdigest()
        approval = FixtureHostApproval(image, policy_sha, report_sha)
        manifest = RunManifest(_DGM, candidate_sha256, '0' * 64, '0' * 64, job.fingerprint(image), report_sha,
                               policy_sha, 0, AdmissionBudget(slots, steps, slots, 45))
        run = self.ledger.create(run_id, manifest=manifest, token_limit=slots, step_limit=steps, max_jobs=slots, wall_seconds=45)
        run = self.ledger.preflight(run_id, expected_revision=run['revision'], report_ref=report_sha, passed=True)
        self.ledger.command(run_id, action='start', command_id='fixture-start', actor='software-fixture',
                            reason='Explicit opt-in to a fixed repository fixture', expected_revision=run['revision'])
        return manifest, approval

    def execute(self, mode, run, image, *extra):
        with redirect_stdout(StringIO()) as output:
            status = main([f'execute-{mode}-fixture', '--db', str(self.db), '--run', run, '--image-id', image.image_id,
                           '--docker-bin', str(self.docker), '--docker-config', str(self.config), '--archive-dir',
                           str(self.archive_path), '--confirm-fixture', *extra])
        self.assertEqual(status, 0, output.getvalue())
        self.assertEqual(json.loads(output.getvalue())['state'], 'COMPLETED')

    def build_guard(self):
        return self.build('guard', lambda path: build_static_fixture_context(path, FIXTURE_SOURCES / 'guard-fixture' / 'worker.c'))

    def test_native_coding_reference_is_scored_outside_the_container(self):
        image = self.build('coding', prepare_coding_context)
        for family in FAMILIES:
            with self.subTest(family=family):
                job = training_coding_job(family)
                self.approved_run(family, image, job, job.candidate_sha256, 1)
                metrics = Path(self.archive_path) / f'{family}-metrics.db'
                self.execute('coding', family, image, '--family', family, '--metrics-db', str(metrics),
                             '--nvidia-smi', 'evolution-lab-missing-nvidia-smi')
                samples = {sample.metric: (sample.value, sample.quality) for sample in MetricStore(metrics).samples(family)}
                self.assertEqual(samples['verified_successes'], (1, 'observed'))
                self.assertEqual(samples['gpu_seconds'][1], 'observed')
                self.assertEqual(samples['gpu_utilization_mean_percent'], (None, 'unavailable'))
                self.assertEqual([event.kind.value for event in self.archive.replay(family)],
                                 ['run_started', 'job_started', 'artifact', 'job_finished', 'run_stopped'])
                entry, = self.archive.artifacts(family)
                _, data = self.archive.read_artifact(family, entry.id)
                report = json.loads(data)
                self.assertEqual((report['verdict'], report['score']), ('pass', 1.0))
                self.assertEqual(report['manifest_sha256'], self.ledger.view(family)['manifest_hash'])
                self.assertEqual(self.archive.replay_training(family), ())

    def test_native_coding_candidate_failure_stays_in_protected_archive(self):
        proposal = ProposalPlan(Family.INVOICE_CALCULATOR, 'fixture-model', 42, 100, 50)
        manifest = RunManifest(_DGM, '0' * 64, '0' * 64, '0' * 64, proposal.sha256, '1' * 64, '2' * 64,
                               proposal.seed, AdmissionBudget(100, 1, 1, 900))
        run = self.ledger.create('draft', manifest=manifest, token_limit=100, step_limit=1, max_jobs=1, wall_seconds=900)
        approval = '3' * 64
        run = self.ledger.preflight('draft', expected_revision=run['revision'], report_ref=approval, passed=True)
        self.ledger.command('draft', action='start', command_id='fixture-start', actor='software-fixture',
                            reason='Approve one mock coding proposal', expected_revision=run['revision'])

        class FixtureProvider:
            def complete(self_, request, *, deadline, cancellation):
                source = 'def tags(values):\n    return []\n\ndef invoice(example):\n    return 0\n'
                call = ToolCall('draft-choice', 'submit_source', json.dumps({'source': source}))
                answer = ChatResponse('', '', '', (call,), FinishReason.TOOL_CALLS, TokenUsage(20, 20, 40), request.model, 'answer')
                return InferenceResult(ProviderStatus.COMPLETED, 1, answer)

        result = propose_coding_source(self.ledger, 'draft', manifest, proposal, approval, FixtureProvider())
        self.assertEqual(result.outcome, ProposalOutcome.QUARANTINED)
        self.assertEqual(self.archive.artifacts('draft'), ())
        run = self.ledger.view('draft')
        self.ledger.command('draft', action='complete', command_id='draft-complete', actor='software-fixture',
                            confirmed=True, reason='Draft held for review', expected_revision=run['revision'])
        candidate = self.work / 'reviewed.py'
        result.write_private_source(candidate)
        expected = b'def tags(values):\n    return []\n\ndef invoice(example):\n    return 0\n'
        self.assertEqual(candidate.read_bytes(), expected)
        source_sha = hashlib.sha256(expected).hexdigest()
        self.assertEqual(result.source_sha256, source_sha)
        image = self.build('reviewed-coding', lambda path: prepare_coding_context(path, source=candidate,
                                                                                expected_sha256=source_sha))
        case = generate_coding_case(Family.INVOICE_CALCULATOR, Difficulty.L3, 73, Split.LOCKED_HOLDOUT)
        job = CodingJob(case, source_sha)
        manifest, approval = self.approved_run('protected-coding', image, job, source_sha, 1)
        result = execute_coding_job(self.ledger, 'protected-coding', manifest, job, approval, self.backend, archive=self.archive)
        self.assertEqual(result.outcome, CodingOutcome.FAILED)
        self.assertEqual(result.evaluation.score, 0.0)
        self.assertEqual(self.ledger.view('protected-coding')['active_or_unknown_jobs'], 0)
        self.assertEqual(self.archive.artifacts('protected-coding'), ())
        self.assertEqual(self.archive.replay_training('protected-coding'), ())
        protected = self.archive.trusted_replay('protected-coding')
        self.assertEqual([item.event.kind.value for item in protected], ['job_started', 'artifact', 'job_failed'])
        self.assertTrue(all(item.event.split is Split.LOCKED_HOLDOUT for item in protected))
        self.assertEqual(self.archive.replay('protected-coding'), ())

    def test_snapshot_batch_runs_both_pinned_jobs_through_the_operator_command(self):
        image = self.build('snapshot-batch', prepare_image_context)
        batch = reference_batch()
        self.approved_run('batch', image, batch, CANDIDATE_SHA256, len(batch.jobs))
        with redirect_stdout(StringIO()) as output:
            status = main(['execute-snapshot-batch', '--db', str(self.db), '--run', 'batch', '--image-id', image.image_id,
                           '--docker-bin', str(self.docker), '--docker-config', str(self.config), '--archive-dir',
                           str(self.archive_path), '--confirm-fixture'])
        self.assertEqual(status, 0, output.getvalue())
        report = json.loads(output.getvalue())
        self.assertEqual(report['state'], 'COMPLETED')
        self.assertEqual(report['jobs'], [{'id': job.job_id, 'outcome': 'verified'} for job in batch.jobs])
        records = self.archive.artifacts('batch')
        self.assertEqual({record.job_id for record in records}, {job.job_id for job in batch.jobs})
        self.assertEqual({record.snapshot_sha256 for record in records}, {CANDIDATE_SHA256})

    def test_snapshot_and_capability_fixtures_with_backup_and_restore(self):
        snapshot_image = self.build('snapshot', prepare_image_context)
        self.approved_run('snapshot', snapshot_image, reference_job(), CANDIDATE_SHA256, 1)
        self.execute('snapshot', 'snapshot', snapshot_image)
        snapshot, = self.archive.artifacts('snapshot')
        self.assertEqual(snapshot.snapshot_sha256, CANDIDATE_SHA256)

        capability_image = self.build('capability', prepare_capability_context)
        for name in PILOT_NAMES:
            with self.subTest(pilot=name):
                pilot = reference_pilot(name)
                self.approved_run(name, capability_image, pilot, pilot.program.sha256, pilot.steps)
                self.execute('capability', name, capability_image, '--pilot', name)
                record, = self.archive.artifacts(name)
                _, document = self.archive.read_artifact(name, record.id)
                self.assertEqual(json.loads(document)['passed'], len(pilot.cases))
                self.assertEqual(self.archive.replay_training(name), ())

        restored = self.work / 'restored'
        restored.mkdir()
        for source, activity in ((self.db, False), (self.archive_path / ActivityArchive.DATABASE, True)):
            backup = self.work / f'{source.name}.backup'
            manifest = create_backup(source, backup, activity=activity)
            restore_backup(backup, restored / source.name, expected_sha256=manifest.sha256, activity=activity)
        restored_ledger = ControlLedger(restored / self.db.name)
        restored_archive = ActivityArchive(restored)
        for run in ('snapshot', *PILOT_NAMES):
            self.assertEqual(restored_ledger.view(run)['active_or_unknown_jobs'], 0)
            self.assertEqual(restored_ledger.view(run)['state'], 'COMPLETED')
            self.assertEqual(restored_archive.artifacts(run), self.archive.artifacts(run))

    def test_stop_after_real_container_creation_prevents_start_and_verifies_cleanup(self):
        image = self.build('snapshot', prepare_image_context)
        manifest, approval = self.approved_run('cancelled', image, reference_job(), CANDIDATE_SHA256, 1)
        signal = Event()
        created = []

        class StopBeforeStart(LocalDockerBackend):
            def create(backend, plan, *, deadline, cancellation):
                identifier = super().create(plan, deadline=deadline, cancellation=cancellation)
                created.append(identifier)
                run = self.ledger.view('cancelled')
                self.ledger.command('cancelled', action='stop', command_id='fixture-stop', actor='software-fixture',
                                    confirmed=True, reason='Stop bounded release fixture', expected_revision=run['revision'])
                # Trigger the signal immediately as an operator supervisor would.
                signal.set()
                return identifier

            def start_attached(backend, *args, **kwargs):
                self.fail('stop was committed before container start')

        backend = StopBeforeStart(self.docker, self.config)
        result = execute_snapshot_job(self.ledger, 'cancelled', manifest, reference_job(), approval, backend,
                                      archive=self.archive, cancellation=signal)
        self.assertEqual(result.outcome, SnapshotJobOutcome.CANCELLED)
        identifier, = created
        self.assertFalse(backend.exists(identifier, deadline=time.monotonic() + 5))
        self.assertEqual(self.archive.artifacts('cancelled'), ())
        run = self.ledger.view('cancelled')
        acknowledgement = self.ledger.acknowledge_idle('cancelled', expected_revision=run['revision'], supervisor_verified=True)
        self.assertEqual((acknowledgement['state'], acknowledgement['active_or_unknown_jobs']), ('STOPPED', 0))

    def test_worker_observes_runtime_guards_from_inside_the_container(self):
        image = self.build_guard()
        job = SnapshotJob('inspect-guard', FixtureRequest('guard-inspect-v1'), Split.TRAIN, 8)
        manifest, approval = self.approved_run('inspect-guard', image, job, '0' * 64, 1)
        fixture = run_ledger_fixture(self.ledger, 'inspect-guard', manifest, approval, self.backend, job.request,
                                     job_id=job.job_id, fingerprint=job.fingerprint(image), wall_seconds=job.wall_seconds, steps=1)
        self.assertEqual(fixture.outcome, FixtureLifecycleOutcome.EXITED)
        self.assertTrue(fixture.cleanup_confirmed)
        self.assertEqual(fixture.output, b'guard-ok\n')
        self.ledger.settle('inspect-guard', job.job_id, outcome='COMPLETED', tokens=0, steps=1, cleanup_verified=True)

    def test_ledger_stop_cancels_two_workers_confirmed_running_in_parallel_by_the_daemon(self):
        image = self.build_guard()
        jobs = tuple(SnapshotJob(f'active-guard-{index}', FixtureRequest('guard-wait-v1'), Split.TRAIN, 9) for index in (1, 2))
        batch = SnapshotBatch(jobs, 2)
        manifest, approval = self.approved_run('active-guard', image, batch, '0' * 64, 2)
        attached = Event()
        lock = Lock()
        identifiers = []

        class CaptureAttach(LocalDockerBackend):
            def start_attached(backend, identifier, *args, **kwargs):
                with lock:
                    identifiers.append(identifier)
                    if len(identifiers) == batch.slots:
                        attached.set()
                return super().start_attached(identifier, *args, **kwargs)

        backend = CaptureAttach(self.docker, self.config)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(execute_snapshot_batch, self.ledger, 'active-guard', manifest, batch, approval, backend)
            self.assertTrue(attached.wait(5))
            deadline = time.monotonic() + 4
            running = False
            while time.monotonic() < deadline and not future.done():
                if all(backend.inspect(identifier, deadline=deadline, cancellation=None)['State']['Running']
                       for identifier in identifiers):
                    running = True
                    break
                time.sleep(.025)
            self.assertTrue(running, 'Docker must observe both workers running before stop')
            run = self.ledger.view('active-guard')
            self.ledger.command('active-guard', action='stop', command_id='active-stop', actor='software-fixture',
                                confirmed=True, reason='Stop bounded active fixture', expected_revision=run['revision'])
            result = future.result(timeout=8)
        self.assertEqual(result.outcome, SnapshotJobOutcome.CANCELLED)
        self.assertEqual(result.outcomes, tuple((job.job_id, SnapshotJobOutcome.CANCELLED) for job in jobs))
        self.assertFalse(any(backend.exists(identifier, deadline=time.monotonic() + 5) for identifier in identifiers))
        self.assertEqual([job['status'] for job in self.ledger.jobs('active-guard')], ['CANCELLED', 'CANCELLED'])
        run = self.ledger.view('active-guard')
        self.assertEqual(run['active_or_unknown_jobs'], 0)
        self.assertEqual(self.ledger.acknowledge_idle('active-guard', expected_revision=run['revision'],
                                                       supervisor_verified=True)['state'], 'STOPPED')

    def test_isolated_paired_candidate_improvement_still_requires_locked_evidence(self):
        image = self.build('paired-capability', prepare_capability_context)
        reference = reference_pilot('normalize-skill')
        parent = replace(reference, program=replace(reference.program, operations=(Operation.TRIM,) * 4))
        child = replace(reference, program=replace(reference.program, key=CapabilityKey(reference.job_id, 2)))
        self.assertEqual(parent.fingerprint(image), child.fingerprint(image))
        self.assertEqual(parent.trial_keys(), child.trial_keys())
        trials = []
        manifests = []
        for run_id, candidate, is_child in (('parent', parent, False), ('child', child, True)):
            manifest, approval = self.approved_run(run_id, image, candidate, candidate.program.sha256, candidate.steps)
            result = execute_capability_pilot(self.ledger, run_id, manifest, candidate, approval, self.backend,
                                              archive=self.archive)
            expected = CapabilityPilotOutcome.VERIFIED if is_child else CapabilityPilotOutcome.FAILED
            self.assertEqual(result.outcome, expected)
            state = self.ledger.view(run_id)
            self.assertEqual(state['active_or_unknown_jobs'], 0)
            self.ledger.command(run_id, action='complete', command_id='fixture-completed', actor='software-fixture',
                                confirmed=True, reason='All isolated checks completed', expected_revision=state['revision'])
            trials.extend(result.paired_trials(candidate, manifest, child=is_child))
            manifests.append(manifest)
            self.assertEqual(self.archive.replay_training(run_id), ())
        plan = AssessmentPlan(*manifests, Split.TRAIN, child.trial_keys(), ComparisonPolicy(minimum_tasks=4))
        report = compare_assessment(plan, trials, Screen(True, True))
        self.assertEqual(report.pair_count, len(child.cases))
        self.assertEqual(report.outcome, EvidenceOutcome.OBSERVED_GAIN)
        reviews = MutationReviewStore(self.work / 'paired-review.db')
        receipt = reviews.submit_training(report)
        review = reviews.operator_review(receipt.id)
        with self.assertRaisesRegex(ReviewError, 'requires an independently verified gain'):
            reviews.decide(receipt.id, expected_revision=review.revision, approve=True,
                           reviewer='software-fixture', reason='Verify that missing protected evidence prevents approval')


if __name__ == '__main__':
    unittest.main()
