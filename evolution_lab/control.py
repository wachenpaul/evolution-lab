"""Trusted control ledger (P1 increment); does NOT launch or isolate any process.

Only a trusted host supervisor may call these methods or write this database.
The caller must enforce worker limits, authenticate commands and verify worker
shutdown/checkpoints independently. A ledger ACK is not a process-stop proof.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from contextlib import closing, contextmanager
from dataclasses import asdict
from pathlib import Path
from threading import Event, Lock
from typing import Callable

from .run_manifest import MAX_SAFE_INTEGER, RunManifest, encode_run_manifest


class ControlError(ValueError):
    """Rejected control operation; the transaction has not been applied."""


class WorkerCancellation(Event):
    """Combine an optional local signal with bounded ledger stop polling."""

    def __init__(self, ledger: 'ControlLedger', run_id: str, job_id: str, signal: Event | None = None):
        super().__init__()
        if signal is not None and not isinstance(signal, Event):
            raise ValueError('invalid worker cancellation event')
        self._ledger = ledger
        self._run_id = run_id
        self._job_id = job_id
        self._signal = signal
        self._next_probe = 0.0

    def is_set(self) -> bool:
        if super().is_set() or (self._signal is not None and self._signal.is_set()):
            return True
        now = time.monotonic()
        if now >= self._next_probe:
            self._next_probe = now + .05
            if not self._ledger.worker_may_continue(self._run_id, self._job_id):
                self.set()
                return True
        return False


WORKER_POLL_PATIENCE = 5.0
TERMINAL = frozenset({'STOPPED', 'COMPLETED', 'FAILED'})
ACTIVE = ('RUNNING', 'PAUSING', 'DRAINING', 'STOPPING')
SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY, manifest TEXT NOT NULL, manifest_hash TEXT NOT NULL,
  state TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0,
  token_limit INTEGER NOT NULL CHECK(token_limit > 0),
  step_limit INTEGER NOT NULL CHECK(step_limit > 0),
  max_jobs INTEGER NOT NULL CHECK(max_jobs > 0),
  wall_seconds INTEGER NOT NULL CHECK(wall_seconds > 0), deadline REAL,
  tokens_used INTEGER NOT NULL DEFAULT 0 CHECK(tokens_used >= 0),
  steps_used INTEGER NOT NULL DEFAULT 0 CHECK(steps_used >= 0),
  preflight_ref TEXT, checkpoint_ref TEXT, scheduler_slots INTEGER CHECK(scheduler_slots > 0)
);
CREATE TABLE IF NOT EXISTS jobs (
  run_id TEXT NOT NULL REFERENCES runs(id), id TEXT NOT NULL,
  status TEXT NOT NULL, tokens_reserved INTEGER NOT NULL,
  steps_reserved INTEGER NOT NULL, deadline REAL NOT NULL,
  tokens_used INTEGER, steps_used INTEGER, checkpoint_ref TEXT,
  PRIMARY KEY(run_id, id)
);
CREATE TABLE IF NOT EXISTS commands (
  run_id TEXT NOT NULL REFERENCES runs(id), id TEXT NOT NULL,
  signature TEXT NOT NULL, result TEXT NOT NULL, PRIMARY KEY(run_id,id)
);
CREATE TABLE IF NOT EXISTS events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL REFERENCES runs(id),
  at REAL NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS clock_guard (
  id INTEGER PRIMARY KEY CHECK(id=1), last_sample REAL NOT NULL
);
"""


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _name(value, label):
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ControlError(f'invalid {label}')
    return value


def _int(value, label, *, minimum=0, maximum=MAX_SAFE_INTEGER):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ControlError(f'invalid {label}')
    return value


class ControlLedger:
    """Transactional, single-database admission/accounting for a bounded run.

    Clock deadlines are admission hints, not hard process timers. The real
    supervisor must impose monotonic deadlines and independently cancel/reap
    children. Reopening a ledger never automatically restarts a worker.
    """

    def __init__(self, path: str | Path, *, clock: Callable[[], float] = time.time,
                 host_max_jobs: int = 8, host_token_cap: int = 2_000_000,
                 host_step_cap: int = 10_000, host_wall_cap: int = 86_400):
        self.path = str(path)
        if self.path == ':memory:':
            raise ControlError('a durable file database is required')
        self._clock = clock
        self._clock_lock = Lock()
        self._last_sample = 0
        self.host_max_jobs = _int(host_max_jobs, 'host_max_jobs', minimum=1, maximum=64)
        self.host_token_cap = _int(host_token_cap, 'host_token_cap', minimum=1)
        self.host_step_cap = _int(host_step_cap, 'host_step_cap', minimum=1)
        self.host_wall_cap = _int(host_wall_cap, 'host_wall_cap', minimum=1)
        with self._tx() as db:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version not in (0, 1, 2, 3):
                raise ControlError('unsupported control database schema')
            # Execute individually: executescript would implicitly commit.
            for statement in SCHEMA.split(';'):
                if statement.strip():
                    db.execute(statement)
            if version < 2:
                db.execute('''INSERT INTO clock_guard(id,last_sample)
                              SELECT 1,COALESCE(MAX(at),0) FROM events''')
            if version in (1, 2) and 'scheduler_slots' not in {
                row['name'] for row in db.execute('PRAGMA table_info(runs)')
            }:
                db.execute('ALTER TABLE runs ADD COLUMN scheduler_slots INTEGER CHECK(scheduler_slots > 0)')
            if version < 3:
                db.execute('PRAGMA user_version=3')

    def clock(self):
        try:
            value = self._clock()
        except Exception as exc:
            raise ControlError('host clock unavailable') from exc
        if type(value) not in (int, float) or not 0 <= value < 2**52:
            raise ControlError('invalid host clock')
        return value

    @contextmanager
    def _tx(self, *, write=True):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON')
            if not write:
                db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _clock_sample(self, db):
        persisted = db.execute('SELECT last_sample FROM clock_guard WHERE id=1').fetchone()[0]
        with self._clock_lock:
            self._last_sample = max(self._last_sample, persisted)
            try:
                now = self.clock()
            except ControlError:
                return self._last_sample, False
            if now < self._last_sample:
                return self._last_sample, False
            self._last_sample = now
            return now, True

    @contextmanager
    def _write(self):
        rejection = None
        with self._tx() as db:
            now, reliable = self._clock_sample(db)
            db.execute('UPDATE clock_guard SET last_sample=? WHERE id=1', (now,))
            # Retain the time observation even if the operation is rejected.
            # Otherwise a clock rollback can reopen an already expired deadline.
            db.execute('SAVEPOINT operation')
            try:
                yield db, now, reliable
            except ControlError as exc:
                db.execute('ROLLBACK TO operation')
                rejection = exc
            db.execute('RELEASE operation')
        if rejection is not None:
            raise rejection

    def _run(self, db, run_id):
        row = db.execute('SELECT * FROM runs WHERE id=?', (run_id,)).fetchone()
        if row is None:
            raise ControlError('unknown run')
        return row

    def _held(self, db, run_id):
        return db.execute("""SELECT COUNT(*) AS n,
            COALESCE(SUM(tokens_reserved),0) AS tokens,
            COALESCE(SUM(steps_reserved),0) AS steps FROM jobs
            WHERE run_id=? AND status IN ('ACTIVE','UNKNOWN')""", (run_id,)).fetchone()

    def _event(self, db, now, run_id, kind, payload):
        db.execute('INSERT INTO events(run_id,at,kind,payload) VALUES(?,?,?,?)',
                   (run_id, now, kind, _json(payload)))

    def _state(self, db, run_id, state, *, checkpoint=None):
        db.execute('UPDATE runs SET state=?,revision=revision+1,checkpoint_ref=? WHERE id=?',
                   (state, checkpoint, run_id))

    def _within_host(self, row):
        return (row['token_limit'] <= self.host_token_cap
                and row['step_limit'] <= self.host_step_cap
                and row['max_jobs'] <= self.host_max_jobs
                and row['wall_seconds'] <= self.host_wall_cap)

    def _slots(self, row):
        return min(row['scheduler_slots'] or row['max_jobs'], self.host_max_jobs)

    def _view(self, db, now, reliable, run_id):
        row = dict(self._run(db, run_id))
        held = self._held(db, run_id)
        row.update(active_or_unknown_jobs=held['n'], tokens_reserved=held['tokens'],
                   steps_reserved=held['steps'])
        row['manifest'] = json.loads(row['manifest'])
        row['schema_version'] = 1
        row['scheduler_slots'] = self._slots(row)
        row['clock_reliable'] = reliable
        row['expired_active_jobs'] = [r[0] for r in db.execute(
            "SELECT id FROM jobs WHERE run_id=? AND status IN ('ACTIVE','UNKNOWN') AND deadline<=? ORDER BY id",
            (run_id, now))]
        row['admission_open'] = (reliable and row['state'] == 'RUNNING'
                                 and self._within_host(row)
                                 and not row['expired_active_jobs']
                                 and now < row['deadline']
                                 and held['n'] < row['scheduler_slots']
                                 and row['tokens_used'] + held['tokens'] < min(row['token_limit'], self.host_token_cap)
                                 and row['steps_used'] + held['steps'] < min(row['step_limit'], self.host_step_cap))
        return row

    def create(self, run_id, *, manifest, token_limit, step_limit, max_jobs, wall_seconds):
        _name(run_id, 'run_id')
        token_limit = _int(token_limit, 'token_limit', minimum=1, maximum=self.host_token_cap)
        step_limit = _int(step_limit, 'step_limit', minimum=1, maximum=self.host_step_cap)
        max_jobs = _int(max_jobs, 'max_jobs', minimum=1, maximum=self.host_max_jobs)
        wall_seconds = _int(wall_seconds, 'wall_seconds', minimum=1, maximum=self.host_wall_cap)
        if type(manifest) is RunManifest:
            manifest = asdict(manifest)
            if manifest['budget'] != dict(token_limit=token_limit, step_limit=step_limit,
                                          max_jobs=max_jobs, wall_seconds=wall_seconds):
                raise ControlError('manifest budget must match run admission limits')
        if not isinstance(manifest, dict) or not manifest:
            raise ControlError('nonempty manifest required')
        # Only trusted metadata (no credentials or private traces) belongs here.
        try:
            serialized = encode_run_manifest(manifest)
        except (ValueError, TypeError) as exc:
            raise ControlError('invalid manifest') from exc
        if len(serialized.encode()) > 65536:
            raise ControlError('manifest too large')
        digest = hashlib.sha256(serialized.encode()).hexdigest()
        with self._write() as (db, now, reliable):
            if db.execute('SELECT 1 FROM runs WHERE id=?', (run_id,)).fetchone():
                raise ControlError('duplicate run')
            db.execute('''INSERT INTO runs(id,manifest,manifest_hash,state,token_limit,step_limit,max_jobs,wall_seconds)
                          VALUES(?,?,?,'DRAFT',?,?,?,?)''',
                       (run_id, serialized, digest, token_limit, step_limit, max_jobs, wall_seconds))
            self._event(db, now, run_id, 'run.created', {'manifest_hash': digest})
            return self._view(db, now, reliable, run_id)

    def view(self, run_id):
        with self._tx(write=False) as db:
            now, reliable = self._clock_sample(db)
            return self._view(db, now, reliable, run_id)

    def runs(self, *, after='', limit=100):
        _int(limit, 'limit', minimum=1, maximum=101)
        with self._tx(write=False) as db:
            now, reliable = self._clock_sample(db)
            ids = db.execute('SELECT id FROM runs WHERE id>? ORDER BY id LIMIT ?', (after, limit))
            return [self._view(db, now, reliable, row['id']) for row in ids]

    def preflight(self, run_id, *, expected_revision, report_ref, passed):
        """Record a trusted external preflight verdict; does not perform it."""
        _name(report_ref, 'report_ref')
        _int(expected_revision, 'expected_revision')
        if type(passed) is not bool:
            raise ControlError('passed must be boolean')
        with self._write() as (db, now, reliable):
            row = self._run(db, run_id)
            if row['revision'] != expected_revision or row['state'] not in ('DRAFT','PREFLIGHT','READY'):
                raise ControlError('stale revision or invalid preflight state')
            self._state(db, run_id, 'READY' if passed else 'PREFLIGHT')
            db.execute('UPDATE runs SET preflight_ref=? WHERE id=?', (report_ref, run_id))
            self._event(db, now, run_id, 'preflight.recorded', {'report_ref':report_ref,'passed':passed})
            return self._view(db, now, reliable, run_id)

    def adjust_scheduler(self, run_id, *, expected_revision, slots):
        """Adjust future job admissions within the original run and host ceilings."""
        _int(expected_revision, 'expected_revision')
        _int(slots, 'slots', minimum=1, maximum=64)
        with self._write() as (db, now, reliable):
            row = self._run(db, run_id)
            if row['revision'] != expected_revision or row['state'] in (*TERMINAL, 'RECOVERY_REQUIRED', 'STOPPING'):
                raise ControlError('stale revision or scheduler is closed')
            if slots > min(row['max_jobs'], self.host_max_jobs):
                raise ControlError('scheduler request exceeds immutable ceiling')
            db.execute('UPDATE runs SET scheduler_slots=?,revision=revision+1 WHERE id=?', (slots, run_id))
            self._event(db, now, run_id, 'scheduler.changed', {'slots': slots, 'revision': expected_revision + 1})
            return self._view(db, now, reliable, run_id)

    def _command_receipt(self, db, run_id, command_id, signature):
        prior = db.execute('SELECT signature,result FROM commands WHERE run_id=? AND id=?',
                           (run_id, command_id)).fetchone()
        if prior is not None:
            if prior['signature'] != signature:
                raise ControlError('command ID conflict')
            return json.loads(prior['result'])
        return None

    def command_receipt(self, run_id, *, command_id, actor, action, expected_revision,
                        reason, checkpoint_verified=False, confirmed=False):
        """Read a committed receipt without authorizing or applying new work."""
        signature = _json([actor, action, expected_revision, reason, checkpoint_verified, confirmed])
        with self._tx(write=False) as db:
            self._run(db, run_id)
            return self._command_receipt(db, run_id, command_id, signature)

    def command(self, run_id, *, command_id, actor, action, expected_revision,
                reason, checkpoint_verified=False, confirmed=False):
        """Apply an already-authorized command; duplicate IDs replay original ACK.

        ``checkpoint_verified`` must be supplied by the trusted supervisor, never
        directly by a browser/client or mutable worker.
        """
        for value, label in ((command_id,'command_id'),(actor,'actor'),(reason,'reason')):
            _name(value,label)
        _int(expected_revision, 'expected_revision')
        if type(checkpoint_verified) is not bool or type(confirmed) is not bool:
            raise ControlError('invalid confirmation')
        if action not in ('start','pause','drain','resume','stop','complete'):
            raise ControlError('unknown action')
        signature = _json([actor,action,expected_revision,reason,checkpoint_verified,confirmed])
        with self._write() as (db, now, reliable):
            row = self._run(db, run_id)
            prior = self._command_receipt(db, run_id, command_id, signature)
            if prior is not None:
                return prior
            if row['revision'] != expected_revision:
                raise ControlError('stale revision')
            state = row['state']
            held = self._held(db, run_id)
            checkpoint = None
            if action in ('start', 'resume') and not reliable:
                raise ControlError('host clock cannot authorize new work')
            if action == 'start' and state == 'READY' and row['preflight_ref']:
                if db.execute("SELECT 1 FROM runs WHERE id<>? AND state IN ('RUNNING','PAUSING','DRAINING','PAUSED','STOPPING','RECOVERY_REQUIRED') LIMIT 1",(run_id,)).fetchone():
                    raise ControlError('another run holds the host admission lease')
                if not self._within_host(row):
                    raise ControlError('manifest exceeds current host limits')
                db.execute('UPDATE runs SET deadline=? WHERE id=?',(now+row['wall_seconds'],run_id))
                target = 'RUNNING'
            elif action == 'pause' and state == 'RUNNING':
                target = 'PAUSING'
            elif action == 'drain' and state == 'RUNNING':
                target = 'DRAINING'
            elif action == 'resume' and state == 'PAUSED' and checkpoint_verified and row['checkpoint_ref'] and not held['n']:
                if (not self._within_host(row) or now >= row['deadline'] or row['tokens_used'] >= min(row['token_limit'],self.host_token_cap)
                    or row['steps_used'] >= min(row['step_limit'],self.host_step_cap)):
                    raise ControlError('no remaining budget')
                target = 'RUNNING'
            elif action == 'stop' and confirmed and state in (*ACTIVE,'PAUSED','RECOVERY_REQUIRED'):
                target = 'STOPPING'
            elif action == 'complete' and confirmed and state == 'RUNNING' and not held['n']:
                target = 'COMPLETED'
            else:
                raise ControlError('invalid transition or missing confirmation')
            self._state(db,run_id,target,checkpoint=checkpoint)
            ack = self._view(db, now, reliable, run_id)
            db.execute('INSERT INTO commands VALUES(?,?,?,?)',(run_id,command_id,signature,_json(ack)))
            self._event(db,now,run_id,'command.applied',{'id':command_id,'actor':actor,'action':action,'reason':reason,'revision':ack['revision'],'state':target})
            return ack

    def reserve(self, run_id, job_id, *, tokens, steps, wall_seconds):
        """Atomic admission: reserves the maximum job cost before any work."""
        _name(job_id,'job_id')
        tokens = _int(tokens,'tokens',minimum=1)
        steps = _int(steps,'steps',minimum=1)
        wall_seconds = _int(wall_seconds,'wall_seconds',minimum=1)
        with self._write() as (db, now, reliable):
            if not reliable:
                raise ControlError('host clock cannot authorize new work')
            row = self._run(db,run_id)
            held = self._held(db,run_id)
            deadline = now+wall_seconds
            if (row['state'] != 'RUNNING' or not self._within_host(row)
                    or now >= row['deadline'] or deadline > row['deadline']):
                raise ControlError('admission closed or wall deadline exceeds run')
            if db.execute("SELECT 1 FROM jobs WHERE run_id=? AND status IN ('ACTIVE','UNKNOWN') AND deadline<=? LIMIT 1",(run_id,now)).fetchone():
                raise ControlError('expired worker requires reconciliation')
            if held['n'] >= self._slots(row):
                raise ControlError('job capacity exhausted')
            if row['tokens_used']+held['tokens']+tokens > min(row['token_limit'],self.host_token_cap):
                raise ControlError('token budget exhausted')
            if row['steps_used']+held['steps']+steps > min(row['step_limit'],self.host_step_cap):
                raise ControlError('step budget exhausted')
            if db.execute('SELECT 1 FROM jobs WHERE run_id=? AND id=?',(run_id,job_id)).fetchone():
                raise ControlError('job ID already used; no implicit retry')
            db.execute("INSERT INTO jobs(run_id,id,status,tokens_reserved,steps_reserved,deadline) VALUES(?,?,'ACTIVE',?,?,?)",
                       (run_id,job_id,tokens,steps,deadline))
            db.execute('UPDATE runs SET revision=revision+1 WHERE id=?',(run_id,))
            self._event(db,now,run_id,'job.reserved',{'job_id':job_id,'tokens':tokens,'steps':steps,'deadline':deadline})
            return self._view(db, now, reliable, run_id)

    def settle(self, run_id, job_id, *, outcome, tokens=None, steps=None,
               cleanup_verified=False, checkpoint_ref=None):
        """Record only independently verified worker exit. Unknown usage charges full reservation.

        Overruns are recorded in full and force recovery if stop is not already
        underway. No automatic retry or promotion.
        """
        if cleanup_verified is not True:
            raise ControlError('worker cleanup must be independently verified')
        if outcome not in ('COMPLETED','FAILED','CANCELLED','CHECKPOINTED'):
            raise ControlError('invalid job outcome')
        if outcome == 'CHECKPOINTED':
            _name(checkpoint_ref,'checkpoint_ref')
        elif checkpoint_ref is not None:
            raise ControlError('checkpoint ref only for checkpointed job')
        with self._write() as (db, now, reliable):
            row = self._run(db,run_id)
            job = db.execute('SELECT * FROM jobs WHERE run_id=? AND id=?',(run_id,job_id)).fetchone()
            if job is None or job['status'] not in ('ACTIVE','UNKNOWN'):
                raise ControlError('unknown or already settled job')
            if job['status'] == 'UNKNOWN' and (outcome != 'CANCELLED' or tokens is not None or steps is not None):
                raise ControlError('uncertain jobs require conservative cancelled settlement')
            used_t = job['tokens_reserved'] if tokens is None else _int(tokens,'tokens')
            used_s = job['steps_reserved'] if steps is None else _int(steps,'steps')
            overrun = used_t > job['tokens_reserved'] or used_s > job['steps_reserved']
            db.execute('UPDATE jobs SET status=?,tokens_used=?,steps_used=?,checkpoint_ref=? WHERE run_id=? AND id=?',
                       (outcome,used_t,used_s,checkpoint_ref,run_id,job_id))
            db.execute('UPDATE runs SET tokens_used=tokens_used+?,steps_used=steps_used+?,revision=revision+1 WHERE id=?',
                       (used_t,used_s,run_id))
            self._event(db,now,run_id,'job.settled',{'job_id':job_id,'outcome':outcome,'tokens':used_t,'steps':used_s,
                                                'unknown_tokens':tokens is None,'unknown_steps':steps is None,'overrun':overrun})
            if overrun:
                if row['state'] != 'STOPPING':
                    self._state(db,run_id,'RECOVERY_REQUIRED')
                self._event(db,now,run_id,'budget.violation',{'job_id':job_id})
            return self._view(db, now, reliable, run_id)

    def acknowledge_idle(self, run_id, *, expected_revision, supervisor_verified, checkpoint_ref=None):
        """Confirm no active processes and, for pause/drain, a durable checkpoint."""
        if supervisor_verified is not True:
            raise ControlError('independent idle verification required')
        _int(expected_revision,'expected_revision')
        with self._write() as (db, now, reliable):
            row = self._run(db,run_id)
            if row['revision'] != expected_revision or self._held(db,run_id)['n']:
                raise ControlError('stale revision or unsettled jobs')
            if row['state'] in ('PAUSING','DRAINING'):
                _name(checkpoint_ref,'checkpoint_ref')
                target = 'PAUSED'
            elif row['state'] == 'STOPPING' and checkpoint_ref is None:
                target = 'STOPPED'
            else:
                raise ControlError('invalid idle acknowledgement')
            self._state(db,run_id,target,checkpoint=checkpoint_ref)
            self._event(db,now,run_id,'supervisor.idle_verified',{'state':target,'checkpoint_ref':checkpoint_ref})
            return self._view(db, now, reliable, run_id)

    def recover_after_crash(self, run_id):
        """Explicit host startup reconciliation; never restarts jobs automatically."""
        with self._write() as (db, now, reliable):
            row = self._run(db,run_id)
            if row['state'] not in (*ACTIVE,'RECOVERY_REQUIRED'):
                raise ControlError('run does not require active-worker recovery')
            db.execute("UPDATE jobs SET status='UNKNOWN' WHERE run_id=? AND status='ACTIVE'",(run_id,))
            self._state(db,run_id,'RECOVERY_REQUIRED')
            self._event(db,now,run_id,'recovery.required',{})
            return self._view(db, now, reliable, run_id)

    def mark_worker_uncertain(self, run_id, job_id, *, worker_ref=None):
        """Close admission and keep one job's reservation until cleanup is verified."""
        _name(job_id, 'job_id')
        if worker_ref is not None:
            _name(worker_ref, 'worker_ref')
        with self._write() as (db, now, reliable):
            run = self._run(db, run_id)
            job = db.execute('SELECT status FROM jobs WHERE run_id=? AND id=?', (run_id, job_id)).fetchone()
            if job is None or job['status'] not in ('ACTIVE', 'UNKNOWN'):
                raise ControlError('unknown or already settled job')
            if job['status'] == 'ACTIVE':
                db.execute("UPDATE jobs SET status='UNKNOWN' WHERE run_id=? AND id=?", (run_id, job_id))
                if run['state'] == 'STOPPING':
                    db.execute('UPDATE runs SET revision=revision+1 WHERE id=?', (run_id,))
                else:
                    self._state(db, run_id, 'RECOVERY_REQUIRED')
                self._event(db, now, run_id, 'job.recovery_required', {'job_id': job_id, 'worker_ref': worker_ref})
            return self._view(db, now, reliable, run_id)

    def worker_may_continue(self, run_id, job_id):
        """Fail-closed worker poll, independent of the management process.

        A ledger that another connection holds locked is waited for up to
        ``WORKER_POLL_PATIENCE`` seconds, so a brief write never cancels a worker.
        Any other database error, or a lock that outlasts the patience, stops it.
        """
        uri = Path(self.path).resolve().as_uri() + '?mode=ro'
        try:
            with closing(sqlite3.connect(uri, uri=True, timeout=WORKER_POLL_PATIENCE)) as db:
                row = db.execute(
                    'SELECT runs.state, jobs.status FROM runs JOIN jobs ON runs.id=jobs.run_id '
                    'WHERE runs.id=? AND jobs.id=?', (run_id, job_id),
                ).fetchone()
                return row in (('RUNNING', 'ACTIVE'), ('DRAINING', 'ACTIVE'))
        except sqlite3.Error:
            return False

    def jobs(self, run_id, *, after='', limit=None):
        if limit is not None:
            _int(limit, 'limit', minimum=1, maximum=101)
        with self._tx(write=False) as db:
            self._run(db,run_id)
            return [dict(row) for row in db.execute(
                'SELECT * FROM jobs WHERE run_id=? AND id>? ORDER BY id LIMIT ?',
                (run_id, after, -1 if limit is None else limit))]

    def events(self, run_id, *, after=0, limit=100):
        _int(after,'after')
        _int(limit,'limit',minimum=1,maximum=1000)
        with self._tx(write=False) as db:
            self._run(db,run_id)
            rows = db.execute('SELECT * FROM events WHERE run_id=? AND seq>? ORDER BY seq LIMIT ?',
                              (run_id,after,limit)).fetchall()
            return [dict(row,payload=json.loads(row['payload'])) for row in rows]
