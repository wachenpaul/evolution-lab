import concurrent.futures
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from evolution_lab.control import ControlLedger, ControlError


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'control.db'
        self.now = 100.0
        self.ledger = ControlLedger(self.path, clock=lambda:self.now, host_max_jobs=4,
                                    host_token_cap=100, host_step_cap=20, host_wall_cap=100)
        self.ledger.create('r',manifest={'model':'synthetic-test'},token_limit=100,
                           step_limit=20,max_jobs=4,wall_seconds=100)
        self.count = 0

    def view(self):
        return self.ledger.view('r')

    def cmd(self, action, **kwargs):
        self.count += 1
        return self.ledger.command('r',command_id=f'c{self.count}',actor='operator',action=action,
                                   expected_revision=self.view()['revision'],reason='test',**kwargs)

    def ready(self):
        return self.ledger.preflight('r',expected_revision=self.view()['revision'],report_ref='test-report',passed=True)

    def start(self):
        self.ready()
        return self.cmd('start')

    def reserve(self, job='j', tokens=20, steps=3, wall_seconds=10):
        return self.ledger.reserve('r',job,tokens=tokens,steps=steps,wall_seconds=wall_seconds)

    def settle(self, job='j', **kwargs):
        return self.ledger.settle('r',job,cleanup_verified=True,**kwargs)

    def idle(self, checkpoint=None):
        return self.ledger.acknowledge_idle('r',expected_revision=self.view()['revision'],
                                            supervisor_verified=True,checkpoint_ref=checkpoint)

    def test_requires_preflight(self):
        with self.assertRaises(ControlError): self.cmd('start')
        self.ledger.preflight('r',expected_revision=0,report_ref='fail',passed=False)
        with self.assertRaises(ControlError): self.cmd('start')
        self.assertEqual(self.start()['state'],'RUNNING')

    def test_manifest_stable_and_limits(self):
        digest=self.view()['manifest_hash']
        self.start(); self.reserve(); self.settle(outcome='COMPLETED',tokens=3,steps=2)
        self.assertEqual(self.view()['manifest_hash'],digest)
        with self.assertRaises(ControlError):
            self.ledger.create('x',manifest={'test':1},token_limit=101,step_limit=1,max_jobs=1,wall_seconds=1)

    def test_idempotent_ack(self):
        self.ready(); args=dict(command_id='start',actor='operator',action='start',expected_revision=1,reason='test')
        first=self.ledger.command('r',**args)
        self.reserve()
        self.assertEqual(self.ledger.command('r',**args),first)
        with self.assertRaises(ControlError): self.ledger.command('r',**dict(args,reason='changed'))

    def test_stale_command(self):
        self.start()
        with self.assertRaises(ControlError):
            self.ledger.command('r',command_id='bad',actor='op',action='pause',expected_revision=0,reason='test')
        self.assertEqual(self.view()['state'],'RUNNING')

    def test_parallel_reservations_atomic(self):
        self.start(); barrier=threading.Barrier(8)
        def attempt(i):
            barrier.wait()
            try: self.reserve(str(i),tokens=30,steps=4); return True
            except ControlError: return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(attempt,range(8))),3)
        self.assertEqual(self.view()['tokens_reserved'],90)
        self.assertEqual(self.view()['steps_reserved'],12)

    def test_slots_cap(self):
        self.start()
        for i in range(4): self.reserve(str(i),tokens=1,steps=1)
        with self.assertRaises(ControlError): self.reserve('fifth',tokens=1,steps=1)

    def test_steps_cap(self):
        self.start(); self.reserve(steps=20)
        with self.assertRaises(ControlError): self.reserve('other',steps=1)

    def test_release_unused_reservation(self):
        self.start(); self.reserve(tokens=100,steps=20)
        self.assertFalse(self.view()['admission_open'])
        self.settle(outcome='COMPLETED',tokens=10,steps=2)
        self.assertEqual(self.view()['tokens_used'],10)
        self.assertEqual(self.view()['tokens_reserved'],0)
        self.reserve('next',tokens=90,steps=18)

    def test_missing_usage_conservative(self):
        self.start(); self.reserve(tokens=30,steps=5); self.settle(outcome='FAILED')
        self.assertEqual(self.view()['tokens_used'],30)
        self.assertEqual(self.view()['steps_used'],5)

    def test_overrun_not_hidden(self):
        self.start(); self.reserve(tokens=10); self.settle(outcome='FAILED',tokens=12,steps=1)
        self.assertEqual(self.view()['tokens_used'],12)
        self.assertEqual(self.view()['state'],'RECOVERY_REQUIRED')
        with self.assertRaises(ControlError): self.reserve('other')

    def test_overrun_while_stopping_keeps_cleanup_pending(self):
        self.start()
        self.reserve(tokens=10)
        self.cmd('stop', confirmed=True)
        settled = self.settle(outcome='CANCELLED', tokens=12)
        self.assertEqual(settled['tokens_used'], 12)
        self.assertEqual(settled['state'], 'STOPPING')
        self.assertIn('budget.violation', [e['kind'] for e in self.ledger.events('r')])
        self.assertEqual(self.idle()['state'], 'STOPPED')

    def test_no_double_settle_or_reuse(self):
        self.start(); self.reserve(); self.settle(outcome='CANCELLED')
        with self.assertRaises(ControlError): self.settle(outcome='CANCELLED')
        with self.assertRaises(ControlError): self.reserve()

    def test_pause_no_admission_and_ack(self):
        self.start(); self.reserve(); self.assertEqual(self.cmd('pause')['state'],'PAUSING')
        with self.assertRaises(ControlError): self.reserve('new')
        with self.assertRaises(ControlError): self.idle('ckpt')
        self.settle(outcome='CHECKPOINTED',tokens=1,steps=1,checkpoint_ref='job-checkpoint')
        self.assertEqual(self.idle('ckpt')['state'],'PAUSED')
        with self.assertRaises(ControlError): self.cmd('resume')
        self.assertEqual(self.cmd('resume',checkpoint_verified=True)['state'],'RUNNING')

    def test_drain(self):
        self.start(); self.reserve(); self.cmd('drain')
        with self.assertRaises(ControlError): self.reserve('next')
        self.settle(outcome='COMPLETED',tokens=2,steps=1)
        self.assertEqual(self.idle('drain-checkpoint')['state'],'PAUSED')

    def test_stop_requires_confirmation_and_cleanup(self):
        self.start(); self.reserve()
        with self.assertRaises(ControlError): self.cmd('stop')
        self.assertEqual(self.cmd('stop',confirmed=True)['state'],'STOPPING')
        with self.assertRaises(ControlError): self.idle()
        with self.assertRaises(ControlError): self.ledger.settle('r','j',outcome='CANCELLED')
        self.settle(outcome='CANCELLED')
        self.assertEqual(self.idle()['state'],'STOPPED')
        with self.assertRaises(ControlError): self.cmd('resume',checkpoint_verified=True)

    def test_idle_without_proof(self):
        self.start(); self.cmd('pause')
        with self.assertRaises(ControlError):
            self.ledger.acknowledge_idle('r',expected_revision=self.view()['revision'],supervisor_verified=False,checkpoint_ref='ckpt')
        with self.assertRaises(ControlError): self.idle()

    def test_wall_deadline(self):
        self.start(); self.now=195
        with self.assertRaises(ControlError): self.reserve(wall_seconds=6)
        self.now=201
        self.assertFalse(self.view()['admission_open'])
        with self.assertRaises(ControlError): self.reserve()

    def test_resume_expired(self):
        self.start(); self.cmd('pause'); self.idle('ckpt'); self.now=201
        with self.assertRaises(ControlError): self.cmd('resume',checkpoint_verified=True)

    def test_restart_unknown_retains_budget(self):
        self.start(); self.reserve()
        # Explicit recovery by trusted supervisor, not on ordinary DB open.
        self.ledger=ControlLedger(self.path,clock=lambda:self.now)
        self.assertEqual(self.ledger.recover_after_crash('r')['state'],'RECOVERY_REQUIRED')
        self.assertEqual(self.view()['tokens_reserved'],20)
        self.assertEqual(self.ledger.jobs('r')[0]['status'],'UNKNOWN')
        with self.assertRaises(ControlError): self.reserve('new')
        with self.assertRaises(ControlError): self.settle(outcome='COMPLETED',tokens=1,steps=1)
        self.cmd('stop',confirmed=True)
        with self.assertRaises(ControlError): self.idle()
        self.settle(outcome='CANCELLED'); self.assertEqual(self.idle()['state'],'STOPPED')
        self.assertEqual(self.view()['tokens_used'],20)

    def test_single_campaign_host_lease(self):
        self.start(); self.ledger.create('other',manifest={'test':1},token_limit=10,step_limit=1,max_jobs=1,wall_seconds=10)
        self.ledger.preflight('other',expected_revision=0,report_ref='test',passed=True)
        args=dict(command_id='start',actor='op',action='start',expected_revision=1,reason='test')
        with self.assertRaises(ControlError): self.ledger.command('other',**args)
        self.cmd('stop',confirmed=True); self.idle()
        self.assertEqual(self.ledger.command('other',**args)['state'],'RUNNING')

    def test_event_replay_pagination(self):
        self.start(); self.reserve(); self.settle(outcome='COMPLETED')
        all_events=self.ledger.events('r')
        first=self.ledger.events('r',limit=2)
        self.assertEqual(first+self.ledger.events('r',after=first[-1]['seq']),all_events)
        self.assertEqual(len({e['seq'] for e in all_events}),len(all_events))

    def test_invalid_budget_values(self):
        self.start()
        for bad in (True,0,-1,1.1,'10'):
            with self.assertRaises(ControlError): self.reserve(tokens=bad)
        self.assertEqual(self.view()['active_or_unknown_jobs'],0)

    def test_stricter_reopened_host_closes_admission(self):
        self.start()
        self.ledger=ControlLedger(self.path,clock=lambda:self.now,host_wall_cap=50)
        self.assertFalse(self.view()['admission_open'])
        with self.assertRaises(ControlError): self.reserve()
        self.cmd('pause'); self.idle('ckpt')
        with self.assertRaises(ControlError): self.cmd('resume',checkpoint_verified=True)

    def test_deadline_is_visible_not_false_cleanup(self):
        self.start(); self.reserve(); self.now=111
        self.assertEqual(self.view()['expired_active_jobs'],['j'])
        self.assertFalse(self.view()['admission_open'])
        with self.assertRaises(ControlError): self.reserve('other')
        self.assertEqual(self.view()['active_or_unknown_jobs'],1)
        self.cmd('stop',confirmed=True)
        with self.assertRaises(ControlError): self.idle()

    def test_bad_clock_fails_closed(self):
        self.start(); self.now=float('nan')
        with self.assertRaises(ControlError): self.reserve()
        self.now=101
        self.assertEqual(self.view()['active_or_unknown_jobs'],0)

    def test_rejected_admission_cannot_reopen_after_rollback_and_restart(self):
        self.start()
        self.reserve(wall_seconds=10)
        self.now = 111
        with self.assertRaises(ControlError):
            self.reserve('expired', wall_seconds=1)

        self.now = 105
        self.ledger = ControlLedger(self.path, clock=lambda: self.now)
        self.assertFalse(self.view()['admission_open'])
        self.assertEqual(self.view()['expired_active_jobs'], ['j'])
        with self.assertRaises(ControlError):
            self.reserve('rolled-back', wall_seconds=1)
        self.assertEqual([job['id'] for job in self.ledger.jobs('r')], ['j'])

    def test_bad_clock_blocks_resume_and_allows_verified_stop(self):
        self.start()
        self.cmd('pause')
        self.idle('ckpt')
        self.now = 99
        with self.assertRaises(ControlError):
            self.cmd('resume', checkpoint_verified=True)
        self.now = float('nan')
        self.assertEqual(self.cmd('stop', confirmed=True)['state'], 'STOPPING')
        self.assertEqual(self.idle()['state'], 'STOPPED')
        self.assertEqual(self.ledger.events('r')[-1]['at'], 100)
        self.assertFalse(self.view()['clock_reliable'])

    def test_clock_exception_does_not_prevent_verified_cleanup(self):
        self.start()
        self.reserve()

        def unavailable_clock():
            raise OSError('clock unavailable')

        self.ledger = ControlLedger(self.path, clock=unavailable_clock)
        with self.assertRaises(ControlError):
            self.reserve('unavailable')
        self.cmd('stop', confirmed=True)
        self.settle(outcome='CANCELLED')
        self.assertEqual(self.idle()['state'], 'STOPPED')

    def test_read_observed_deadline_blocks_later_rolled_back_admission(self):
        self.start()
        self.reserve(wall_seconds=10)
        self.now = 111
        self.assertEqual(self.view()['expired_active_jobs'], ['j'])
        self.now = 105
        with self.assertRaises(ControlError):
            self.reserve('rolled-back', wall_seconds=1)
        self.ledger = ControlLedger(self.path, clock=lambda: self.now)
        self.assertFalse(self.view()['admission_open'])

    def test_readers_do_not_reserve_writer_lock(self):
        self.start()
        with sqlite3.connect(self.path, isolation_level=None) as writer:
            writer.execute('BEGIN IMMEDIATE')
            self.assertEqual(self.view()['state'], 'RUNNING')
            self.assertEqual(self.ledger.jobs('r'), [])
            self.assertEqual(self.ledger.events('r')[-1]['kind'], 'command.applied')

    def test_schema_one_migration_preserves_clock_history(self):
        self.start()
        self.now = 120
        self.reserve()
        with sqlite3.connect(self.path) as db:
            db.execute('DROP TABLE IF EXISTS clock_guard')
            db.execute('PRAGMA user_version=1')
        self.now = 110
        self.ledger = ControlLedger(self.path, clock=lambda: self.now)
        self.assertFalse(self.view()['admission_open'])
        with self.assertRaises(ControlError):
            self.reserve('rolled-back')
        self.assertEqual(self.ledger.events('r')[-1]['at'], 120)

    def test_completion_requires_confirmation(self):
        self.start()
        with self.assertRaises(ControlError): self.cmd('complete')
        self.assertEqual(self.cmd('complete',confirmed=True)['state'],'COMPLETED')
        with self.assertRaises(ControlError): self.cmd('start')

    def test_worker_poll_waits_out_a_brief_ledger_lock(self):
        self.start(); self.reserve()
        locked, release = threading.Event(), threading.Event()

        def hold():
            holder = sqlite3.connect(self.path, isolation_level=None)
            holder.execute('BEGIN EXCLUSIVE')
            locked.set(); release.wait(5)
            holder.execute('COMMIT'); holder.close()

        thread = threading.Thread(target=hold); thread.start()
        self.assertTrue(locked.wait(5))
        threading.Timer(.3, release.set).start()
        self.assertTrue(self.ledger.worker_may_continue('r', 'j'))
        thread.join(5)

    def test_worker_poll_stops_on_a_lasting_lock_or_a_stop(self):
        from evolution_lab import control
        self.start(); self.reserve()
        holder = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(holder.close)
        holder.execute('BEGIN EXCLUSIVE')
        original = control.WORKER_POLL_PATIENCE
        control.WORKER_POLL_PATIENCE = .1
        self.addCleanup(setattr, control, 'WORKER_POLL_PATIENCE', original)
        self.assertFalse(self.ledger.worker_may_continue('r', 'j'))
        holder.execute('COMMIT')
        self.assertTrue(self.ledger.worker_may_continue('r', 'j'))
        self.cmd('stop', confirmed=True)
        self.assertFalse(self.ledger.worker_may_continue('r', 'j'))


if __name__ == '__main__': unittest.main()
