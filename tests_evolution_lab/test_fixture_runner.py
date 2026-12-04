import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from evolution_lab.benchmarks import CaseRequest, Difficulty, Family, FixtureSession, build_suite
from evolution_lab.control import ControlError, ControlLedger
from evolution_lab.evaluation import Split, Verdict
from evolution_lab.fixture_runner import FixtureOutcome, FixtureRunnerError, FixtureSupervisor


class FixtureRunnerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "fixture.db"
        self.wall = 100.0
        self.monotonic = 50.0
        self.ledger = ControlLedger(self.path, clock=lambda: self.wall, host_max_jobs=4)
        self.suite = build_suite(
            CaseRequest(Family.INVOICE_CALCULATOR, Difficulty.L3, seed, split)
            for seed, split in [(7, Split.TRAIN), (42, Split.TRAIN), (50, Split.VALIDATION), (105, Split.LOCKED_HOLDOUT)]
        )

    def prepare(self, *, parallelism=2, job_wall_seconds=4, run_wall_seconds=40):
        return FixtureSupervisor.prepare(self.ledger, "run", self.suite, parallelism=parallelism,
                                         job_wall_seconds=job_wall_seconds, run_wall_seconds=run_wall_seconds,
                                         monotonic=lambda: self.monotonic)

    def command(self, action, *, confirmed=False):
        view = self.ledger.view("run")
        return self.ledger.command("run", command_id=f"operator-{action}-{view['revision']}",
                                   actor="operator", action=action, expected_revision=view["revision"],
                                   reason="fixture test", confirmed=confirmed)

    def test_explicit_start_bounded_slots_settlement_and_filtered_evidence(self):
        runner = self.prepare()
        self.assertEqual(runner.tick().state, "READY")
        self.assertEqual(self.ledger.jobs("run"), [])
        self.command("start")

        first = runner.tick()
        self.assertEqual((first.active, first.pending), (2, 2))
        self.assertEqual(self.ledger.view("run")["steps_reserved"], 4)
        self.assertEqual(runner.results, ())
        second = runner.tick()
        self.assertEqual((second.active, second.pending), (0, 2))
        runner.tick()
        done = runner.tick()

        self.assertEqual(done.state, "COMPLETED")
        self.assertEqual(len(runner.results), 4)
        self.assertTrue(all(result.outcome is FixtureOutcome.COMPLETED and result.evaluation.verdict is Verdict.PASS
                            for result in runner.results))
        self.assertEqual(len(runner.training_evidence()), 2)
        self.assertTrue(all("-train-" in result.case_id for result in runner.training_evidence()))
        summary = runner.training_summary()
        self.assertEqual((summary.evaluated, summary.passed, summary.mean_score), (2, 2, 1.0))
        self.assertEqual(self.ledger.view("run")["steps_used"], 8)
        self.assertEqual(self.ledger.view("run")["tokens_used"], 0)
        self.assertEqual(runner.tick(), done)

    def test_pause_cancels_admitted_jobs_and_resume_only_processes_pending(self):
        runner = self.prepare(parallelism=1)
        self.command("start")
        runner.tick()
        self.command("pause")
        paused = runner.tick()

        self.assertEqual((paused.state, paused.active, paused.pending), ("PAUSED", 0, 3))
        self.assertEqual(self.ledger.jobs("run")[0]["status"], "CANCELLED")
        self.assertEqual(runner.results[0].steps, 1)
        self.assertIsNone(runner.results[0].evaluation)
        self.assertTrue(self.ledger.view("run")["checkpoint_ref"].startswith("fixture-checkpoint-v1-"))
        runner.resume(command_id="resume-1", actor="operator", reason="verified fixture checkpoint")
        for _ in range(6):
            progress = runner.tick()
        self.assertEqual(progress.state, "COMPLETED")
        self.assertEqual(len(self.ledger.jobs("run")), 4)
        self.assertEqual(runner.results[0].outcome, FixtureOutcome.CANCELLED)

    def test_drain_finishes_only_admitted_work_then_checkpoints(self):
        runner = self.prepare(parallelism=1)
        self.command("start")
        runner.tick()
        self.command("drain")
        progress = runner.tick()
        self.assertEqual((progress.state, progress.active, progress.pending), ("PAUSED", 0, 3))
        self.assertEqual(len(self.ledger.jobs("run")), 1)
        self.assertIs(runner.results[0].outcome, FixtureOutcome.COMPLETED)

    def test_stop_discards_admission_and_acknowledges_idle(self):
        runner = self.prepare()
        self.command("start")
        runner.tick()
        self.command("stop", confirmed=True)
        stopped = runner.tick()
        self.assertEqual((stopped.state, stopped.active, stopped.pending), ("STOPPED", 0, 0))
        self.assertEqual({job["status"] for job in self.ledger.jobs("run")}, {"CANCELLED"})
        self.assertEqual(runner.training_evidence(), ())

    def test_monotonic_deadline_cancels_without_returning_a_score(self):
        runner = self.prepare(parallelism=1)
        self.command("start")
        runner.tick()
        self.monotonic += 4
        runner.tick()
        self.assertEqual(len(runner.results), 1)
        self.assertEqual(runner.results[0].outcome, FixtureOutcome.TIMED_OUT)
        self.assertIsNone(runner.results[0].evaluation)
        self.assertEqual(self.ledger.jobs("run")[0]["status"], "CANCELLED")

    def test_expired_drain_stops_without_acknowledging_a_pause(self):
        runner = self.prepare(parallelism=1)
        self.command("start")
        runner.tick()
        self.command("drain")
        self.wall += 4
        progress = runner.tick()
        self.assertEqual((progress.state, progress.pending), ("STOPPED", 0))
        self.assertEqual(runner.results[0].outcome, FixtureOutcome.TIMED_OUT)
        self.assertIsNone(self.ledger.view("run")["checkpoint_ref"])

    def test_action_returning_at_deadline_cannot_publish_a_late_result(self):
        runner = self.prepare(parallelism=1)
        self.command("start")
        runner.tick()
        apply = FixtureSession.apply

        def finish_late(session, action, value):
            apply(session, action, value)
            self.monotonic += 4

        with patch.object(FixtureSession, "apply", finish_late):
            runner.tick()
        self.assertEqual(runner.results[0].outcome, FixtureOutcome.TIMED_OUT)
        self.assertIsNone(runner.results[0].evaluation)

    def test_uncertain_settlement_keeps_reservation_and_blocks_idle_ack(self):
        runner = self.prepare(parallelism=1)
        self.command("start")
        runner.tick()
        with patch.object(self.ledger, "settle", side_effect=OSError("uncertain ledger commit")):
            with self.assertRaises(FixtureRunnerError):
                runner.tick()
        self.assertEqual(runner.results, ())
        self.assertEqual(self.ledger.jobs("run")[0]["status"], "ACTIVE")
        self.command("stop", confirmed=True)
        stopping = runner.tick()
        self.assertEqual((stopping.state, stopping.active), ("STOPPING", 1))
        self.assertIn("uncertain", stopping.blocked_reason)

    def test_host_denial_never_launches_or_retries_work(self):
        runner = self.prepare(parallelism=1, job_wall_seconds=4, run_wall_seconds=5)
        self.command("start")
        self.wall += 2
        with patch.object(FixtureSession, "apply", side_effect=AssertionError("no action should run")) as apply:
            first = runner.tick()
            self.assertTrue(first.blocked_reason)
            self.assertEqual((first.active, first.pending), (0, 4))
            self.assertEqual(runner.tick(), first)
            apply.assert_not_called()
        self.assertEqual(self.ledger.jobs("run"), [])

    def test_untracked_reservation_is_never_certified_idle(self):
        runner = self.prepare()
        self.command("start")
        self.ledger.reserve("run", "unexpected", tokens=1, steps=1, wall_seconds=2)
        runner.tick()
        self.command("stop", confirmed=True)
        self.assertEqual(runner.tick().state, "STOPPING")
        jobs = self.ledger.jobs("run")
        self.assertEqual([(job["id"], job["status"]) for job in jobs], [("unexpected", "ACTIVE")])

    def test_reload_never_restarts_existing_jobs_and_recovery_leaves_unknown(self):
        runner = self.prepare()
        self.command("start")
        runner.tick()
        with self.assertRaises((FixtureRunnerError, ControlError)):
            self.prepare()
        self.ledger.recover_after_crash("run")
        self.assertEqual(runner.tick().state, "RECOVERY_REQUIRED")
        self.command("stop", confirmed=True)
        self.assertEqual(runner.tick().state, "STOPPING")
        self.assertEqual({job["status"] for job in self.ledger.jobs("run")}, {"UNKNOWN"})

    def test_adapter_exception_settles_failure_without_retry(self):
        runner = self.prepare(parallelism=1)
        self.command("start")
        with patch.object(FixtureSession, "apply", side_effect=ValueError("synthetic failure")) as apply:
            runner.tick()
            apply.assert_called_once()
        self.assertEqual(runner.results[0].outcome, FixtureOutcome.FAILED)
        self.assertIsNone(runner.results[0].evaluation)
        runner.tick()
        self.assertEqual(len(self.ledger.jobs("run")), 2)
        self.assertEqual(self.ledger.jobs("run")[0]["status"], "FAILED")


if __name__ == "__main__":
    unittest.main()
