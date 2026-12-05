"""Bounded offline backup and fresh-path restore of trusted SQLite stores."""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import stat
import tempfile
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

from .archive import _APPLICATION_ID, _ARTIFACT_SCHEMA, _EXPERIENCE_SCHEMA, _SCHEMA
from .control import SCHEMA
from .evaluation import Split
from .run_manifest import SHA256


# Optional caps: ``None`` means unlimited (owner decision 2026-12-05).
MAX_BACKUP_BYTES: int | None = None
MAX_ACTIVITY_BACKUP_BYTES: int | None = None
_COPY_BLOCK_BYTES = 1024 * 1024
_SQLITE_SECONDS: float | None = None
_SQLITE_BUSY_SECONDS = 0.25
_SIDECARS = ('-wal', '-shm', '-journal')
_SCHEMA_BEFORE_SCHEDULER = SCHEMA.replace(', scheduler_slots INTEGER CHECK(scheduler_slots > 0)', '')
_SCHEMA_PUNCTUATION = re.compile(r'\s*([(),])\s*')


class BackupError(ValueError):
    """The archive or local filesystem cannot satisfy the backup contract."""


@dataclass(frozen=True, slots=True)
class BackupManifest:
    sha256: str
    size_bytes: int
    ledger_schema_version: int
    schema_version: int = field(default=1, init=False)


@dataclass(frozen=True, slots=True)
class ActivityBackupManifest:
    sha256: str
    size_bytes: int
    activity_schema_version: int
    schema_version: int = field(default=1, init=False)


@contextmanager
def _redacted_errors():
    try:
        yield
    except sqlite3.Error:
        raise BackupError('SQLite could not complete the archive operation') from None
    except OSError:
        raise BackupError('local filesystem could not complete the archive operation') from None


def _sidecars(path: Path) -> tuple[Path, ...]:
    return tuple(path.with_name(path.name + suffix) for suffix in _SIDECARS)


def _require_fresh(path: Path) -> None:
    if not path.parent.is_dir():
        raise BackupError('archive destination requires an existing parent directory')
    if any(os.path.lexists(item) for item in (path, *_sidecars(path))):
        raise BackupError('archive destination or a SQLite sidecar already exists')


def _deadline() -> float | None:
    return None if _SQLITE_SECONDS is None else time.monotonic() + _SQLITE_SECONDS


def _expired(deadline: float | None) -> bool:
    return deadline is not None and time.monotonic() >= deadline


def _over(size: int, limit: int | None) -> bool:
    return limit is not None and size > limit


def _check_file(path: Path, limit: int | None) -> None:
    status = path.lstat()
    if not stat.S_ISREG(status.st_mode) or status.st_size < 1 or _over(status.st_size, limit):
        raise BackupError('archive input must be a regular, nonempty file within the size limit')


def _private_file(path: Path) -> BinaryIO:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0)
    return os.fdopen(os.open(path, flags, 0o600), 'wb')


def _open_readonly(path: Path, *, standalone: bool = False) -> sqlite3.Connection:
    query = '?mode=ro&immutable=1' if standalone else '?mode=ro'
    return sqlite3.connect(path.as_uri() + query, uri=True, timeout=_SQLITE_BUSY_SECONDS)


def _schema(db: sqlite3.Connection) -> tuple:
    rows = db.execute("""SELECT type, name, tbl_name, sql FROM sqlite_master
                         WHERE name NOT GLOB 'sqlite_*' ORDER BY name LIMIT 32""")
    return tuple((kind, name, table, _SCHEMA_PUNCTUATION.sub(r'\1', ' '.join((sql or '').split())))
                 for kind, name, table, sql in rows)


def _expected_schema(version: int) -> tuple:
    with closing(sqlite3.connect(':memory:')) as reference:
        reference.executescript(SCHEMA if version == 3 else _SCHEMA_BEFORE_SCHEDULER)
        if version == 1:
            reference.execute('DROP TABLE clock_guard')
        return _schema(reference)


def _verify_sqlite(path: Path) -> int:
    deadline = _deadline()
    with closing(_open_readonly(path, standalone=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        if deadline is not None:
            db.set_progress_handler(lambda: int(_expired(deadline)), 1000)
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if version not in (1, 2, 3) or _schema(db) != _expected_schema(version):
            raise BackupError('unsupported or unexpected control ledger schema')
        if db.execute('PRAGMA integrity_check(1)').fetchall() != [('ok',)]:
            raise BackupError('control ledger integrity check failed')
        if db.execute('PRAGMA foreign_key_check').fetchone() is not None:
            raise BackupError('control ledger foreign key check failed')
        if version >= 2:
            row = db.execute('SELECT last_sample FROM clock_guard WHERE id=1').fetchone()
            if row is None or type(row[0]) not in (int, float) or not 0 <= row[0] < 2**52:
                raise BackupError('control ledger clock history is missing or invalid')
    return version


def _verify_activity_sqlite(path: Path) -> int:
    deadline = _deadline()
    with closing(_open_readonly(path, standalone=True)) as db, closing(sqlite3.connect(':memory:')) as reference:
        db.execute('PRAGMA trusted_schema=OFF')
        if deadline is not None:
            db.set_progress_handler(lambda: int(_expired(deadline)), 1000)
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if db.execute('PRAGMA application_id').fetchone()[0] != _APPLICATION_ID or version not in (1, 2, 3):
            raise BackupError('unsupported activity archive schema')
        for statement in _SCHEMA:
            if (version == 1 and statement == _ARTIFACT_SCHEMA) or (version < 3 and statement == _EXPERIENCE_SCHEMA):
                continue
            reference.execute(statement)
        if (_schema(db) != _schema(reference) or db.execute('PRAGMA integrity_check(1)').fetchall() != [('ok',)]
                or db.execute('PRAGMA foreign_key_check').fetchone() is not None):
            raise BackupError('activity database schema or integrity check failed')
        inappropriate = db.execute('''SELECT 1 FROM training_publications p JOIN activities a ON a.sequence=p.sequence
            LEFT JOIN jobs j ON j.run_id=a.run_id AND j.job_id=a.job_id
            WHERE a.run_id != p.run_id OR a.split IS NOT ? OR j.split IS NOT ?
               OR j.training_approved IS NOT 1 OR j.terminal_sequence IS NULL OR a.sequence > j.terminal_sequence
            LIMIT 1''', (Split.TRAIN.value, Split.TRAIN.value)).fetchone()
        if inappropriate is not None:
            raise BackupError('activity backup has invalid training provenance')
        count = size = 0
        for digest, declared_size, body in db.execute('SELECT sha256,size,body FROM blobs'):
            if (_expired(deadline) or type(body) is not bytes or declared_size != len(body)
                    or hashlib.sha256(body).hexdigest() != digest):
                raise BackupError('activity blob integrity check failed')
            count += 1
            size += len(body)
        if db.execute('SELECT id, blob_bytes, blobs FROM usage').fetchall() != [(1, size, count)]:
            raise BackupError('activity storage counters do not match blobs')
    return version


def _backup_limit(activity: bool) -> int | None:
    return MAX_ACTIVITY_BACKUP_BYTES if activity else MAX_BACKUP_BYTES


def _inspect_snapshot(path: Path, *, expected_sha256: str | None = None,
                      activity: bool = False) -> BackupManifest | ActivityBackupManifest:
    _check_file(path, _backup_limit(activity))
    digest = hashlib.sha256()
    with path.open('rb') as archive:
        header = archive.read(20)
        if header[:16] != b'SQLite format 3\x00' or header[18:20] != b'\x01\x01':
            raise BackupError('archive must be a standalone rollback-journal SQLite snapshot')
        digest.update(header)
        for block in iter(lambda: archive.read(_COPY_BLOCK_BYTES), b''):
            digest.update(block)
        size = archive.tell()
    sha256 = digest.hexdigest()
    if expected_sha256 is not None and sha256 != expected_sha256:
        raise BackupError('archive SHA-256 does not match the recorded digest')
    return (ActivityBackupManifest(sha256, size, _verify_activity_sqlite(path)) if activity
            else BackupManifest(sha256, size, _verify_sqlite(path)))


def _check_digest(value: str) -> None:
    if type(value) is not str or not SHA256.fullmatch(value):
        raise BackupError('archive verification requires a lowercase SHA-256 digest')


def _copy_archive(original: Path, temporary: Path, limit: int | None) -> None:
    _check_file(original, limit)
    if any(os.path.lexists(path) for path in _sidecars(original)):
        raise BackupError('archive input has a SQLite sidecar')
    size = 0
    with original.open('rb') as source, _private_file(temporary) as target:
        for block in iter(lambda: source.read(_COPY_BLOCK_BYTES), b''):
            size += len(block)
            if _over(size, limit):
                raise BackupError('archive input exceeds the size limit')
            target.write(block)


def _sqlite_snapshot(original: Path, temporary: Path, limit: int | None) -> None:
    _check_file(original, limit)
    with _private_file(temporary):
        pass
    deadline = _deadline()
    with closing(_open_readonly(original)) as source, closing(sqlite3.connect(temporary)) as target:
        source.execute('PRAGMA trusted_schema=OFF')
        source.execute('BEGIN')
        page_size = source.execute('PRAGMA page_size').fetchone()[0]
        pages = source.execute('PRAGMA page_count').fetchone()[0]
        if _over(pages * page_size, limit):
            raise BackupError('database exceeds the archive size limit')

        def check_progress(status, remaining, total):
            if _over(total * page_size, limit):
                raise BackupError('control ledger exceeds the archive size limit')
            if _expired(deadline):
                raise BackupError('SQLite backup exceeded its deadline')

        source.backup(target, pages=64, progress=check_progress, sleep=0.01)
        if target.execute('PRAGMA journal_mode=DELETE').fetchone()[0] != 'delete':
            raise BackupError('could not finalize a standalone SQLite archive')


def _publish(temporary: Path, destination: Path) -> None:
    with temporary.open('r+b') as archive:
        os.fsync(archive.fileno())
    _require_fresh(destination)
    try:
        os.link(temporary, destination)
    except FileExistsError:
        raise BackupError('archive destination already exists') from None


def create_backup(source: str | Path, destination: str | Path, *, activity: bool = False) -> BackupManifest | ActivityBackupManifest:
    """Take a consistent SQLite snapshot, including committed WAL content."""
    source_path, destination_path = Path(source).absolute(), Path(destination).absolute()
    with _redacted_errors():
        _require_fresh(destination_path)
        with tempfile.TemporaryDirectory(prefix='.evolution-lab-backup-', dir=destination_path.parent) as stage:
            temporary = Path(stage) / 'snapshot.sqlite'
            _sqlite_snapshot(source_path, temporary, _backup_limit(activity))
            manifest = _inspect_snapshot(temporary, activity=activity)
            _publish(temporary, destination_path)
    return manifest


def verify_backup(backup: str | Path, *, expected_sha256: str, activity: bool = False) -> BackupManifest | ActivityBackupManifest:
    """Verify a bounded copy of an offline archive against a recorded digest."""
    _check_digest(expected_sha256)
    with _redacted_errors(), tempfile.TemporaryDirectory(prefix='evolution-lab-verify-') as stage:
        temporary = Path(stage) / 'snapshot.sqlite'
        _copy_archive(Path(backup).absolute(), temporary, _backup_limit(activity))
        return _inspect_snapshot(temporary, expected_sha256=expected_sha256, activity=activity)


def restore_backup(backup: str | Path, destination: str | Path, *, expected_sha256: str,
                   activity: bool = False) -> BackupManifest | ActivityBackupManifest:
    """Verify and publish the exact backup bytes at a fresh destination."""
    _check_digest(expected_sha256)
    source_path, destination_path = Path(backup).absolute(), Path(destination).absolute()
    with _redacted_errors():
        _require_fresh(destination_path)
        with tempfile.TemporaryDirectory(prefix='.evolution-lab-restore-', dir=destination_path.parent) as stage:
            temporary = Path(stage) / 'snapshot.sqlite'
            _copy_archive(source_path, temporary, _backup_limit(activity))
            manifest = _inspect_snapshot(temporary, expected_sha256=expected_sha256, activity=activity)
            _publish(temporary, destination_path)
    return manifest
