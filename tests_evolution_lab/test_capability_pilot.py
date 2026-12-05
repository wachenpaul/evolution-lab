from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
import platform
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from evolution_lab.__main__ import main
from evolution_lab.archive import ActivityArchive
from evolution_lab.capability_pilot import execute_capability_pilot, reference_pilot
from evolution_lab.control import ControlLedger
from evolution_lab.evaluation import Verdict
from evolution_lab.run_manifest import AdmissionBudget, RunManifest
from evolution_lab.sandbox import FixtureRequest, PinnedSandboxImage
from evolution_lab.sandbox_lifecycle import FixtureHostApproval
from test_sandbox import IMAGE_ID
from test_sandbox_lifecycle import FixtureBackend


class CapabilityPilotTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.pilot = reference_pilot('normalize-skill')
        self.approval = FixtureHostApproval(PinnedSandboxImage(IMAGE_ID), '1' * 64, '2' * 64)
        self.archive = ActivityArchive(self.root)
        self.ledger = ControlLedger(self.root / 'ledger.db')

    def prepare(self):
        budget = AdmissionBudget(1, self.pilot.steps, 1, 45)
        manifest = RunManifest('1' * 40, self.pilot.program.sha256, '3' * 64, '4' * 64,
                               self.pilot.fingerprint(self.approval.image), '5' * 64, self.approval.host_policy_sha256, 0, budget)
        run = self.ledger.create('cap-pilot', manifest=manifest, token_limit=1, step_limit=self.pilot.steps,
                                 max_jobs=1, wall_seconds=45)
        run = self.ledger.preflight('cap-pilot', expected_revision=run['revision'], passed=True,
                                    report_ref=self.approval.preflight_report_sha256)
        self.ledger.command('cap-pilot', action='start', command_id='pilot-start', actor='reviewer',
                            reason='Approved bounded capability pilot', expected_revision=run['revision'])
        return manifest

    def test_driver_verifies_payload_after_cleanup_and_archives_only_evidence(self):
        manifest = self.prepare()
        backend = FixtureBackend()
        # A valid four-row frame with plausible but incorrect outputs.
        backend.output = b'\x04\x00\x00\x00\x00'
        result = execute_capability_pilot(self.ledger, 'cap-pilot', manifest, self.pilot, self.approval, backend,
                                          archive=self.archive)
        self.assertEqual(result.evaluation.verdict, Verdict.FAIL)
        self.assertNotIn(b' BETA ', self.pilot.request.stdin)
        self.assertEqual(self.ledger.jobs('cap-pilot')[0]['status'], 'FAILED')
        mismatched = replace(self.pilot, cases=(('other fixture', 'other fixture'),) + self.pilot.cases[1:])
        with self.assertRaises(ValueError):
            result.paired_trials(mismatched, manifest, child=False)
        archive_item = self.archive.artifacts('cap-pilot')[0]
        self.assertNotIn('private', self.archive.read_artifact('cap-pilot', archive_item.id)[1].decode())
        self.assertEqual(self.archive.replay_training('cap-pilot'), ())

    def test_unverified_cleanup_suppresses_evaluation_and_keeps_reservation(self):
        manifest = self.prepare()
        backend = FixtureBackend()
        backend.remove_error = True
        result = execute_capability_pilot(self.ledger, 'cap-pilot', manifest, self.pilot, self.approval, backend,
                                          archive=self.archive)
        self.assertIsNone(result.evaluation)
        self.assertEqual(self.ledger.view('cap-pilot')['state'], 'RECOVERY_REQUIRED')
        self.assertEqual(self.ledger.view('cap-pilot')['steps_reserved'], self.pilot.steps)
        self.assertEqual(self.archive.artifacts('cap-pilot'), ())

    @unittest.skipUnless(platform.system() == 'Linux' and platform.machine() == 'x86_64'
                         and Path('/usr/bin/cc').is_file(), 'requires the Linux amd64 fixture compiler')
    def test_worker_executes_both_safe_pilot_protocols_in_a_subprocess(self):
        context = self.root / 'build'
        with redirect_stdout(StringIO()):
            self.assertEqual(main(['prepare-capability-image', '--context', str(context)]), 0)
        command = (str(context / 'evolution-lab-fixture'), 'fixture-v1')
        for name in ('trim-tool', 'normalize-skill'):
            with self.subTest(pilot=name):
                pilot = reference_pilot(name)
                result = subprocess.run(command, input=pilot.request.stdin, capture_output=True, timeout=2)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(pilot.evaluate(result.stdout).verdict, Verdict.PASS)
        wrong = self.pilot.request.stdin.replace(b'packet', b'custom')
        value = bytes.fromhex(dict(self.pilot.request.inputs)['packet'])
        invalid_step = FixtureRequest(self.pilot.request.case_id, (('packet', (value[:1] + b'\xff' + value[2:]).hex()),))
        for request in (wrong, invalid_step.stdin, self.pilot.request.stdin + b'extra'):
            rejected = subprocess.run(command, input=request, capture_output=True, timeout=2)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertEqual(rejected.stdout, b'')

    def test_denies_non_declarative_steps_and_malformed_worker_evidence(self):
        with self.assertRaises(ValueError):
            replace(self.pilot.program, operations=('file_read',))
        for output in (b'\x04\x00', b'\x04\x01\xff\x00\x00\x00', b'\x04\x00\x00\x00\x00\x00'):
            with self.subTest(output=output):
                self.assertIs(self.pilot.evaluate(output).verdict, Verdict.INVALID_OBSERVATION)

    def test_cli_rejects_mismatched_program_before_docker_and_requires_confirmation(self):
        self.prepare()
        arguments = ['execute-capability-fixture', '--pilot', 'trim-tool', '--image-id', IMAGE_ID,
                     '--db', str(self.root / 'ledger.db'), '--run', 'cap-pilot', '--docker-config', str(self.root)]
        with patch('evolution_lab.docker_backend.LocalDockerBackend') as backend, redirect_stderr(StringIO()):
            self.assertEqual(main(arguments), 2)
            self.assertEqual(main(arguments + ['--confirm-fixture']), 2)
            backend.assert_not_called()


if __name__ == '__main__':
    unittest.main()
