from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from evolution_lab.archive import ActivityArchive, ActivityKind
from evolution_lab.candidate_job import (CandidateBatch, CandidateOutcome, execute_candidate_batch,
                                         execute_candidate_job, workspace_diff)
from evolution_lab.candidate_workspace import FilesystemEvidence, REQUIRED_FLAGS, WorkspaceError, WorkspaceRoot
from evolution_lab.control import ControlLedger
from evolution_lab.run_manifest import AdmissionBudget, RunManifest
from evolution_lab.sandbox import (FixtureRequest, PinnedSandboxImage, SandboxError, WorkspaceMount,
                                   prepare_fixture, verify_created_container)
from evolution_lab.sandbox_lifecycle import FixtureHostApproval
from evolution_lab.snapshot_archive import read_snapshot_archive
from evolution_lab.workspace_fixture_image import CHILD_SHA256, PARENT_SHA256, parent_snapshot, reference_batch, reference_job
from test_sandbox import CONTAINER_ID, IMAGE_ID, container_inspect, image_inspect


_DGM = 'a565fd2d1dca504ef5104a7cc0f3bdc4ab9b4fd2'
BOUNDED = FilesystemEvidence(32 * 1024 * 1024, REQUIRED_FLAGS)


def bounded(_fd):
    return BOUNDED


def workspace_inspect(mount: WorkspaceMount):
    snapshot = container_inspect()
    snapshot['Config']['User'] = mount.user
    snapshot['HostConfig'].update(Tmpfs=None, Mounts=[{'Type': 'bind', 'Source': mount.source, 'Target': '/work',
                                                       'BindOptions': {'Propagation': 'rprivate'}}])
    snapshot['Mounts'] = [{'Type': 'bind', 'Source': mount.source, 'Destination': '/work', 'Mode': '', 'RW': True,
                           'Propagation': 'rprivate'}]
    return snapshot


class WorkspaceWorker:
    """Simulated Docker daemon whose worker edits the bind-mounted workspace."""

    def __init__(self, behaviour=None):
        self.behaviour = behaviour or (lambda work, stdin: 0)
        self.plans = {}
        self.started = set()
        self.present = set()
        self.exit_codes = {}
        self.remove_error = False
        self.created = 0

    def inspect_image(self, image_id, *, deadline, cancellation):
        return image_inspect()

    def create(self, plan, *, deadline, cancellation):
        self.created += 1
        identifier = f'{self.created:064x}'
        self.plans[identifier] = plan
        self.present.add(identifier)
        return identifier

    def inspect(self, identifier, *, deadline, cancellation):
        snapshot = workspace_inspect(self.plans[identifier].workspace)
        snapshot['Id'] = identifier
        if identifier in self.started:
            snapshot['State'].update(Status='exited', ExitCode=self.exit_codes[identifier])
        return snapshot

    def start_attached(self, identifier, stdin, *, deadline, cancellation, max_output_bytes):
        self.started.add(identifier)
        self.exit_codes[identifier] = self.behaviour(Path(self.plans[identifier].workspace.source), stdin)
        return b''

    def remove(self, identifier, *, deadline):
        if self.remove_error:
            raise OSError('daemon unavailable')
        self.present.discard(identifier)

    def exists(self, identifier, *, deadline):
        return identifier in self.present


def edit(work: Path, stdin: bytes) -> int:
    request = json.loads(stdin)
    mode = request['inputs']['mode']
    agent = work / 'agent'
    if mode == 'edit':
        (agent / 'fixture.txt').write_bytes(b'Parent agent fixture.\nEdited by the workspace fixture.\n')
        (agent / 'notes').mkdir()
        (agent / 'notes' / 'child.txt').write_bytes(b'Child note written in the candidate workspace.\n')
    elif mode == 'symlink':
        (agent / 'escape').symlink_to('/etc/hostname')
    elif mode == 'fail':
        return 3
    return 0


class WorkspacePolicyTests(unittest.TestCase):
    def setUp(self):
        self.mount = WorkspaceMount('/srv/evolution/workspaces/job-1', '1000:1000')
        self.plan = prepare_fixture(PinnedSandboxImage(IMAGE_ID), FixtureRequest('job'), image_inspect(),
                                    workspace=self.mount)

    def test_create_command_binds_only_the_job_directory_for_a_non_root_worker(self):
        argv = self.plan.create_argv
        self.assertIn('--mount=type=bind,source=/srv/evolution/workspaces/job-1,target=/work,bind-propagation=rprivate', argv)
        self.assertIn('--user=1000:1000', argv)
        self.assertFalse(any(argument.startswith('--tmpfs') for argument in argv))
        self.assertIn('--read-only', argv)
        self.assertIn('--network=none', argv)

    def test_rejects_unsafe_workspace_declarations(self):
        for source in ('relative/job', '/srv/../etc', '/srv/job,readonly=false', '/srv/job dir', '/'):
            with self.subTest(source=source), self.assertRaises(SandboxError):
                WorkspaceMount(source)
        for user in ('0:0', '1000:0', 'root', '1000'):
            with self.subTest(user=user), self.assertRaises(SandboxError):
                WorkspaceMount('/srv/job', user)

    def test_verifies_the_daemon_view_of_the_single_bind_mount(self):
        self.assertEqual(verify_created_container(self.plan, workspace_inspect(self.mount), created_id=CONTAINER_ID),
                         CONTAINER_ID)
        changes = {
            'tmpfs instead of workspace': lambda data: data.update(Mounts=container_inspect()['Mounts']),
            'other source': lambda data: data['Mounts'][0].update(Source='/srv/other'),
            'read-only': lambda data: data['Mounts'][0].update(RW=False),
            'shared propagation': lambda data: data['Mounts'][0].update(Propagation='rshared'),
            'extra mount': lambda data: data['Mounts'].append(dict(data['Mounts'][0], Destination='/extra')),
            'declared read-only': lambda data: data['HostConfig']['Mounts'][0].update(ReadOnly=True),
            'declared extra option': lambda data: data['HostConfig']['Mounts'][0].update(VolumeOptions={}),
            'extra tmpfs': lambda data: data['HostConfig'].update(Tmpfs={'/tmp': 'rw'}),
            'legacy bind': lambda data: data['HostConfig'].update(Binds=['/:/host']),
            'root user': lambda data: data['Config'].update(User='0:0'),
        }
        for name, change in changes.items():
            with self.subTest(name):
                snapshot = workspace_inspect(self.mount)
                change(snapshot)
                with self.assertRaises(SandboxError):
                    verify_created_container(self.plan, snapshot, created_id=CONTAINER_ID)

    def test_fixture_plans_without_workspace_still_reject_bind_mounts(self):
        plan = prepare_fixture(PinnedSandboxImage(IMAGE_ID), FixtureRequest('job'), image_inspect())
        with self.assertRaises(SandboxError):
            verify_created_container(plan, workspace_inspect(self.mount), created_id=CONTAINER_ID)


class WorkspaceRootTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(os.path.realpath(temporary.name)) / 'workspaces'
        self.path.mkdir(mode=0o700)

    def root(self, **kwargs):
        kwargs.setdefault('filesystem', bounded)
        root = WorkspaceRoot(self.path, **kwargs)
        self.addCleanup(root.close)
        return root

    def test_requires_a_private_bounded_noexec_filesystem(self):
        self.root()
        for evidence in (FilesystemEvidence(BOUNDED.total_bytes, REQUIRED_FLAGS & ~os.ST_NOEXEC),
                         FilesystemEvidence(BOUNDED.total_bytes, REQUIRED_FLAGS & ~os.ST_NODEV),
                         FilesystemEvidence(0, REQUIRED_FLAGS)):
            with self.subTest(evidence=evidence), self.assertRaises(WorkspaceError):
                self.root(filesystem=lambda _fd, evidence=evidence: evidence)
        large = FilesystemEvidence(2 * 1024 * 1024 * 1024, REQUIRED_FLAGS)
        self.root(filesystem=lambda _fd: large).close()
        with self.assertRaises(WorkspaceError):
            self.root(filesystem=lambda _fd: large, max_filesystem_bytes=1024 * 1024 * 1024)
        self.path.chmod(0o750)
        with self.assertRaises(WorkspaceError):
            self.root()
        self.path.chmod(0o700)
        link = self.path.parent / 'link'
        link.symlink_to(self.path)
        with self.assertRaises(WorkspaceError):
            WorkspaceRoot(link, filesystem=bounded)

    def test_rechecks_the_filesystem_before_each_job(self):
        evidence = [BOUNDED]
        root = self.root(filesystem=lambda _fd: evidence[0])
        evidence[0] = FilesystemEvidence(BOUNDED.total_bytes, 0)
        with self.assertRaises(WorkspaceError):
            root.prepare('job', parent_snapshot().files)
        self.assertFalse((self.path / 'job').exists())

    def test_seeds_captures_and_removes_a_job_workspace(self):
        root = self.root()
        workspace = root.prepare('job', parent_snapshot().files)
        self.assertEqual(workspace.parent_sha256, PARENT_SHA256)
        self.assertEqual(workspace.mount.source, f'{self.path}/job')
        self.assertEqual(workspace.mount.user, root.worker_user)
        agent = self.path / 'job' / 'agent'
        self.assertEqual((agent / 'tools' / 'README.md').read_bytes(), b'Reference parent tool notes.\n')
        if os.geteuid() == 0:
            self.assertEqual(((self.path / 'job').stat().st_uid, agent.stat().st_uid), (10001, 10001))
        self.assertEqual(read_snapshot_archive(root.capture(workspace)).identity.sha256, PARENT_SHA256)
        with self.assertRaises(WorkspaceError):
            root.prepare('job', parent_snapshot().files)
        (agent / 'tools').chmod(0o500)
        self.assertTrue(root.discard(workspace))
        self.assertFalse((self.path / 'job').exists())

    def test_capture_keeps_links_as_text_and_seeds_them_back(self):
        root = self.root()
        workspace = root.prepare('job', parent_snapshot().files)
        (self.path / 'job' / 'agent' / 'escape').symlink_to('/etc/hostname')
        child = read_snapshot_archive(root.capture(workspace))
        self.assertEqual(child.links, (('agent/escape', '/etc/hostname'),))
        self.assertTrue(root.discard(workspace))
        again = root.prepare('again', child.files, links=child.links)
        self.assertEqual(os.readlink(self.path / 'again' / 'agent' / 'escape'), '/etc/hostname')
        self.assertTrue(root.discard(again))


class CandidateJobTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(os.path.realpath(temporary.name))
        (base / 'workspaces').mkdir(mode=0o700)
        (base / 'activity').mkdir()
        self.workspaces = WorkspaceRoot(base / 'workspaces', filesystem=bounded)
        self.addCleanup(self.workspaces.close)
        self.ledger = ControlLedger(base / 'ledger.db')
        self.archive = ActivityArchive(base / 'activity')
        self.image = PinnedSandboxImage(IMAGE_ID)
        self.approval = FixtureHostApproval(self.image, '1' * 64, '2' * 64)
        self.backend = WorkspaceWorker(edit)

    def approved_run(self, run_id, plan, *, slots=1, steps=1, start=True):
        manifest = RunManifest(_DGM, PARENT_SHA256, '0' * 64, '0' * 64, plan.fingerprint(self.image), '2' * 64,
                               '1' * 64, 0, AdmissionBudget(slots, steps, slots, 45))
        run = self.ledger.create(run_id, manifest=manifest, token_limit=slots, step_limit=steps, max_jobs=slots,
                                 wall_seconds=45)
        run = self.ledger.preflight(run_id, expected_revision=run['revision'], report_ref='2' * 64, passed=True)
        if start:
            self.ledger.command(run_id, action='start', command_id='start', actor='test', reason='Start',
                                expected_revision=run['revision'])
        return manifest

    def complete(self, run_id):
        run = self.ledger.view(run_id)
        self.ledger.command(run_id, action='complete', command_id='complete', actor='test', confirmed=True,
                            reason='Plan finished', expected_revision=run['revision'])

    def run_job(self, mode, *, complete=True):
        job = reference_job(mode)
        manifest = self.approved_run(mode, job)
        result = execute_candidate_job(self.ledger, mode, manifest, job, self.approval, self.backend,
                                       self.workspaces, archive=self.archive)
        if complete:
            self.complete(mode)
        return job, result

    def test_captures_the_edited_child_after_verified_removal(self):
        job, result = self.run_job('edit')
        self.assertEqual(result.outcome, CandidateOutcome.CAPTURED)
        self.assertEqual(result.child.identity.sha256, CHILD_SHA256)
        self.assertTrue(result.workspace_removed)
        self.assertEqual(os.listdir(self.workspaces.path), [])
        self.assertEqual(self.backend.present, set())
        self.assertEqual(self.ledger.jobs('edit')[0]['status'], 'COMPLETED')
        artifacts = {item.info.name: item for item in self.archive.artifacts('edit')}
        self.assertEqual(set(artifacts), {'candidate.tar', 'workspace.diff', 'workspace-report.json'})
        self.assertEqual(artifacts['candidate.tar'].snapshot_sha256, CHILD_SHA256)
        _, report = self.archive.read_artifact('edit', artifacts['workspace-report.json'].id)
        self.assertEqual(json.loads(report)['changes'], {'added': ['agent/notes/child.txt'], 'removed': [],
                                                          'modified': ['agent/fixture.txt']})
        _, diff = self.archive.read_artifact('edit', artifacts['workspace.diff'].id)
        self.assertIn(b'+Edited by the workspace fixture.', diff)
        self.assertEqual(self.archive.replay('edit')[-1].kind, ActivityKind.JOB_FINISHED)

    def test_classifies_unchanged_invalid_and_failed_workers(self):
        expected = {'unchanged': (CandidateOutcome.UNCHANGED, 'COMPLETED'),
                    'symlink': (CandidateOutcome.CAPTURED, 'COMPLETED'),
                    'fail': (CandidateOutcome.WORKER_FAILED, 'FAILED')}
        for mode, (outcome, status) in expected.items():
            with self.subTest(mode=mode):
                _, result = self.run_job(mode)
                self.assertEqual(result.outcome, outcome)
                self.assertTrue(result.workspace_removed)
                self.assertEqual(self.ledger.jobs(mode)[0]['status'], status)
                names = {item.info.name for item in self.archive.artifacts(mode)}
                self.assertEqual('candidate.tar' in names, mode == 'symlink')
        self.assertEqual(os.listdir(self.workspaces.path), [])

    def test_uncertain_cleanup_keeps_the_workspace_and_reservation(self):
        self.backend.remove_error = True
        _, result = self.run_job('edit', complete=False)
        self.assertEqual(result.outcome, CandidateOutcome.RECOVERY_REQUIRED)
        self.assertFalse(result.workspace_removed)
        self.assertEqual(os.listdir(self.workspaces.path), ['workspace-edit'])
        self.assertEqual(self.ledger.jobs('edit')[0]['status'], 'UNKNOWN')
        self.assertEqual(self.archive.artifacts('edit'), ())

    def test_unbounded_workspace_root_never_reserves_or_contacts_docker(self):
        job = reference_job()
        manifest = self.approved_run('unbounded', job)
        workspaces = WorkspaceRoot(self.workspaces.path, filesystem=bounded)
        self.addCleanup(workspaces.close)
        workspaces._filesystem = lambda _fd: FilesystemEvidence(BOUNDED.total_bytes, 0)
        result = execute_candidate_job(self.ledger, 'unbounded', manifest, job, self.approval, self.backend, workspaces)
        self.assertEqual(result.outcome, CandidateOutcome.WORKSPACE_UNAVAILABLE)
        self.assertEqual(self.ledger.jobs('unbounded'), [])
        self.assertEqual(self.backend.created, 0)

    def test_rejects_a_job_whose_parent_differs_from_the_manifest(self):
        job = reference_job()
        manifest = replace(self.approved_run('pinned', job), candidate_sha256='9' * 64)
        with self.assertRaises(ValueError):
            execute_candidate_job(self.ledger, 'pinned', manifest, job, self.approval, self.backend, self.workspaces)
        self.assertEqual(self.backend.created, 0)

    def test_batch_runs_parallel_slots_and_stops_admission(self):
        batch = reference_batch()
        manifest = self.approved_run('batch', batch, slots=batch.slots, steps=len(batch.jobs))
        result = execute_candidate_batch(self.ledger, 'batch', manifest, batch, self.approval, self.backend,
                                         self.workspaces, archive=self.archive)
        self.assertEqual([(job_id, item.outcome) for job_id, item in result.results],
                         [('workspace-edit-1', CandidateOutcome.CAPTURED), ('workspace-edit-2', CandidateOutcome.CAPTURED),
                          ('workspace-unchanged', CandidateOutcome.UNCHANGED)])
        self.assertEqual(result.outcome, CandidateOutcome.CAPTURED)
        self.assertEqual(os.listdir(self.workspaces.path), [])
        for job in batch.jobs:
            kinds = [event.kind.value for event in self.archive.replay('batch') if event.job_id == job.job_id]
            self.assertEqual((kinds[:2], kinds[-1]), (['job_queued', 'job_started'], 'job_finished'))
        self.complete('batch')

        stopped = self.approved_run('stopped', batch, slots=batch.slots, steps=len(batch.jobs))
        run = self.ledger.view('stopped')
        self.ledger.command('stopped', action='stop', command_id='stop', actor='test', reason='Stop',
                            expected_revision=run['revision'], confirmed=True)
        before = self.backend.created
        result = execute_candidate_batch(self.ledger, 'stopped', stopped, batch, self.approval, self.backend,
                                         self.workspaces)
        self.assertEqual({item.outcome for _, item in result.results}, {CandidateOutcome.ADMISSION_CLOSED})
        self.assertEqual(self.backend.created, before)
        self.assertEqual(os.listdir(self.workspaces.path), [])

    def test_batch_rejects_mixed_parents(self):
        edited = read_snapshot_archive(self.workspaces_capture_child())
        job = reference_job()
        other = type(job)('other-parent', edited, job.request, job.wall_seconds)
        with self.assertRaises(ValueError):
            CandidateBatch((job, other), slots=1)

    def workspaces_capture_child(self):
        from evolution_lab.snapshot_archive import write_snapshot_archive
        from evolution_lab.workspace_fixture_image import CHILD_FILES
        return write_snapshot_archive(CHILD_FILES)


class WorkspaceDiffTests(unittest.TestCase):
    def test_diff_marks_binary_files_and_missing_newlines(self):
        from evolution_lab.snapshot_archive import write_snapshot_archive
        parent = read_snapshot_archive(write_snapshot_archive((('agent/a.txt', b'one'), ('agent/b.txt', b'\x00\x01'))))
        child = read_snapshot_archive(write_snapshot_archive((('agent/a.txt', b'two'), ('agent/b.txt', b'\x00\x02'))))
        diff = workspace_diff(parent, child).decode()
        self.assertIn('-one\n\\ No newline at end of file\n+two\n', diff)
        self.assertIn('Binary files a/agent/b.txt and b/agent/b.txt differ', diff)


if __name__ == '__main__':
    unittest.main()
