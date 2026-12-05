from threading import Event
import unittest
from unittest.mock import patch

from evolution_lab.sandbox import FixtureRequest, PinnedSandboxImage, SandboxPlan
from evolution_lab.sandbox_lifecycle import FixtureHostApproval, FixtureLifecycleOutcome, execute_fixture
from test_sandbox import CONTAINER_ID, IMAGE_ID, container_inspect, image_inspect


class FixtureBackend:
    def __init__(self):
        self.calls = []
        self.started = False
        self.present = False
        self.create_error = False
        self.remove_error = False
        self.invalid_inspect = False
        self.exit_code = 0
        self.output = b'fixture output'
        self.on_attach = lambda: None

    def inspect_image(self, image_id, *, deadline, cancellation):
        self.calls.append(('image', image_id))
        return image_inspect()

    def create(self, plan, *, deadline, cancellation):
        self.calls.append(('create', plan.image.image_id))
        self.present = True
        if self.create_error:
            raise TimeoutError('ambiguous container creation')
        return CONTAINER_ID

    def inspect(self, identifier, *, deadline, cancellation):
        self.calls.append(('inspect', identifier))
        snapshot = container_inspect()
        if self.invalid_inspect:
            snapshot['HostConfig']['Privileged'] = True
        if self.started:
            snapshot['State'].update(Status='exited', ExitCode=self.exit_code)
        return snapshot

    def start_attached(self, identifier, stdin, *, deadline, cancellation, max_output_bytes):
        self.calls.append(('start', identifier, stdin, max_output_bytes))
        self.started = True
        self.on_attach()
        return self.output

    def remove(self, identifier, *, deadline):
        self.calls.append(('remove', identifier))
        if self.remove_error:
            raise OSError('fixture cleanup unavailable')
        self.present = False

    def exists(self, identifier, *, deadline):
        self.calls.append(('exists', identifier))
        return self.present


class SandboxLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.approval = FixtureHostApproval(PinnedSandboxImage(IMAGE_ID), '1' * 64, '2' * 64)
        self.request = FixtureRequest('synthetic-case')
        self.backend = FixtureBackend()

    def execute(self, **kwargs):
        return execute_fixture(self.backend, self.approval, self.request, **kwargs)

    def test_verifies_inspection_exit_and_absence_before_returning_output(self):
        result = self.execute()
        self.assertEqual(result.outcome, FixtureLifecycleOutcome.EXITED)
        self.assertTrue(result.cleanup_confirmed)
        self.assertEqual(result.output, self.backend.output)
        self.assertEqual([item[0] for item in self.backend.calls],
                         ['image', 'create', 'inspect', 'start', 'inspect', 'remove', 'exists'])
        self.assertEqual(self.backend.calls[3][2:], (self.request.stdin, None))

    def test_bad_prestart_inspection_never_starts_and_still_cleans_up(self):
        self.backend.invalid_inspect = True
        result = self.execute()
        self.assertEqual(result.outcome, FixtureLifecycleOutcome.REJECTED)
        self.assertNotIn('start', [item[0] for item in self.backend.calls])
        self.assertIsNone(result.output)
        self.assertTrue(result.cleanup_confirmed)

    def test_cancellation_discards_output_but_allows_verified_cleanup(self):
        cancel = Event()
        self.backend.on_attach = cancel.set
        result = self.execute(cancellation=cancel)
        self.assertEqual(result.outcome, FixtureLifecycleOutcome.CANCELLED)
        self.assertTrue(result.cleanup_confirmed)
        self.assertIsNone(result.output)
        self.assertEqual(self.backend.calls[-2:], [('remove', CONTAINER_ID), ('exists', CONTAINER_ID)])

    def test_uncertain_create_and_cleanup_do_not_claim_absence(self):
        self.backend.create_error = True
        result = self.execute()
        self.assertEqual(result.outcome, FixtureLifecycleOutcome.RECOVERY_REQUIRED)
        self.assertFalse(result.cleanup_confirmed)
        self.assertIsNone(result.container_id)
        self.backend = FixtureBackend()
        self.backend.remove_error = True
        result = self.execute()
        self.assertFalse(result.cleanup_confirmed)
        self.assertEqual(result.outcome, FixtureLifecycleOutcome.RECOVERY_REQUIRED)
        self.assertEqual(result.container_id, CONTAINER_ID)
        self.assertIsNone(result.output)

    def test_failed_or_oversized_worker_never_yields_artifact_bytes(self):
        self.backend.output = b'x' * 65_537
        self.assertEqual(self.execute().output, self.backend.output)
        self.backend = FixtureBackend()
        self.backend.output = b'x' * 65_537
        with patch.object(SandboxPlan, 'max_output_bytes', 65_536):
            result = self.execute()
        self.assertEqual(result.outcome, FixtureLifecycleOutcome.OUTPUT_LIMIT)
        self.assertTrue(result.cleanup_confirmed)
        self.assertIsNone(result.output)
        self.backend = FixtureBackend()
        self.backend.exit_code = 2
        result = self.execute()
        self.assertEqual(result.outcome, FixtureLifecycleOutcome.WORKER_FAILED)
        self.assertEqual(result.exit_code, 2)
        self.assertIsNone(result.output)


if __name__ == '__main__':
    unittest.main()
