"""Trusted curriculum and draft review over already verified benchmark data.

The caller supplies pinned suites, authoritative verifier records and
authenticated human decisions. This module cannot schedule jobs or run drafts.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from enum import Enum
import hashlib
import json

from .evaluation import CheckResult, Evaluation, Split, Verdict
from .run_manifest import MAX_SAFE_INTEGER, SHA256


def _require_digest(value: str) -> None:
    if type(value) is not str or SHA256.fullmatch(value) is None:
        raise ValueError('expected a canonical SHA-256 digest')


def _require_label(value: str) -> None:
    if type(value) is not str or not value.strip() or len(value) > 160 or not value.isprintable():
        raise ValueError('expected a bounded printable label')


def _require_integer(value: int, minimum: int, maximum: int = MAX_SAFE_INTEGER) -> None:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError('integer outside the allowed range')


def _digest(record: object) -> str:
    canonical = json.dumps(record, sort_keys=True, separators=(',', ':'), ensure_ascii=True)
    return hashlib.sha256(canonical.encode('ascii')).hexdigest()


class Pool(str, Enum):
    REGRESSION = 'regression'
    FRONTIER = 'frontier'
    EXPLORATION = 'exploration'
    STRETCH = 'stretch'


class Domain(str, Enum):
    SOFTWARE = 'software_engineering'
    LONG_HORIZON = 'long_horizon'
    BROWSER = 'browser_use'
    VISUAL = 'visual_gui'
    CROSS_ENVIRONMENT = 'cross_environment'


_POOL_WEIGHTS = dict(zip(Pool, (20, 50, 20, 10)))
_DOMAIN_WEIGHTS = dict(zip(Domain, (30, 25, 20, 15, 10)))


def _apportion(total, weights):
    denominator = sum(weights.values())
    shares = {key: divmod(total * weight, denominator) for key, weight in weights.items()}
    remainder = total - sum(whole for whole, _ in shares.values())
    extra = set(sorted(shares, key=lambda key: shares[key][1], reverse=True)[:remainder])
    return tuple((key, whole + (key in extra)) for key, (whole, _) in shares.items())


@dataclass(frozen=True, slots=True)
class ResourceBudget:
    total_units: int
    pool_units: tuple[tuple[Pool, int], ...]
    domain_units: tuple[tuple[Domain, int], ...]
    schema_version: int = field(default=1, init=False)

    def __post_init__(self) -> None:
        _require_integer(self.total_units, 0)
        for labels, members in ((self.pool_units, Pool), (self.domain_units, Domain)):
            if (type(labels) is not tuple or len(labels) != len(members)
                or any(type(pair) is not tuple or len(pair) != 2 for pair in labels)
                or any(label is not member for (label, _), member in zip(labels, members))
            ):
                raise ValueError('expected ordered immutable resource allocations')
            for _, units in labels:
                _require_integer(units, 0, self.total_units)
            if sum(units for _, units in labels) != self.total_units:
                raise ValueError('allocation must equal the total resource budget')


def allocate_budget(total_units: int, *, vision_enabled: bool = False) -> ResourceBudget:
    """Use deterministic largest remainders for the two independent policy margins."""
    _require_integer(total_units, 0)
    if type(vision_enabled) is not bool:
        raise ValueError('vision eligibility must be explicit')
    weights = dict(_DOMAIN_WEIGHTS)
    if not vision_enabled:
        weights[Domain.VISUAL] = 0
    return ResourceBudget(total_units, _apportion(total_units, _POOL_WEIGHTS), _apportion(total_units, weights))


@dataclass(frozen=True, slots=True)
class ResourceUse:
    pool: Pool
    domain: Domain
    units: int

    def __post_init__(self) -> None:
        if type(self.pool) is not Pool or type(self.domain) is not Domain:
            raise ValueError('a charge requires one pool and one primary domain')
        _require_integer(self.units, 1)


def remaining_budget(plan: ResourceBudget, charges: Iterable[ResourceUse]) -> ResourceBudget:
    """Charge each unit once to the total and test both allocation margins."""
    pools = dict(plan.pool_units)
    domains = dict(plan.domain_units)
    remaining = plan.total_units
    for charge in charges:
        if type(charge) is not ResourceUse:
            raise ValueError('expected a reviewed resource charge')
        pools[charge.pool] -= charge.units
        domains[charge.domain] -= charge.units
        remaining -= charge.units
        if min(remaining, pools[charge.pool], domains[charge.domain]) < 0:
            raise ValueError('resource budget exceeded')
    return ResourceBudget(remaining, tuple(pools.items()), tuple(domains.items()))


@dataclass(frozen=True, slots=True)
class CurriculumCase:
    case_id: str
    capability: str
    difficulty: int
    split: Split
    case_sha256: str
    anchor: bool = False
    validation_release_sha256: str | None = None

    def __post_init__(self) -> None:
        _require_label(self.case_id)
        _require_label(self.capability)
        _require_integer(self.difficulty, 1, 6)
        _require_digest(self.case_sha256)
        if type(self.anchor) is not bool:
            raise ValueError('anchor status must be explicit')
        if self.split is Split.VALIDATION:
            _require_digest(self.validation_release_sha256)
        elif self.split is not Split.TRAIN or self.validation_release_sha256 is not None:
            raise ValueError('curriculum case requires training or explicitly released validation')


@dataclass(frozen=True, slots=True)
class CurriculumSuite:
    sha256: str
    cases: tuple[CurriculumCase, ...]
    anchor_sha256: str = field(init=False)
    schema_version: int = field(default=1, init=False)

    def __post_init__(self) -> None:
        _require_digest(self.sha256)
        if type(self.cases) is not tuple or any(type(case) is not CurriculumCase for case in self.cases):
            raise ValueError('expected immutable curriculum cases')
        if len({case.case_id for case in self.cases}) != len(self.cases):
            raise ValueError('duplicate curriculum case ID')
        if len({case.case_sha256 for case in self.cases}) != len(self.cases):
            raise ValueError('duplicate curriculum case content')
        anchors = sorted((case.case_id, case.case_sha256, case.capability, case.difficulty, case.split.value)
                         for case in self.cases if case.anchor)
        if not anchors:
            raise ValueError('a curriculum suite requires a fixed anchor')
        object.__setattr__(self, 'anchor_sha256', _digest(anchors))


@dataclass(frozen=True, slots=True)
class CurriculumEvidence:
    suite_sha256: str
    case_sha256: str
    result: Evaluation

    def __post_init__(self) -> None:
        _require_digest(self.suite_sha256)
        _require_digest(self.case_sha256)
        if type(self.result) is not Evaluation or self.result.split not in (Split.TRAIN, Split.VALIDATION):
            raise ValueError('curriculum evidence requires a released verifier result')
        _require_label(self.result.case_id)
        verdict, score = self.result.verdict, self.result.score
        checks = self.result.checks
        if verdict is Verdict.INVALID_OBSERVATION and score is None and checks == ():
            return
        if verdict not in (Verdict.PASS, Verdict.FAIL) or type(score) not in (int, float) or not 0 <= score <= 1:
            raise ValueError('invalid curriculum verdict or score')
        if (type(checks) is not tuple
            or any(type(check) is not CheckResult or type(check.passed) is not bool
                   or type(check.critical) is not bool for check in checks)
            or not any(check.critical for check in checks)
        ):
            raise ValueError('curriculum evidence requires verifier checks')
        passed = all(check.passed for check in checks if check.critical)
        if passed != (verdict is Verdict.PASS) or score != sum(check.passed for check in checks) / len(checks):
            raise ValueError('verifier checks disagree with the curriculum verdict or score')


@dataclass(frozen=True, slots=True)
class CurriculumPolicy:
    min_cases: int = 8
    promotion_percent: int = 85
    practice_percent: int = 50
    max_difficulty: int = 6

    def __post_init__(self) -> None:
        _require_integer(self.min_cases, 2)
        _require_integer(self.promotion_percent, 1, 100)
        _require_integer(self.practice_percent, 0, self.promotion_percent - 1)
        _require_integer(self.max_difficulty, 1, 6)


class FrontierAction(str, Enum):
    COLLECT_MORE = 'collect_more'
    PRACTICE_SUBSKILLS = 'practice_subskills'
    STAY = 'stay'
    ADVANCE = 'advance'
    AT_CEILING = 'at_ceiling'


@dataclass(frozen=True, slots=True)
class FrontierAssessment:
    action: FrontierAction
    next_difficulty: int
    cases: int
    passes: int
    invalid_cases: int
    anchor_cases: int
    anchor_passes: int
    schema_version: int = field(default=1, init=False)


def assess_frontier(suite: CurriculumSuite, outcomes: Iterable[CurriculumEvidence], *,
                    capability: str, difficulty: int,
                    policy: CurriculumPolicy = CurriculumPolicy()) -> FrontierAssessment:
    """Calculate pilot frontier advice from distinct fresh cases at the current level."""
    _require_label(capability)
    _require_integer(difficulty, 1, policy.max_difficulty)
    assigned = {case.case_id: case for case in suite.cases}
    seen = set()
    cases = passes = invalid = anchor_cases = anchor_passes = 0
    for item in outcomes:
        if type(item) is not CurriculumEvidence or item.suite_sha256 != suite.sha256:
            raise ValueError('evidence must match the pinned curriculum suite')
        result = item.result
        case = assigned.get(result.case_id)
        if case is None or case.case_sha256 != item.case_sha256 or case.split is not result.split:
            raise ValueError('evidence must match an eligible curriculum case')
        if case.case_id in seen:
            raise ValueError('duplicate curriculum result for one case')
        seen.add(case.case_id)
        if case.capability != capability or case.difficulty != difficulty:
            continue
        if result.verdict is Verdict.INVALID_OBSERVATION:
            invalid += 1
        elif case.anchor:
            anchor_cases += 1
            anchor_passes += result.verdict is Verdict.PASS
        else:
            cases += 1
            passes += result.verdict is Verdict.PASS

    next_difficulty = difficulty
    if cases < policy.min_cases:
        action = FrontierAction.COLLECT_MORE
    elif passes * 100 >= policy.promotion_percent * cases:
        if difficulty < policy.max_difficulty:
            action = FrontierAction.ADVANCE
            next_difficulty += 1
        else:
            action = FrontierAction.AT_CEILING
    elif passes * 100 <= policy.practice_percent * cases:
        action = FrontierAction.PRACTICE_SUBSKILLS
    else:
        action = FrontierAction.STAY
    return FrontierAssessment(action, next_difficulty, cases, passes, invalid, anchor_cases, anchor_passes)


class FactoryState(str, Enum):
    QUARANTINED = 'quarantined'
    VALIDATED = 'validated'
    APPROVED = 'approved'
    REJECTED = 'rejected'


@dataclass(frozen=True, slots=True)
class BenchmarkDraft:
    family: str
    version: int
    author: str
    specification_sha256: str
    sha256: str = field(init=False)

    def __post_init__(self) -> None:
        _require_label(self.family)
        _require_integer(self.version, 1)
        _require_label(self.author)
        _require_digest(self.specification_sha256)
        pin = _digest((1, self.family, self.version, self.author, self.specification_sha256))
        object.__setattr__(self, 'sha256', pin)


@dataclass(frozen=True, slots=True)
class FactoryValidation:
    draft_sha256: str
    validator: str
    reference_sha256: str
    verifier_sha256: str
    report_sha256: str
    reference_passed: bool
    negative_cases: int
    negatives_rejected: int
    verifier_reviewed: bool

    def __post_init__(self) -> None:
        for pin in (self.draft_sha256, self.reference_sha256, self.verifier_sha256, self.report_sha256):
            _require_digest(pin)
        _require_label(self.validator)
        _require_integer(self.negative_cases, 1)
        _require_integer(self.negatives_rejected, 0, self.negative_cases)
        if type(self.reference_passed) is not bool or type(self.verifier_reviewed) is not bool:
            raise ValueError('reference and verifier evidence must be explicit')

    @property
    def passed(self) -> bool:
        return self.reference_passed and self.verifier_reviewed and self.negatives_rejected == self.negative_cases


@dataclass(frozen=True, slots=True)
class FactoryDecision:
    draft_sha256: str
    reviewer: str
    report_sha256: str
    approved: bool

    def __post_init__(self) -> None:
        _require_digest(self.draft_sha256)
        _require_label(self.reviewer)
        _require_digest(self.report_sha256)
        if type(self.approved) is not bool:
            raise ValueError('approval must be an explicit decision')


@dataclass(frozen=True, slots=True)
class FactoryRecord:
    draft: BenchmarkDraft
    state: FactoryState = FactoryState.QUARANTINED
    validation: FactoryValidation | None = None
    decision: FactoryDecision | None = None
    validation_attempts: tuple[FactoryValidation, ...] = ()
    schema_version: int = field(default=1, init=False)


class BenchmarkFactory:
    """In-memory review queue owned by a single trusted operator service."""

    def __init__(self) -> None:
        self._records: dict[str, FactoryRecord] = {}
        self._families: set[tuple[str, int]] = set()

    def submit(self, draft: BenchmarkDraft) -> FactoryRecord:
        if type(draft) is not BenchmarkDraft:
            raise ValueError('expected a typed benchmark draft')
        family_version = draft.family, draft.version
        if family_version in self._families:
            raise ValueError('duplicate benchmark family version')
        self._families.add(family_version)
        record = FactoryRecord(draft)
        self._records[draft.sha256] = record
        return record

    def record_validation(self, evidence: FactoryValidation) -> FactoryRecord:
        if type(evidence) is not FactoryValidation:
            raise ValueError('expected independent validation evidence')
        record = self._records.get(evidence.draft_sha256)
        if record is None or record.state is not FactoryState.QUARANTINED:
            raise ValueError('validation requires a quarantined draft')
        if record.draft.author == evidence.validator:
            raise ValueError('a draft must have an independent validator')
        for earlier in record.validation_attempts:
            if earlier.report_sha256 == evidence.report_sha256:
                if earlier == evidence:
                    return record
                raise ValueError('validation report conflicts with recorded evidence')
        state = FactoryState.VALIDATED if evidence.passed else FactoryState.QUARANTINED
        updated = replace(record, state=state, validation=evidence,
                          validation_attempts=(*record.validation_attempts, evidence))
        self._records[evidence.draft_sha256] = updated
        return updated

    def decide(self, decision: FactoryDecision) -> FactoryRecord:
        if type(decision) is not FactoryDecision:
            raise ValueError('expected a manual review decision')
        record = self._records.get(decision.draft_sha256)
        if (record is None or record.state is not FactoryState.VALIDATED or record.validation is None
            or record.validation.report_sha256 != decision.report_sha256 or record.draft.author == decision.reviewer
        ):
            raise ValueError('manual review requires independently validated evidence for this draft')
        state = FactoryState.APPROVED if decision.approved else FactoryState.REJECTED
        updated = replace(record, state=state, decision=decision)
        self._records[decision.draft_sha256] = updated
        return updated

    def records(self) -> tuple[FactoryRecord, ...]:
        return tuple(sorted(self._records.values(), key=lambda record: (record.draft.family, record.draft.version)))

    def eligible(self) -> tuple[BenchmarkDraft, ...]:
        return tuple(record.draft for record in self.records() if record.state is FactoryState.APPROVED)
