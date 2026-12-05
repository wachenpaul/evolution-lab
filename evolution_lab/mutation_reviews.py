"""Persistent decisions for independently evaluated candidate snapshots.

Only the trusted evaluator and operator open this database. An approval is an
auditable decision about exact evidence. It does not activate a candidate or
change the archive used by training selection.
"""

from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from enum import Enum
import hashlib
import json
from pathlib import Path
import sqlite3

from .evaluation import Split
from .evidence import EvidenceOutcome, MutationReview, MutationState, SplitReport, review_mutation
from .run_manifest import SHA256


_APPLICATION_ID = 0x454C4D52
# Optional caps: ``None`` means unlimited (owner decision 2026-12-05).
_MAX_REPORT_BYTES: int | None = None
_MAX_STORAGE_BYTES: int | None = None
_MAX_REVIEWS: int | None = None

_SCHEMA = """CREATE TABLE mutation_reviews (
    id TEXT PRIMARY KEY,
    revision INTEGER NOT NULL,
    parent_sha256 TEXT NOT NULL,
    child_sha256 TEXT NOT NULL,
    training BLOB NOT NULL,
    holdout BLOB,
    holdout_sha256 TEXT,
    state TEXT NOT NULL,
    outcome TEXT NOT NULL,
    reviewer TEXT,
    reason TEXT
)"""


class ReviewError(ValueError):
    """The trusted review operation was rejected."""


class ReviewState(str, Enum):
    TRAIN_RECORDED = 'train_recorded'
    HOLDOUT_RECORDED = 'holdout_recorded'
    APPROVED = 'approved'
    DECLINED = 'declined'


@dataclass(frozen=True, slots=True)
class TrainingReceipt:
    id: str
    parent_sha256: str
    child_sha256: str


@dataclass(frozen=True, slots=True)
class ReviewReceipt:
    id: str
    revision: int
    parent_sha256: str
    child_sha256: str
    state: ReviewState
    outcome: EvidenceOutcome
    holdout_sha256: str | None
    reviewer: str | None = None
    reason: str | None = None


def _receipt(row: sqlite3.Row) -> ReviewReceipt:
    return ReviewReceipt(row['id'], row['revision'], row['parent_sha256'], row['child_sha256'],
                         ReviewState(row['state']), EvidenceOutcome(row['outcome']),
                         row['holdout_sha256'], row['reviewer'], row['reason'])


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _serialize(report: SplitReport, split: Split) -> bytes:
    if type(report) is not SplitReport or report.split is not split:
        raise ReviewError('evidence has the wrong split')
    try:
        body = json.dumps(asdict(report), default=lambda enum: enum.value, separators=(',', ':'),
                          sort_keys=True, ensure_ascii=True, allow_nan=False).encode('ascii')
    except (AttributeError, ValueError, TypeError) as error:
        raise ReviewError('invalid report data') from error
    if _MAX_REPORT_BYTES is not None and len(body) > _MAX_REPORT_BYTES:
        raise ReviewError('report exceeds the byte limit')
    return body


class MutationReviewStore:
    def __init__(self, path: str | Path):
        self._path = Path(path)
        with self._connection(write=True) as db:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            application = db.execute('PRAGMA application_id').fetchone()[0]
            if (version, application) == (0, 0) and not db.execute(
                'SELECT 1 FROM sqlite_master LIMIT 1'
            ).fetchone():
                db.execute(_SCHEMA)
                db.execute(f'PRAGMA application_id={_APPLICATION_ID}')
                db.execute('PRAGMA user_version=1')
            elif (version, application) != (1, _APPLICATION_ID):
                raise ReviewError('unrecognized review database')

    @contextmanager
    def _connection(self, *, write=False):
        with closing(sqlite3.connect(self._path, isolation_level=None, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA trusted_schema=OFF')
            if not write:
                db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    @staticmethod
    def _get(db: sqlite3.Connection, review_id: str) -> sqlite3.Row:
        if type(review_id) is not str or SHA256.fullmatch(review_id) is None:
            raise ReviewError('invalid review identifier')
        row = db.execute('SELECT * FROM mutation_reviews WHERE id=?', (review_id,)).fetchone()
        if row is None:
            raise ReviewError('unknown review')
        return row

    @staticmethod
    def _check_revision(row: sqlite3.Row, expected_revision: int) -> None:
        if type(expected_revision) is not int or row['revision'] != expected_revision:
            raise ReviewError('stale review revision')

    @staticmethod
    def _check_capacity(db: sqlite3.Connection, more_bytes: int, *, new=False) -> None:
        if _MAX_REVIEWS is None and _MAX_STORAGE_BYTES is None:
            return
        rows, used = db.execute('SELECT COUNT(*), COALESCE(SUM(length(training) + '
                                'COALESCE(length(holdout), 0)), 0) FROM mutation_reviews').fetchone()
        if ((new and _MAX_REVIEWS is not None and rows >= _MAX_REVIEWS)
                or (_MAX_STORAGE_BYTES is not None and used + more_bytes > _MAX_STORAGE_BYTES)):
            raise ReviewError('review store quota reached')

    def submit_training(self, report: SplitReport) -> TrainingReceipt:
        training = _serialize(report, Split.TRAIN)
        identifier = _digest(training)
        receipt = TrainingReceipt(identifier, report.parent.candidate_sha256, report.child.candidate_sha256)
        with self._connection(write=True) as db:
            earlier = db.execute('SELECT * FROM mutation_reviews WHERE id=?', (identifier,)).fetchone()
            if earlier is not None:
                if earlier['training'] != training:
                    raise ReviewError('training evidence integrity check failed')
                return receipt
            self._check_capacity(db, len(training), new=True)
            db.execute('INSERT INTO mutation_reviews (id, revision, parent_sha256, child_sha256, training, state, outcome) '
                       'VALUES (?,0,?,?,?,?,?)',
                       (identifier, report.parent.candidate_sha256, report.child.candidate_sha256, training,
                        ReviewState.TRAIN_RECORDED.value, report.outcome.value))
            return receipt

    def seal_holdout(self, training: SplitReport, holdout: SplitReport, *, expected_revision: int) -> ReviewReceipt:
        train = _serialize(training, Split.TRAIN)
        sealed = _serialize(holdout, Split.LOCKED_HOLDOUT)
        identifier = _digest(train)
        if training.mutation_state is not MutationState.COMMITTED or training.outcome is not EvidenceOutcome.OBSERVED_GAIN:
            raise ReviewError('holdout sealing requires an observed gain from a screened candidate')
        try:
            combined = review_mutation(training, holdout)
        except ValueError as error:
            raise ReviewError(str(error)) from error
        with self._connection(write=True) as db:
            row = self._get(db, identifier)
            self._check_revision(row, expected_revision)
            if row['state'] != ReviewState.TRAIN_RECORDED or row['training'] != train:
                raise ReviewError('training evidence is closed or has changed')
            self._check_capacity(db, len(sealed))
            db.execute('UPDATE mutation_reviews SET revision=revision+1, state=?, outcome=?, holdout=?, holdout_sha256=? '
                       'WHERE id=?', (ReviewState.HOLDOUT_RECORDED.value, combined.outcome.value, sealed,
                                      _digest(sealed), identifier))
            return _receipt(self._get(db, identifier))

    def decide(self, review_id: str, *, expected_revision: int, approve: bool,
               reviewer: str, reason: str) -> ReviewReceipt:
        if type(approve) is not bool or any(
            type(value) is not str or not value.strip() or len(value) > limit or not value.isprintable()
            for value, limit in ((reviewer, 128), (reason, 512))
        ):
            raise ReviewError('a human review requires an operator and a reason')
        with self._connection(write=True) as db:
            row = self._get(db, review_id)
            self._check_revision(row, expected_revision)
            if row['state'] in (ReviewState.APPROVED, ReviewState.DECLINED):
                raise ReviewError('review decision is already final')
            self._check_integrity(row)
            if approve and (row['state'] != ReviewState.HOLDOUT_RECORDED
                            or row['outcome'] != EvidenceOutcome.VERIFIED_GAIN.value):
                raise ReviewError('approval requires an independently verified gain')
            state = ReviewState.APPROVED if approve else ReviewState.DECLINED
            db.execute('UPDATE mutation_reviews SET revision=revision+1, state=?, reviewer=?, reason=? WHERE id=?',
                       (state.value, reviewer, reason, review_id))
            return _receipt(self._get(db, review_id))

    @staticmethod
    def _check_integrity(row: sqlite3.Row) -> None:
        if (_digest(row['training']) != row['id']
                or (row['holdout'] is None) != (row['holdout_sha256'] is None)
                or (row['holdout'] is not None and _digest(row['holdout']) != row['holdout_sha256'])):
            raise ReviewError('stored evidence integrity check failed')

    def operator_review(self, review_id: str) -> ReviewReceipt:
        with self._connection() as db:
            row = self._get(db, review_id)
            self._check_integrity(row)
            return _receipt(row)

    def publish_review(self, review: MutationReview) -> ReviewReceipt:
        """Publish the exact completed comparison, allowing interrupted publication to resume."""
        if type(review) is not MutationReview or review.holdout is None:
            raise ReviewError('completed independent review required')
        try:
            if review_mutation(review.training, review.holdout) != review:
                raise ReviewError('invalid combined review')
        except ValueError as error:
            raise ReviewError(str(error)) from error
        expected_digest = _digest(_serialize(review.holdout, Split.LOCKED_HOLDOUT))
        submitted = self.submit_training(review.training)
        current = self.operator_review(submitted.id)
        if current.state is ReviewState.TRAIN_RECORDED:
            try:
                return self.seal_holdout(review.training, review.holdout, expected_revision=current.revision)
            except ReviewError:
                current = self.operator_review(submitted.id)
                if current.holdout_sha256 is None:
                    raise
        if current.holdout_sha256 != expected_digest:
            raise ReviewError('stored review has different protected evidence')
        return current

    def operator_reviews(self, child_sha256: str, *, after: str = '', limit: int = 100) -> tuple[ReviewReceipt, ...]:
        if (type(child_sha256) is not str or SHA256.fullmatch(child_sha256) is None
                or type(after) is not str or (after and SHA256.fullmatch(after) is None)
                or type(limit) is not int or not 1 <= limit <= 101):
            raise ReviewError('invalid review pagination')
        with self._connection() as db:
            rows = db.execute('SELECT * FROM mutation_reviews WHERE child_sha256=? AND id>? ORDER BY id LIMIT ?',
                              (child_sha256, after, limit))
            receipts = []
            for row in rows:
                self._check_integrity(row)
                receipts.append(_receipt(row))
            return tuple(receipts)

    def training_evidence(self, review_id: str) -> bytes:
        """Return the same training report before and after a protected review."""
        if type(review_id) is not str or SHA256.fullmatch(review_id) is None:
            raise ReviewError('invalid review identifier')
        with self._connection() as db:
            row = db.execute('SELECT training FROM mutation_reviews WHERE id=?', (review_id,)).fetchone()
            if row is None or _digest(row['training']) != review_id:
                raise ReviewError('training evidence is unavailable or invalid')
            return row['training']
