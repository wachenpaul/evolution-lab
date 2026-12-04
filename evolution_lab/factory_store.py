"""Durable operation journal for the trusted offline benchmark factory.

Only the authenticated operator service should open this dedicated database.
It records review metadata and digests. Private benchmark material remains in
the trusted verifier and archive. No operation publishes cases or runs agents.
"""

from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, field
import hashlib
import json
from pathlib import Path
import sqlite3

from .curriculum import BenchmarkDraft, BenchmarkFactory, FactoryDecision, FactoryRecord, FactoryValidation
from .run_manifest import MAX_SAFE_INTEGER


_VERSION = 1
_APPLICATION_ID = 0x454C4641
_ROOT_DIGEST = '0' * 64
_MAX_PAYLOAD = 8192
_OPERATIONS = {
    'submit': (BenchmarkDraft, BenchmarkFactory.submit),
    'record_validation': (FactoryValidation, BenchmarkFactory.record_validation),
    'decide': (FactoryDecision, BenchmarkFactory.decide),
}


class FactoryStoreError(ValueError):
    """The offline review transaction could not safely complete."""


@dataclass(frozen=True, slots=True)
class FactorySnapshot:
    revision: int
    records: tuple[FactoryRecord, ...]
    eligible: tuple[BenchmarkDraft, ...]
    schema_version: int = field(default=_VERSION, init=False)


@dataclass(frozen=True, slots=True)
class FactoryChange:
    revision: int
    record: FactoryRecord
    schema_version: int = field(default=_VERSION, init=False)


@dataclass(frozen=True, slots=True)
class _Retry:
    operation: str
    payload: str
    result: FactoryChange


def _json(data: object) -> str:
    return json.dumps(data, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False)


def _command_id(value: str | None) -> None:
    if value is not None and (type(value) is not str or not value.strip() or len(value) > 160
                              or not value.isprintable()):
        raise FactoryStoreError('invalid factory command ID')


def _encode(operation: str, item: BenchmarkDraft | FactoryValidation | FactoryDecision) -> str:
    if type(item) is not _OPERATIONS[operation][0]:
        raise FactoryStoreError('expected a typed factory operation')
    encoded = _json(asdict(item))
    if len(encoded) > _MAX_PAYLOAD:
        raise FactoryStoreError('factory operation exceeds payload limit')
    return encoded


def _decode(operation: str, payload: str) -> BenchmarkDraft | FactoryValidation | FactoryDecision:
    if operation not in _OPERATIONS or type(payload) is not str or len(payload) > _MAX_PAYLOAD:
        raise ValueError('invalid persisted factory operation')
    fields = json.loads(payload)
    if type(fields) is not dict:
        raise ValueError('invalid factory operation payload')
    if operation == 'submit':
        fields.pop('sha256', None)  # Derived by BenchmarkDraft and checked in canonical re-encoding.
    value = _OPERATIONS[operation][0](**fields)
    if _encode(operation, value) != payload:
        raise ValueError('factory operation is not canonical')
    return value


def _digest(previous: str, revision: int, operation: str, payload: str, command_id: str | None) -> str:
    return hashlib.sha256(_json((_VERSION, previous, revision, operation, payload, command_id)).encode('ascii')).hexdigest()


class FactoryStore:
    """Replay validated transitions under SQLite transactions with revision CAS.

    A dedicated file belongs in a protected operator directory. Checksums catch
    inconsistent persisted state. The file's integrity against privileged edits
    comes from the host filesystem trust boundary.
    """

    def __init__(self, path: str | Path) -> None:
        if not isinstance(path, (str, Path)) or not str(path) or str(path) == ':memory:':
            raise FactoryStoreError('a dedicated factory database file is required')
        self._path = Path(path).absolute()
        with self._transaction(write=True) as db:
            app_id = db.execute('PRAGMA application_id').fetchone()[0]
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if app_id == version == 0 and not db.execute(
                "SELECT 1 FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' LIMIT 1"
            ).fetchone():
                db.execute('''CREATE TABLE factory_head (
                    id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision>=0),
                    tip TEXT NOT NULL CHECK(length(tip)=64))''')
                db.execute('''CREATE TABLE factory_events (
                    revision INTEGER PRIMARY KEY CHECK(revision>0), operation TEXT NOT NULL,
                    payload TEXT NOT NULL CHECK(length(payload)<=8192), command_id TEXT UNIQUE,
                    digest TEXT NOT NULL CHECK(length(digest)=64))''')
                db.execute('INSERT INTO factory_head VALUES (1,0,?)', (_ROOT_DIGEST,))
                db.execute(f'PRAGMA application_id={_APPLICATION_ID}')
                db.execute(f'PRAGMA user_version={_VERSION}')
            self._restore(db)

    @contextmanager
    def _transaction(self, *, write: bool):
        try:
            with closing(sqlite3.connect(self._path, isolation_level=None)) as db, db:
                if not write:
                    db.execute('PRAGMA query_only=ON')
                db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
                yield db
        except sqlite3.DatabaseError:
            raise FactoryStoreError('factory database unavailable or invalid') from None

    @staticmethod
    def _restore(db: sqlite3.Connection, *, retry_id: str | None = None):
        app_id = db.execute('PRAGMA application_id').fetchone()[0]
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if app_id != _APPLICATION_ID or version != _VERSION:
            raise FactoryStoreError('unsupported factory database format')
        machine = BenchmarkFactory()
        revision = 0
        tip = _ROOT_DIGEST
        retry = None
        seen_ids = set()
        try:
            head = db.execute('SELECT id, revision, tip FROM factory_head').fetchall()
            rows = db.execute('SELECT revision, operation, payload, command_id, digest FROM factory_events ORDER BY revision')
            for sequence, operation, payload, command_id, digest in rows:
                if sequence != revision + 1 or sequence > MAX_SAFE_INTEGER:
                    raise ValueError('factory operation sequence has a gap')
                _command_id(command_id)
                if command_id is not None:
                    if command_id in seen_ids:
                        raise ValueError('factory operation command ID is repeated')
                    seen_ids.add(command_id)
                item = _decode(operation, payload)
                if digest != _digest(tip, sequence, operation, payload, command_id):
                    raise ValueError('factory operation digest mismatch')
                current = _OPERATIONS[operation][1](machine, item)
                revision, tip = sequence, digest
                if retry_id is not None and command_id == retry_id:
                    retry = _Retry(operation, payload, FactoryChange(sequence, current))
            if head != [(1, revision, tip)]:
                raise ValueError('factory operation head mismatch')
        except (ValueError, TypeError, RecursionError, sqlite3.DatabaseError):
            raise FactoryStoreError('invalid persisted factory history') from None
        return machine, revision, tip, retry

    def snapshot(self) -> FactorySnapshot:
        with self._transaction(write=False) as db:
            machine, revision, _, _ = self._restore(db)
            return FactorySnapshot(revision, machine.records(), machine.eligible())

    def submit(self, draft: BenchmarkDraft, *, expected_revision: int, command_id: str | None = None) -> FactoryChange:
        return self._apply('submit', draft, expected_revision, command_id)

    def record_validation(self, evidence: FactoryValidation, *, expected_revision: int,
                          command_id: str | None = None) -> FactoryChange:
        return self._apply('record_validation', evidence, expected_revision, command_id)

    def decide(self, decision: FactoryDecision, *, expected_revision: int,
               command_id: str | None = None) -> FactoryChange:
        return self._apply('decide', decision, expected_revision, command_id)

    def _apply(self, operation: str, item: BenchmarkDraft | FactoryValidation | FactoryDecision,
               expected_revision: int, command_id: str | None) -> FactoryChange:
        if type(expected_revision) is not int or not 0 <= expected_revision <= MAX_SAFE_INTEGER:
            raise FactoryStoreError('invalid expected factory revision')
        _command_id(command_id)
        payload = _encode(operation, item)
        with self._transaction(write=True) as db:
            machine, revision, tip, retry = self._restore(db, retry_id=command_id)
            if retry is not None:
                if (retry.operation, retry.payload, retry.result.revision - 1) != (operation, payload, expected_revision):
                    raise FactoryStoreError('factory command ID conflict')
                return retry.result
            if revision != expected_revision:
                raise FactoryStoreError('stale factory revision')
            if revision >= MAX_SAFE_INTEGER:
                raise FactoryStoreError('factory revision limit reached')
            try:
                updated = _OPERATIONS[operation][1](machine, item)
            except ValueError as exc:
                raise FactoryStoreError(str(exc)) from None
            next_revision = revision + 1
            digest = _digest(tip, next_revision, operation, payload, command_id)
            moved = db.execute('UPDATE factory_head SET revision=?, tip=? WHERE id=1 AND revision=? AND tip=?',
                               (next_revision, digest, revision, tip))
            if moved.rowcount != 1:
                raise FactoryStoreError('stale factory revision')
            db.execute('INSERT INTO factory_events VALUES (?,?,?,?,?)', (next_revision, operation, payload, command_id, digest))
            return FactoryChange(next_revision, updated)
