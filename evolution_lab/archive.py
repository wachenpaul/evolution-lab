"""Trusted activity archive with typed previews and atomic content addressing.

Place this archive in a private, trusted directory outside candidate workspaces.
Only trusted archive callers append events, approve learning access or read raw
bytes. Management and training replay have separate per-run cursors.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path
from typing import Callable

from .artifacts import ArtifactInfo, ArtifactKind, validate_artifact
from .evaluation import Split
from .experience import ErrorClass, MAX_TRACE_STEPS, MAX_TRAINING_STEPS, Tool, ToolMetadata, ToolStep, Trace
from .run_manifest import MAX_SAFE_INTEGER, SHA256


MAX_BLOB_BYTES = 16 * 1024 * 1024
MAX_TOTAL_BLOB_BYTES = 4 * 1024 * 1024 * 1024
MAX_EVENTS = 1_000_000
MAX_PAGE = 200
_APPLICATION_ID = 0x454C4152
_SCHEMA_VERSION = 3
_LABEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}')


class ArchiveError(RuntimeError):
    """The archive operation could not be safely completed."""


class ActivityKind(Enum):
    RUN_STARTED = 'run_started'
    RUN_STOPPED = 'run_stopped'
    JOB_QUEUED = 'job_queued'
    JOB_STARTED = 'job_started'
    JOB_FINISHED = 'job_finished'
    JOB_FAILED = 'job_failed'
    JOB_CANCELLED = 'job_cancelled'
    TURN_STARTED = 'turn_started'
    TURN_FINISHED = 'turn_finished'
    TOOL_CALL = 'tool_call'
    TOOL_RESULT = 'tool_result'
    DIFF = 'diff'
    ARTIFACT = 'artifact'
    CHECKPOINT = 'checkpoint'
    ERROR = 'error'
    OBSERVER_SUMMARY = 'observer_summary'


_RUN_KINDS = {ActivityKind.RUN_STARTED, ActivityKind.RUN_STOPPED}
_TERMINAL_KINDS = {ActivityKind.JOB_FINISHED, ActivityKind.JOB_FAILED, ActivityKind.JOB_CANCELLED}
_JOB_KINDS = {ActivityKind.JOB_QUEUED, ActivityKind.JOB_STARTED, *_TERMINAL_KINDS}
_TURN_KINDS = {ActivityKind.TURN_STARTED, ActivityKind.TURN_FINISHED, ActivityKind.TOOL_CALL, ActivityKind.TOOL_RESULT}


def _integer(value, low=0, high=MAX_SAFE_INTEGER):
    return type(value) is int and low <= value <= high


def _label(value):
    return type(value) is str and _LABEL.fullmatch(value) is not None


@dataclass(frozen=True, slots=True)
class ArchiveLimits:
    max_blob_bytes: int = 1024 * 1024
    max_total_blob_bytes: int = 256 * 1024 * 1024
    max_events: int = 100_000

    def __post_init__(self):
        if (not _integer(self.max_blob_bytes, 1, MAX_BLOB_BYTES)
            or not _integer(self.max_total_blob_bytes, self.max_blob_bytes, MAX_TOTAL_BLOB_BYTES)
            or not _integer(self.max_events, 1, MAX_EVENTS)):
            raise ValueError('invalid activity archive limits')


@dataclass(frozen=True, slots=True)
class BlobRef:
    sha256: str
    size: int

    def __post_init__(self):
        if type(self.sha256) is not str or not SHA256.fullmatch(self.sha256) or not _integer(self.size, 0, MAX_BLOB_BYTES):
            raise ValueError('invalid activity blob reference')


@dataclass(frozen=True, slots=True)
class ActivityDraft:
    run_id: str
    kind: ActivityKind
    job_id: str | None = None
    turn_id: str | None = None
    generation_id: str | None = None
    step: int | None = None
    split: Split | None = None

    def __post_init__(self):
        if (not _label(self.run_id) or type(self.kind) is not ActivityKind
            or any(value is not None and not _label(value) for value in (self.job_id, self.turn_id, self.generation_id))
            or (self.split is not None and type(self.split) is not Split)
            or (self.job_id is None) != (self.split is None)
            or (self.turn_id is not None and self.job_id is None)
            or (self.step is not None and (not _integer(self.step) or self.turn_id is None))
            or (self.kind in _RUN_KINDS and self.job_id is not None)
            or (self.kind in _JOB_KINDS and (self.job_id is None or self.turn_id is not None))
            or (self.kind in _TURN_KINDS and self.turn_id is None)):
            raise ValueError('invalid activity provenance')


@dataclass(frozen=True, slots=True)
class ArchivedActivity:
    sequence: int
    occurred_at: float
    event: ActivityDraft
    blob: BlobRef | None


@dataclass(frozen=True, slots=True)
class ActivityPreview:
    cursor: int
    occurred_at: float
    run_id: str
    kind: ActivityKind
    job_id: str | None
    turn_id: str | None
    generation_id: str | None
    step: int | None
    split: Split | None


@dataclass(frozen=True, slots=True)
class ArchiveUsage:
    blob_bytes: int
    blobs: int
    events: int


@dataclass(frozen=True, slots=True)
class PublishedArtifact:
    id: int
    info: ArtifactInfo
    blob: BlobRef
    occurred_at: float
    job_id: str | None
    snapshot_sha256: str | None


_ARTIFACT_SCHEMA = """CREATE TABLE artifacts (
    sequence INTEGER PRIMARY KEY REFERENCES activities (sequence),
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    snapshot_sha256 TEXT
)"""

_EXPERIENCE_SCHEMA = """CREATE TABLE experience_steps (
    sequence INTEGER PRIMARY KEY REFERENCES activities (sequence),
    tool TEXT NOT NULL,
    seconds REAL NOT NULL,
    subject_sha256 TEXT,
    script_sha256 TEXT,
    error TEXT
)"""


_SCHEMA = (
    """CREATE TABLE blobs (
        sha256 TEXT PRIMARY KEY,
        size INTEGER NOT NULL CHECK (size >= 0),
        body BLOB NOT NULL CHECK (length(body) = size)
    )""",
    """CREATE TABLE jobs (
        run_id TEXT NOT NULL,
        job_id TEXT NOT NULL,
        split TEXT NOT NULL,
        terminal_sequence INTEGER,
        training_approved INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (run_id, job_id)
    )""",
    """CREATE TABLE activities (
        sequence INTEGER PRIMARY KEY,
        occurred_at REAL NOT NULL,
        run_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        job_id TEXT,
        turn_id TEXT,
        generation_id TEXT,
        step INTEGER,
        split TEXT,
        blob_sha256 TEXT REFERENCES blobs (sha256),
        management_cursor INTEGER,
        FOREIGN KEY (run_id, job_id) REFERENCES jobs (run_id, job_id),
        UNIQUE (run_id, management_cursor)
    )""",
    'CREATE INDEX activity_run_seq ON activities (run_id, sequence)',
    'CREATE INDEX activity_job_seq ON activities (run_id, job_id, sequence)',
    """CREATE TABLE training_publications (
        run_id TEXT NOT NULL,
        cursor INTEGER NOT NULL,
        sequence INTEGER NOT NULL UNIQUE REFERENCES activities (sequence),
        PRIMARY KEY (run_id, cursor)
    )""",
    """CREATE TABLE usage (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        blob_bytes INTEGER NOT NULL CHECK (blob_bytes >= 0),
        blobs INTEGER NOT NULL CHECK (blobs >= 0)
    )""",
    'INSERT INTO usage (id, blob_bytes, blobs) VALUES (1, 0, 0)',
    _ARTIFACT_SCHEMA,
    _EXPERIENCE_SCHEMA,
)

_VISIBLE_ARTIFACTS = '''SELECT a.management_cursor, a.occurred_at, a.job_id, b.sha256,
                              b.size, f.name, f.kind, f.snapshot_sha256
                       FROM artifacts f
                       JOIN activities a ON a.sequence = f.sequence
                       JOIN blobs b ON b.sha256 = a.blob_sha256
                       WHERE a.run_id = ? AND (a.split IS NULL OR a.split = ?)'''


def _published_artifact(row) -> PublishedArtifact:
    return PublishedArtifact(row['management_cursor'], ArtifactInfo(row['name'], ArtifactKind(row['kind'])),
                             BlobRef(row['sha256'], row['size']), row['occurred_at'], row['job_id'],
                             row['snapshot_sha256'])


def _draft(row):
    split = Split(row['split']) if row['split'] is not None else None
    return ActivityDraft(row['run_id'], ActivityKind(row['kind']), row['job_id'], row['turn_id'],
                         row['generation_id'], row['step'], split)


def _preview(row):
    event = _draft(row)
    return ActivityPreview(row['cursor'], row['occurred_at'], event.run_id, event.kind, event.job_id,
                           event.turn_id, event.generation_id, event.step, event.split)


def _pagination(run_id, after, limit):
    if not _label(run_id) or not _integer(after) or not _integer(limit, 1, MAX_PAGE):
        raise ValueError('invalid activity run, cursor or page limit')


class ActivityArchive:
    """Single SQLite WAL database with immutable events and content-addressed blobs."""

    DATABASE = 'activity.sqlite3'

    def __init__(self, data_dir: str | Path, *, limits: ArchiveLimits = ArchiveLimits(),
                 clock: Callable[[], float] = time.time):
        if type(limits) is not ArchiveLimits or not callable(clock):
            raise ValueError('invalid activity archive settings')
        self._limits = limits
        self._clock = clock
        self._directory = Path(os.path.abspath(data_dir))
        self._path = self._directory / self.DATABASE
        try:
            self._check_paths()
            try:
                fd = os.open(self._path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                pass
            else:
                os.close(fd)
        except OSError as error:
            raise ArchiveError('activity directory unavailable') from error

        with self._transaction(write=True) as db:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            app_id = db.execute('PRAGMA application_id').fetchone()[0]
            if version == 0 and app_id == 0:
                if db.execute('SELECT 1 FROM sqlite_master LIMIT 1').fetchone():
                    raise ArchiveError('activity storage is occupied by a different database')
                for statement in _SCHEMA:
                    db.execute(statement)
                db.execute(f'PRAGMA application_id = {_APPLICATION_ID}')
                db.execute(f'PRAGMA user_version = {_SCHEMA_VERSION}')
            elif app_id == _APPLICATION_ID and version in (1, 2):
                if version == 1:
                    db.execute(_ARTIFACT_SCHEMA)
                db.execute(_EXPERIENCE_SCHEMA)
                db.execute(f'PRAGMA user_version = {_SCHEMA_VERSION}')
            elif (app_id, version) != (_APPLICATION_ID, _SCHEMA_VERSION):
                raise ArchiveError('unrecognized activity archive schema')

        with self._connection() as db:
            if db.execute('PRAGMA journal_mode = WAL').fetchone()[0] != 'wal':
                raise ArchiveError('activity storage requires WAL support')

    def _check_paths(self):
        if self._directory.resolve(strict=True) != self._directory or not self._directory.is_dir():
            raise ArchiveError('activity directory must be a real trusted directory')
        for suffix in ('', '-journal', '-wal', '-shm'):
            path = self._directory / (self.DATABASE + suffix)
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ArchiveError('activity storage path collides with a link or non-regular file')

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        try:
            self._check_paths()
            db = sqlite3.connect(self._path, isolation_level=None, timeout=5)
            try:
                db.row_factory = sqlite3.Row
                db.execute('PRAGMA foreign_keys = ON')
                db.execute('PRAGMA synchronous = FULL')
                yield db
            finally:
                db.close()
        except (sqlite3.DatabaseError, OSError) as error:
            raise ArchiveError('activity storage access failed') from error

    @contextmanager
    def _transaction(self, *, write=False) -> Iterator[sqlite3.Connection]:
        with self._connection() as db:
            if not write:
                db.execute('PRAGMA query_only = ON')
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            try:
                yield db
            except BaseException:
                db.rollback()
                raise
            else:
                db.commit()

    @staticmethod
    def _read_verified_blob(db, blob):
        sizes = db.execute('SELECT size, length(body) FROM blobs WHERE sha256 = ?', (blob.sha256,)).fetchone()
        if sizes is None or sizes[0] != blob.size or sizes[1] != blob.size:
            raise ArchiveError('missing or inconsistent activity blob reference')
        body = db.execute('SELECT body FROM blobs WHERE sha256 = ?', (blob.sha256,)).fetchone()[0]
        if type(body) is not bytes or hashlib.sha256(body).hexdigest() != blob.sha256:
            raise ArchiveError('activity blob integrity check failed')
        return body

    def _publish_blob(self, db, payload):
        if payload is None:
            return None
        if type(payload) is BlobRef:
            self._read_verified_blob(db, payload)
            return payload
        if type(payload) is not bytes or len(payload) > self._limits.max_blob_bytes:
            raise ArchiveError('activity payload must be bounded immutable bytes or a blob reference')
        blob = BlobRef(hashlib.sha256(payload).hexdigest(), len(payload))
        existing = db.execute('SELECT 1 FROM blobs WHERE sha256 = ?', (blob.sha256,)).fetchone()
        if existing:
            if self._read_verified_blob(db, blob) != payload:
                raise ArchiveError('activity blob hash collision')
            return blob
        used = db.execute('SELECT blob_bytes FROM usage WHERE id = 1').fetchone()[0]
        if used + blob.size > self._limits.max_total_blob_bytes:
            raise ArchiveError('activity blob quota exceeded')
        db.execute('INSERT INTO blobs (sha256, size, body) VALUES (?, ?, ?)', (blob.sha256, blob.size, payload))
        db.execute('UPDATE usage SET blob_bytes = blob_bytes + ?, blobs = blobs + 1 WHERE id = 1', (blob.size,))
        return blob

    @staticmethod
    def _bind_job(db, event):
        if event.job_id is None:
            return
        key = (event.run_id, event.job_id)
        db.execute('INSERT OR IGNORE INTO jobs (run_id, job_id, split) VALUES (?, ?, ?)', (*key, event.split.value))
        job = db.execute('SELECT split, terminal_sequence FROM jobs WHERE run_id = ? AND job_id = ?', key).fetchone()
        if job['split'] != event.split.value:
            raise ArchiveError('activity job split disagrees with archived provenance')
        if job['terminal_sequence'] is not None and event.kind not in (ActivityKind.OBSERVER_SUMMARY, ActivityKind.ERROR):
            raise ArchiveError('activity job is already terminal')

    def append(self, event: ActivityDraft, *, payload: bytes | BlobRef | None = None,
               artifact: ArtifactInfo | None = None, experience: ToolMetadata | None = None) -> ArchivedActivity:
        """Publish one bounded event and its referenced blob in a single transaction."""
        if type(event) is not ActivityDraft:
            raise ValueError('typed activity draft required')
        if artifact is not None and (type(artifact) is not ArtifactInfo or payload is None
                                     or event.kind not in (ActivityKind.ARTIFACT, ActivityKind.DIFF)):
            raise ValueError('artifact publication requires a typed artifact and an artifact event')
        if experience is not None and (type(experience) is not ToolMetadata or event.kind is not ActivityKind.TOOL_RESULT):
            raise ValueError('experience metadata requires a trusted tool result')
        occurred_at = self._clock()
        if type(occurred_at) not in (int, float) or not 0 <= occurred_at <= MAX_SAFE_INTEGER:
            raise ArchiveError('activity clock returned an invalid timestamp')
        occurred_at = float(occurred_at)
        with self._transaction(write=True) as db:
            sequence = db.execute('SELECT COALESCE(MAX(sequence), 0) + 1 FROM activities').fetchone()[0]
            if sequence > self._limits.max_events:
                raise ArchiveError('activity event quota exceeded')
            self._bind_job(db, event)
            blob = self._publish_blob(db, payload)
            cursor = None
            if event.split in (None, Split.TRAIN):
                cursor = db.execute('SELECT COALESCE(MAX(management_cursor), 0) + 1 '
                                    'FROM activities WHERE run_id = ?', (event.run_id,)).fetchone()[0]
            db.execute('''INSERT INTO activities (sequence, occurred_at, run_id, kind, job_id, turn_id, generation_id,
                                             step, split, blob_sha256, management_cursor)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                       (sequence, occurred_at, event.run_id, event.kind.value, event.job_id, event.turn_id,
                        event.generation_id, event.step, event.split.value if event.split else None,
                        blob.sha256 if blob else None, cursor))
            if event.kind in _TERMINAL_KINDS:
                db.execute('UPDATE jobs SET terminal_sequence = ? WHERE run_id = ? AND job_id = ?',
                           (sequence, event.run_id, event.job_id))
            if artifact is not None:
                body = payload if type(payload) is bytes else self._read_verified_blob(db, blob)
                digest = validate_artifact(artifact, body)
                db.execute('INSERT INTO artifacts VALUES (?, ?, ?, ?)',
                           (sequence, artifact.name, artifact.kind.value, digest))
            if experience is not None:
                db.execute('INSERT INTO experience_steps VALUES (?, ?, ?, ?, ?, ?)',
                           (sequence, experience.tool.value, experience.wall_seconds, experience.subject_sha256,
                            experience.script_sha256, experience.error.value if experience.error else None))
        return ArchivedActivity(sequence, occurred_at, event, blob)

    def artifacts(self, run_id: str, *, after: int = 0, limit: int = 100) -> tuple[PublishedArtifact, ...]:
        _pagination(run_id, after, limit)
        with self._transaction() as db:
            rows = db.execute(_VISIBLE_ARTIFACTS + ' AND a.management_cursor > ? ORDER BY a.management_cursor LIMIT ?',
                              (run_id, Split.TRAIN.value, after, limit))
            return tuple(_published_artifact(row) for row in rows)

    def read_artifact(self, run_id: str, artifact_id: int) -> tuple[PublishedArtifact, bytes] | None:
        _pagination(run_id, artifact_id, 1)
        with self._transaction() as db:
            row = db.execute(_VISIBLE_ARTIFACTS + ' AND a.management_cursor = ?',
                             (run_id, Split.TRAIN.value, artifact_id)).fetchone()
            if row is None:
                return None
            artifact = _published_artifact(row)
            return artifact, self._read_verified_blob(db, artifact.blob)

    def read_run_report(self, run_id: str, name: str) -> tuple[PublishedArtifact, bytes] | None:
        """Find one reviewed run-level text report, with no job-scoped artifacts."""
        _pagination(run_id, 0, 1)
        ArtifactInfo(name, ArtifactKind.TEXT)
        with self._transaction() as db:
            rows = db.execute(_VISIBLE_ARTIFACTS + ' AND a.split IS NULL AND a.job_id IS NULL'
                              ' AND f.name = ? AND f.kind = ? LIMIT 2',
                              (run_id, Split.TRAIN.value, name, ArtifactKind.TEXT.value)).fetchall()
            if not rows:
                return None
            if len(rows) != 1 or rows[0]['size'] > 256 * 1024:
                raise ArchiveError('run report identity is ambiguous or oversized')
            report = _published_artifact(rows[0])
            return report, self._read_verified_blob(db, report.blob)

    def replay(self, run_id: str, *, after: int = 0, limit: int = 100) -> tuple[ActivityPreview, ...]:
        """Replay safe management metadata with a per-run cursor and no held splits."""
        _pagination(run_id, after, limit)
        with self._transaction() as db:
            rows = db.execute('''SELECT *, management_cursor AS cursor FROM activities
                                 WHERE run_id = ? AND management_cursor > ? AND (split IS NULL OR split = ?)
                                 ORDER BY management_cursor LIMIT ?''', (run_id, after, Split.TRAIN.value, limit))
            return tuple(_preview(row) for row in rows)

    def approve_training(self, run_id: str, job_id: str) -> None:
        """Publish a terminal training job's immutable prefix to the training projection."""
        if not _label(run_id) or not _label(job_id):
            raise ValueError('invalid training publication provenance')
        with self._transaction(write=True) as db:
            job = db.execute('SELECT * FROM jobs WHERE run_id = ? AND job_id = ?', (run_id, job_id)).fetchone()
            if job is None or job['split'] != Split.TRAIN.value or job['terminal_sequence'] is None:
                raise ArchiveError('only terminal training activity can be approved for learning')
            if job['training_approved']:
                return
            cursor = db.execute('SELECT COALESCE(MAX(cursor), 0) FROM training_publications WHERE run_id = ?',
                                (run_id,)).fetchone()[0]
            db.execute('''INSERT INTO training_publications (run_id, cursor, sequence)
                          SELECT run_id, ? + ROW_NUMBER() OVER (ORDER BY sequence), sequence
                          FROM activities WHERE run_id = ? AND job_id = ? AND split = ? AND sequence <= ?''',
                       (cursor, run_id, job_id, Split.TRAIN.value, job['terminal_sequence']))
            db.execute('UPDATE jobs SET training_approved = 1 WHERE run_id = ? AND job_id = ?', (run_id, job_id))

    def replay_training(self, run_id: str, *, after: int = 0, limit: int = 100) -> tuple[ActivityPreview, ...]:
        """Replay approved train metadata in publication order, without raw references."""
        _pagination(run_id, after, limit)
        with self._transaction() as db:
            rows = db.execute('''SELECT a.*, p.cursor FROM training_publications p
                                 JOIN activities a ON a.sequence = p.sequence
                                 WHERE p.run_id = ? AND p.cursor > ? AND a.split = ?
                                 ORDER BY p.cursor LIMIT ?''', (run_id, after, Split.TRAIN.value, limit))
            return tuple(_preview(row) for row in rows)

    def trusted_replay(self, run_id: str, *, after: int = 0, limit: int = 100) -> tuple[ArchivedActivity, ...]:
        """Replay full event provenance and blob references for authorized archive operators."""
        _pagination(run_id, after, limit)
        with self._transaction() as db:
            rows = db.execute('''SELECT a.*, b.size AS blob_size FROM activities a
                                 LEFT JOIN blobs b ON b.sha256 = a.blob_sha256
                                 WHERE a.run_id = ? AND a.sequence > ? ORDER BY a.sequence LIMIT ?''',
                              (run_id, after, limit))
            return tuple(ArchivedActivity(row['sequence'], row['occurred_at'], _draft(row),
                                          BlobRef(row['blob_sha256'], row['blob_size']) if row['blob_sha256'] else None)
                         for row in rows)

    def read_blob(self, blob: BlobRef) -> bytes:
        """Read and verify a raw blob on the trusted side."""
        if type(blob) is not BlobRef:
            raise ValueError('typed activity blob reference required')
        with self._transaction() as db:
            return self._read_verified_blob(db, blob)

    def approved_traces(self, run_id: str, *, limit: int = 50) -> tuple[Trace, ...]:
        """Build bounded, read-only experience input from published training metadata."""
        _pagination(run_id, 0, limit)
        traces = []
        counted = 0
        with self._transaction() as db:
            jobs = db.execute('''SELECT j.job_id FROM jobs j
                WHERE j.run_id=? AND j.split=? AND j.training_approved=1
                AND EXISTS (SELECT 1 FROM activities a JOIN experience_steps e ON a.sequence=e.sequence
                            WHERE a.run_id=j.run_id AND a.job_id=j.job_id)
                ORDER BY j.terminal_sequence DESC LIMIT ?''', (run_id, Split.TRAIN.value, limit))
            for job in jobs:
                rows = db.execute('''SELECT p.cursor, e.tool, e.seconds, e.subject_sha256, e.script_sha256, e.error
                    FROM training_publications p JOIN activities a ON a.sequence=p.sequence
                    LEFT JOIN experience_steps e ON a.sequence=e.sequence
                    WHERE p.run_id=? AND a.split=? AND a.job_id=? AND a.kind=? ORDER BY p.cursor LIMIT ?''',
                    (run_id, Split.TRAIN.value, job['job_id'], ActivityKind.TOOL_RESULT.value, MAX_TRACE_STEPS + 1)).fetchall()
                if not rows or len(rows) > MAX_TRACE_STEPS or any(row['tool'] is None for row in rows):
                    continue
                if counted + len(rows) > MAX_TRAINING_STEPS:
                    break
                steps = tuple(ToolStep(row['cursor'], Tool(row['tool']), row['seconds'], row['subject_sha256'],
                                       row['script_sha256'], ErrorClass(row['error']) if row['error'] else None)
                              for row in rows)
                content = [1, run_id, job['job_id'], [asdict(step) for step in steps]]
                encoded = json.dumps(content, sort_keys=True, separators=(',', ':'), default=lambda item: item.value)
                digest = hashlib.sha256(encoded.encode('ascii')).hexdigest()
                traces.append(Trace(digest, Split.TRAIN, True, steps))
                counted += len(steps)
        return tuple(traces)

    def usage(self) -> ArchiveUsage:
        """Return trusted archive accounting across all splits."""
        with self._transaction() as db:
            blob_bytes, blobs = db.execute('SELECT blob_bytes, blobs FROM usage WHERE id = 1').fetchone()
            events = db.execute('SELECT COALESCE(MAX(sequence), 0) FROM activities').fetchone()[0]
        return ArchiveUsage(blob_bytes, blobs, events)
