"""Persist predeclared, reviewed comparisons of completed training runs."""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import closing
from dataclasses import asdict, dataclass, field, replace
from enum import Enum
import hashlib
from itertools import islice
import json
import math
from pathlib import Path
import sqlite3

from .capabilities import ComparisonArm, ExperimentMode, comparable_arms
from .evaluation import Split, Verdict
from .evidence import AssessmentPlan, ComparisonPolicy, Screen, Trial, TrialKey, compare_assessment
from .run_manifest import MAX_SAFE_INTEGER, SHA256


_APPLICATION_ID = 0x45564C50
_VANILLA = ExperimentMode.VANILLA


def _enum(value):
    if isinstance(value, Enum):
        return value.value
    raise TypeError('unsupported comparison value')


def _encoded(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False, default=_enum)


def _digest(encoded: str) -> str:
    return hashlib.sha256(encoded.encode('ascii')).hexdigest()


def _require_digest(value: str) -> None:
    if type(value) is not str or SHA256.fullmatch(value) is None:
        raise ValueError('comparison provenance requires a SHA-256 digest')


@dataclass(frozen=True, slots=True)
class ComparisonStudy:
    arms: tuple[ComparisonArm, ...]
    keys: tuple[TrialKey, ...]
    policy: ComparisonPolicy
    operator_review_sha256: str
    sha256: str = field(init=False)

    def __post_init__(self):
        _require_digest(self.operator_review_sha256)
        if type(self.arms) is not tuple or type(self.keys) is not tuple or type(self.policy) is not ComparisonPolicy:
            raise ValueError('comparison requires immutable reviewed arms and trial keys')
        arms = comparable_arms(self.arms)
        if arms[0].mode is not _VANILLA or self.policy.planned_comparisons != len(arms) - 1:
            raise ValueError('comparison requires a vanilla baseline and predeclared contrast count')
        AssessmentPlan(arms[0].manifest, arms[1].manifest, Split.TRAIN, self.keys, self.policy)
        object.__setattr__(self, 'arms', arms)
        object.__setattr__(self, 'keys', tuple(sorted(self.keys, key=lambda key: (key.case_id, key.repetition))))
        object.__setattr__(self, 'sha256', _digest(self._record()))

    def _record(self) -> str:
        return _encoded({'schema_version': 1, 'arms': [asdict(arm) for arm in self.arms],
                         'keys': [asdict(key) for key in self.keys], 'policy': asdict(self.policy),
                         'operator_review_sha256': self.operator_review_sha256})


@dataclass(frozen=True, slots=True)
class ArmTrial:
    mode: ExperimentMode
    trial: Trial
    run_sha256: str
    gpu_seconds: float | None = None

    def __post_init__(self):
        _require_digest(self.run_sha256)
        if type(self.mode) is not ExperimentMode or type(self.trial) is not Trial or self.trial.child:
            raise ValueError('arm observation requires a typed trial with role assigned only during comparison')
        if self.trial.evaluation is not None and self.trial.evaluation.split is not Split.TRAIN:
            raise ValueError('comparison archive accepts training evidence only')
        if self.gpu_seconds is not None and (type(self.gpu_seconds) not in (int, float)
                                            or not 0 <= self.gpu_seconds <= MAX_SAFE_INTEGER):
            raise ValueError('GPU time must be measured and finite')


def _gpu_summary(parent: tuple[ArmTrial, ...], child: tuple[ArmTrial, ...]) -> dict | None:
    if any(item.gpu_seconds is None for item in parent + child):
        return None
    base_seconds = math.fsum(item.gpu_seconds for item in parent)
    arm_seconds = math.fsum(item.gpu_seconds for item in child)
    if not base_seconds or not arm_seconds:
        return None
    base_passes = sum(item.trial.evaluation is not None and item.trial.evaluation.verdict is Verdict.PASS for item in parent)
    arm_passes = sum(item.trial.evaluation is not None and item.trial.evaluation.verdict is Verdict.PASS for item in child)
    baseline_rate = base_passes * 3600 / base_seconds
    arm_rate = arm_passes * 3600 / arm_seconds
    return {'baseline_gpu_seconds': base_seconds, 'arm_gpu_seconds': arm_seconds,
            'baseline_passes_per_gpu_hour': baseline_rate, 'arm_passes_per_gpu_hour': arm_rate} if (
                math.isfinite(baseline_rate) and math.isfinite(arm_rate)) else None


def _assemble(study: ComparisonStudy, observations: Iterable[ArmTrial]) -> dict:
    manifests = {arm.mode: arm.manifest for arm in study.arms}
    expected = {(mode, key) for mode in manifests for key in study.keys}
    matched = {}
    run_digests = {}
    for item in islice(observations, len(expected) + 1):
        if type(item) is not ArmTrial:
            raise ValueError('typed comparison observation required')
        key = item.mode, item.trial.key
        if (key not in expected or key in matched or item.trial.manifest != manifests[item.mode]
                or run_digests.setdefault(item.mode, item.run_sha256) != item.run_sha256):
            raise ValueError('duplicate or unpinned comparison observation')
        matched[key] = item
    if matched.keys() != expected or len(set(run_digests.values())) != len(study.arms):
        raise ValueError('comparison requires every planned trial from distinct pinned runs')

    parent = tuple(matched[_VANILLA, key] for key in study.keys)
    comparisons = []
    for arm in study.arms[1:]:
        child = tuple(matched[arm.mode, key] for key in study.keys)
        plan = AssessmentPlan(manifests[_VANILLA], arm.manifest, Split.TRAIN, study.keys, study.policy)
        trials = tuple(item.trial for item in parent) + tuple(replace(item.trial, child=True) for item in child)
        # A reviewed study declares comparable conditions. It supplies no mutation screen.
        paired = compare_assessment(plan, trials, Screen())
        gpu = _gpu_summary(parent, child) if paired.pair_count == len(study.keys) else None
        evidence = asdict(paired)
        del evidence['mutation_state'], evidence['outcome']
        comparisons.append({'mode': arm.mode.value, 'evidence': evidence, 'gpu': gpu})
    ordered = [asdict(matched[arm.mode, key]) for arm in study.arms for key in study.keys]
    return {'schema_version': 1, 'study_sha256': study.sha256, 'trials_sha256': _digest(_encoded(ordered)),
            'runs': {mode.value: digest for mode, digest in run_digests.items()}, 'comparisons': comparisons}


class ComparisonArchive:
    """Store one immutable report per plan in a private trusted SQLite file."""

    def __init__(self, path: Path):
        self._path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            application_id = db.execute('PRAGMA application_id').fetchone()[0]
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if (application_id, version) == (0, 0) and not db.execute('SELECT 1 FROM sqlite_schema LIMIT 1').fetchone():
                db.execute('CREATE TABLE studies (sha256 TEXT PRIMARY KEY, plan TEXT NOT NULL, report TEXT, report_sha256 TEXT)')
                db.execute(f'PRAGMA application_id = {_APPLICATION_ID}')
                db.execute('PRAGMA user_version = 1')
            elif (application_id, version) != (_APPLICATION_ID, 1):
                raise ValueError('unsupported comparison archive')

    def declare(self, study: ComparisonStudy) -> str:
        if type(study) is not ComparisonStudy:
            raise ValueError('typed comparison study required')
        plan = study._record()
        with closing(sqlite3.connect(self._path)) as db, db:
            db.execute('INSERT OR IGNORE INTO studies (sha256, plan) VALUES (?, ?)', (study.sha256, plan))
            if db.execute('SELECT plan FROM studies WHERE sha256=?', (study.sha256,)).fetchone() != (plan,):
                raise ValueError('comparison declaration has inconsistent content')
        return study.sha256

    def publish(self, study: ComparisonStudy, observations: Iterable[ArmTrial]) -> dict:
        if type(study) is not ComparisonStudy:
            raise ValueError('typed comparison study required')
        report = _encoded(_assemble(study, observations))
        digest = _digest(report)
        with closing(sqlite3.connect(self._path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT plan, report, report_sha256 FROM studies WHERE sha256=?', (study.sha256,)).fetchone()
            if row is None or row[0] != study._record():
                raise ValueError('comparison study must be declared before publication')
            if row[1:] == (None, None):
                db.execute('UPDATE studies SET report=?, report_sha256=? WHERE sha256=?', (report, digest, study.sha256))
            elif row[1:] != (report, digest):
                raise ValueError('comparison report conflicts with the published evidence')
        return {'report_sha256': digest, 'plan': json.loads(study._record()), 'report': json.loads(report)}

    def export(self, study_sha256: str) -> dict:
        _require_digest(study_sha256)
        with closing(sqlite3.connect(self._path)) as db:
            row = db.execute('SELECT plan, report, report_sha256 FROM studies WHERE sha256=?', (study_sha256,)).fetchone()
        if row is None or row[1] is None or _digest(row[0]) != study_sha256 or _digest(row[1]) != row[2]:
            raise ValueError('comparison export is unavailable or has inconsistent evidence')
        return {'report_sha256': row[2], 'plan': json.loads(row[0]), 'report': json.loads(row[1])}
