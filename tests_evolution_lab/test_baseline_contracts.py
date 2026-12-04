"""Exercise the P1 contracts together using captured synthetic data."""

import io
import json
from pathlib import Path
from random import Random
import tarfile
import tempfile
import unittest

from evolution_lab.control import ControlError, ControlLedger
from evolution_lab.evaluation import Check, PublicTask, Split, TrustedCase, release_training_evidence, verify
from evolution_lab.provider_protocol import ChatStreamParser
from evolution_lab.run_manifest import AdmissionBudget, RunManifest
from evolution_lab.selection import ReviewedCandidate, select_parents
from evolution_lab.snapshot_archive import read_snapshot_archive


def snapshot(content):
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode='w', format=tarfile.USTAR_FORMAT) as tar:
        member = tarfile.TarInfo('agent/strategy.txt')
        member.size = len(content)
        tar.addfile(member, io.BytesIO(content))
    return read_snapshot_archive(archive.getvalue())


class BaselineContractTests(unittest.TestCase):
    def test_synthetic_candidate_run_releases_only_independently_verified_train_evidence(self):
        parent = snapshot(b'parent fixture strategy')
        candidate = snapshot(b'candidate fixture strategy')
        self.assertNotEqual(parent.identity.sha256, candidate.identity.sha256)
        manifest = RunManifest(
            upstream_commit='1' * 40,
            candidate_sha256=candidate.identity.sha256,
            model_checkpoint_sha256='2' * 64,
            inference_profile_sha256='3' * 64,
            benchmark_suite_sha256='4' * 64,
            environment_sha256='5' * 64,
            policy_sha256='6' * 64,
            seed=42,
            budget=AdmissionBudget(token_limit=100, step_limit=8, max_jobs=1, wall_seconds=60),
        )
        task = PublicTask('Close the synthetic ticket.', (('ticket', 'DEMO-1'),))
        checks = (Check('ticket closed', 'is_closed', True),)
        train = TrustedCase('fixture-train', Split.TRAIN, task, checks)
        holdout = TrustedCase('protected-case', Split.LOCKED_HOLDOUT, task, checks)

        with tempfile.TemporaryDirectory() as directory:
            ledger = ControlLedger(Path(directory) / 'control.db', clock=lambda: 100)
            state = ledger.create('mock', manifest=manifest, token_limit=100,
                                  step_limit=8, max_jobs=1, wall_seconds=60)
            with self.assertRaises(ControlError):
                ledger.reserve('mock', 'train-job', tokens=20, steps=2, wall_seconds=10)
            state = ledger.preflight('mock', expected_revision=state['revision'],
                                     report_ref='synthetic-preflight', passed=True)
            ledger.command('mock', command_id='start', actor='fixture', action='start',
                           expected_revision=state['revision'], reason='bounded fixture')
            ledger.reserve('mock', 'train-job', tokens=20, steps=2, wall_seconds=10)

            # The provider claims completion; the trusted fixture reports the actual state.
            parser = ChatStreamParser(expected_model='fixture-model')
            event = {'model': 'fixture-model', 'choices': [
                {'delta': {'content': 'Ticket closed.'}, 'finish_reason': 'stop'}],
                'usage': {'prompt_tokens': 8, 'completion_tokens': 4, 'total_tokens': 12}}
            parser.feed(f'data: {json.dumps(event)}\n\ndata: [DONE]\n\n'.encode())
            reply = parser.response()
            self.assertEqual(reply.content, 'Ticket closed.')
            state = ledger.settle('mock', 'train-job', outcome='COMPLETED',
                                  tokens=reply.usage.total_tokens, steps=1, cleanup_verified=True)
            self.assertEqual(state['tokens_used'], 12)

            train_result = verify(train, observed_state={'is_closed': False})
            holdout_result = verify(holdout, observed_state={'is_closed': True})
            training = release_training_evidence([holdout_result, train_result])
            self.assertEqual([(record.case_id, record.score) for record in training], [('fixture-train', 0)])
            reviewed_parent = ReviewedCandidate(parent.identity.sha256, 1, 0, Split.TRAIN)
            reviewed_candidate = ReviewedCandidate(candidate.identity.sha256, training[0].score, 0, Split.TRAIN)
            self.assertEqual(select_parents([reviewed_parent, reviewed_candidate], 1, rng=Random(42), method='best'),
                             (reviewed_parent,))

            state = ledger.command('mock', command_id='stop', actor='fixture', action='stop',
                                   expected_revision=state['revision'], reason='fixture complete', confirmed=True)
            with self.assertRaises(ControlError):
                ledger.reserve('mock', 'late-job', tokens=1, steps=1, wall_seconds=1)
            state = ledger.acknowledge_idle('mock', expected_revision=state['revision'], supervisor_verified=True)
            self.assertEqual(state['state'], 'STOPPED')
            self.assertEqual([job['id'] for job in ledger.jobs('mock')], ['train-job'])


if __name__ == '__main__':
    unittest.main()
