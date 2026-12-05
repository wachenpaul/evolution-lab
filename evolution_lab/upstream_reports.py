"""Import completed, independently reviewed SWE-bench and Polyglot evidence.

This module handles pinned data. It does not import either upstream package,
read patches, launch their harnesses, download datasets or activate a runtime.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
from enum import Enum
import hashlib
import json
from pathlib import Path
import re

from .evaluation import CheckResult, Evaluation, Split, Verdict
from .evidence import MAX_PAIRS, Failure, Trial, TrialKey
from .run_manifest import GIT_COMMIT, SHA256, RunManifest


_LIMIT = 2 * 1024 * 1024
_CASE_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}')


class ExternalSuite(str, Enum):
    SWE_BENCH = 'swe-bench'
    POLYGLOT = 'polyglot'


class ExternalCaseOutcome(str, Enum):
    RESOLVED = 'resolved'
    UNRESOLVED = 'unresolved'
    EMPTY_PATCH = 'empty_patch'
    INFRASTRUCTURE = 'infrastructure'
    AMBIGUOUS = 'ambiguous'
    ERROR = 'error'
    INCOMPLETE = 'incomplete'


def _encoded(data: dict) -> bytes:
    return (json.dumps(data, ensure_ascii=True, sort_keys=True, separators=(',', ':')) + '\n').encode('ascii')


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha(value: object) -> bool:
    return type(value) is str and SHA256.fullmatch(value) is not None


def _case_id(value: object) -> bool:
    return type(value) is str and _CASE_ID.fullmatch(value) is not None


def _unique_pairs(pairs: list) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('duplicate evidence fields')
    return result


def _read_pinned(data: bytes, expected_sha256: str) -> dict:
    if (type(data) is not bytes or not 1 <= len(data) <= _LIMIT or not _sha(expected_sha256)
            or _digest(data) != expected_sha256):
        raise ValueError('trusted evidence requires bounded bytes and a matching retained digest')
    try:
        record = json.loads(data.decode('utf-8'), object_pairs_hook=_unique_pairs)
    except (ValueError, RecursionError):
        raise ValueError('invalid evidence document') from None
    if type(record) is not dict:
        raise ValueError('evidence document requires one object')
    return record


@dataclass(frozen=True, slots=True)
class ReportPlan:
    suite: ExternalSuite
    evaluator_revision: str
    dataset_sha256: str
    evaluator_sha256: str
    environment_sha256: str
    review_sha256: str
    split: Split
    case_ids: tuple[str, ...]

    def __post_init__(self):
        if (type(self.suite) is not ExternalSuite or type(self.evaluator_revision) is not str
                or GIT_COMMIT.fullmatch(self.evaluator_revision) is None or type(self.split) is not Split
                or not all(_sha(value) for value in (self.dataset_sha256, self.evaluator_sha256, self.environment_sha256,
                                                     self.review_sha256))):
            raise ValueError('report plan requires pinned dataset, verifier, environment and independent review')
        if (type(self.case_ids) is not tuple or not 1 <= len(self.case_ids) <= MAX_PAIRS
                or any(not _case_id(value) for value in self.case_ids) or len(set(self.case_ids)) != len(self.case_ids)):
            raise ValueError('report plan requires distinct bounded case identifiers')
        object.__setattr__(self, 'case_ids', tuple(sorted(self.case_ids)))

    def export(self) -> bytes:
        return _encoded({'schema_version': 1, 'suite': self.suite.value, 'split': self.split.value,
                         'evaluator_revision': self.evaluator_revision, 'dataset_sha256': self.dataset_sha256,
                         'evaluator_sha256': self.evaluator_sha256, 'environment_sha256': self.environment_sha256,
                         'review_sha256': self.review_sha256, 'case_ids': self.case_ids})

    @property
    def sha256(self) -> str:
        return _digest(self.export())

    def keys(self) -> tuple[TrialKey, ...]:
        return tuple(TrialKey(case_id, self.suite.value, self.evaluator_sha256, None, 0) for case_id in self.case_ids)


def load_report_plan(data: bytes, expected_sha256: str) -> ReportPlan:
    fields = _read_pinned(data, expected_sha256)
    try:
        version = fields.pop('schema_version')
        if type(version) is not int or version != 1 or type(fields['case_ids']) is not list:
            raise ValueError('invalid plan schema')
        fields['suite'] = ExternalSuite(fields['suite'])
        fields['split'] = Split(fields['split'])
        fields['case_ids'] = tuple(fields['case_ids'])
        plan = ReportPlan(**fields)
    except (KeyError, TypeError, ValueError):
        raise ValueError('invalid upstream report plan') from None
    if plan.export() != data:
        raise ValueError('upstream report plan must match its canonical format')
    return plan


def _listed(document: dict, key: str, *, count: bool = True) -> set[str]:
    items = document.get(f'{key}_ids')
    if type(items) is not list or len(items) > MAX_PAIRS or any(not _case_id(item) for item in items):
        raise ValueError('upstream report has invalid case lists')
    unique = set(items)
    if len(unique) != len(items) or count and not _matches_count(document, f'{key}_instances', len(items)):
        raise ValueError('upstream report has duplicate cases or inconsistent counts')
    return unique


def _matches_count(document: dict, name: str, size: int) -> bool:
    value = document.get(name)
    return type(value) is int and value == size


def _optional_classification(document: dict, key: str) -> set[str]:
    if f'{key}_ids' in document or f'{key}_instances' in document:
        return _listed(document, key)
    return set()


@dataclass(frozen=True, slots=True)
class ReportReceipt:
    """Trusted evaluator attestation that binds one archive to one run."""

    plan_sha256: str
    report_sha256: str
    run_manifest_sha256: str

    def __post_init__(self):
        if not all(_sha(value) for value in (self.plan_sha256, self.report_sha256, self.run_manifest_sha256)):
            raise ValueError('report receipt requires exact plan, report and run manifest digests')


def manifest_sha256(manifest: RunManifest) -> str:
    return _digest(_encoded(asdict(manifest)))


@dataclass(frozen=True, slots=True)
class ImportedReport:
    plan: ReportPlan
    source_sha256: str
    outcomes: tuple[tuple[str, ExternalCaseOutcome], ...]

    def summary(self) -> dict:
        counts = Counter(outcome.value for _, outcome in self.outcomes)
        return {'schema_version': 1, 'suite': self.plan.suite.value, 'split': self.plan.split.value,
                'plan_sha256': self.plan.sha256, 'report_sha256': self.source_sha256, 'cases': len(self.outcomes),
                'counts': {outcome.value: counts[outcome.value] for outcome in ExternalCaseOutcome}}

    def trials(self, manifest: RunManifest, receipt: ReportReceipt, *, child: bool) -> tuple[Trial, ...]:
        """Produce observations for the trusted evaluator while preserving the original split."""
        if (type(manifest) is not RunManifest or type(receipt) is not ReportReceipt or type(child) is not bool
                or manifest.benchmark_suite_sha256 != self.plan.sha256
                or manifest.environment_sha256 != self.plan.environment_sha256
                or receipt.plan_sha256 != self.plan.sha256 or receipt.report_sha256 != self.source_sha256
                or receipt.run_manifest_sha256 != manifest_sha256(manifest)):
            raise ValueError('run manifest and independent receipt must match the reviewed plan and report')
        result = []
        for key, (_, outcome) in zip(self.plan.keys(), self.outcomes, strict=True):
            if outcome is ExternalCaseOutcome.INCOMPLETE:
                continue
            if outcome in (ExternalCaseOutcome.INFRASTRUCTURE, ExternalCaseOutcome.AMBIGUOUS, ExternalCaseOutcome.ERROR):
                failure = Failure.INFRASTRUCTURE if outcome is ExternalCaseOutcome.INFRASTRUCTURE else Failure.VERIFIER
                result.append(Trial(key, manifest, child, failure=failure))
            else:
                passed = outcome is ExternalCaseOutcome.RESOLVED
                evaluation = Evaluation(key.case_id, self.plan.split, Verdict.PASS if passed else Verdict.FAIL,
                                        float(passed), (CheckResult('independent-verifier', True, passed),))
                result.append(Trial(key, manifest, child, evaluation=evaluation))
        return tuple(result)


def import_report(plan: ReportPlan, data: bytes, expected_sha256: str) -> ImportedReport:
    if type(plan) is not ReportPlan:
        raise ValueError('typed external report plan required')
    document = _read_pinned(data, expected_sha256)
    if (not _matches_count(document, 'schema_version', 2) or not _matches_count(document, 'total_instances', len(plan.case_ids))
            or document.get('unstopped_containers') != [] or not _matches_count(document, 'unstopped_instances', 0)):
        raise ValueError('upstream report has an unsupported schema or unverified cleanup')
    resolved = _listed(document, 'resolved')
    unresolved = _listed(document, 'unresolved')
    empty = _listed(document, 'empty_patch')
    errors = _listed(document, 'error')
    incomplete = _listed(document, 'incomplete', count=False)
    completed = _listed(document, 'completed')
    submitted = _listed(document, 'submitted')
    universe = set(plan.case_ids)
    partitions = (resolved, unresolved, empty, errors, incomplete)
    if (set.union(*partitions) != universe or sum(map(len, partitions)) != len(universe)
            or submitted != universe - incomplete):
        raise ValueError('upstream report coverage differs from the predeclared cases')

    graded = resolved | unresolved
    if plan.suite is ExternalSuite.SWE_BENCH:
        infrastructure = _optional_classification(document, 'infra_failure')
        ambiguous = _optional_classification(document, 'ambiguous_failure')
        if (not graded <= completed <= graded | errors or infrastructure & ambiguous
                or not (infrastructure | ambiguous) <= unresolved | errors):
            raise ValueError('SWE-bench report classifications are inconsistent')
    else:
        infrastructure = ambiguous = set()
        if completed != graded or any(key in document for key in ('infra_failure_ids', 'ambiguous_failure_ids',
                                                                   'infra_failure_instances', 'ambiguous_failure_instances')):
            raise ValueError('Polyglot report classifications are inconsistent')
    categorized = {}
    for identifiers, outcome in ((resolved, ExternalCaseOutcome.RESOLVED), (unresolved, ExternalCaseOutcome.UNRESOLVED),
                                 (empty, ExternalCaseOutcome.EMPTY_PATCH), (errors, ExternalCaseOutcome.ERROR),
                                 (incomplete, ExternalCaseOutcome.INCOMPLETE), (infrastructure, ExternalCaseOutcome.INFRASTRUCTURE),
                                 (ambiguous, ExternalCaseOutcome.AMBIGUOUS)):
        categorized.update(dict.fromkeys(identifiers, outcome))
    return ImportedReport(plan, expected_sha256, tuple((case_id, categorized[case_id]) for case_id in plan.case_ids))


def read_report_files(plan_path: Path, plan_sha256: str, report_path: Path, report_sha256: str) -> ImportedReport:
    def bounded(path: Path) -> bytes:
        if not path.is_file():
            raise ValueError('upstream evidence requires a local regular file')
        with path.open('rb') as source:
            return source.read(_LIMIT + 1)

    return import_report(load_report_plan(bounded(plan_path), plan_sha256), bounded(report_path), report_sha256)
