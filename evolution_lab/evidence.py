"""Trusted paired evaluation of immutable candidate snapshots.

Plans and observations are constructed by the trusted evaluator. This module
compares completed records and neither runs candidates nor grants promotion.
Only ``MutationReview.training_view()`` belongs in a learning context.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace
from enum import Enum
from random import Random
from statistics import mean

from .evaluation import Evaluation, Split, Verdict
from .run_manifest import MAX_SAFE_INTEGER, RunManifest, SHA256
from .snapshot import FileIdentity, SnapshotIdentity


MAX_PAIRS = 1_000
_LABEL = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}')


class MutationState(Enum):
    PENDING = 'pending'
    REJECTED = 'rejected'
    NO_OP = 'no_op'
    COMMITTED = 'committed'


class EvidenceOutcome(Enum):
    NOT_EVALUATED = 'not_evaluated'
    INCONCLUSIVE = 'inconclusive'
    OBSERVED_GAIN = 'observed_gain'
    VERIFIED_GAIN = 'verified_gain'
    REGRESSION = 'regression'


class Failure(Enum):
    AGENT_TIMEOUT = 'agent_timeout'
    AGENT_BUDGET = 'agent_budget'
    INFRASTRUCTURE = 'infrastructure'
    VERIFIER = 'verifier'
    CANCELLED = 'cancelled'


_INVALID_PAIR_FAILURES = {Failure.INFRASTRUCTURE, Failure.VERIFIER, Failure.CANCELLED}


def _integer(value, low=0, high=MAX_SAFE_INTEGER):
    return type(value) is int and low <= value <= high


def _number(value, low, high):
    return type(value) in (float, int) and low <= value <= high


@dataclass(frozen=True, slots=True)
class Screen:
    integrity_passed: bool | None = None
    smoke_passed: bool | None = None

    def __post_init__(self):
        if any(value is not None and type(value) is not bool for value in (self.integrity_passed, self.smoke_passed)):
            raise ValueError('screen requires typed trusted verdicts')


@dataclass(frozen=True, slots=True)
class ComparisonPolicy:
    minimum_tasks: int = 5
    minimum_effect: float = 0.05
    confidence: float = 0.95
    bootstrap_samples: int = 2_000
    resampling_seed: int = 0
    planned_comparisons: int = 1

    def __post_init__(self):
        if (not _integer(self.minimum_tasks, 2, MAX_PAIRS)
            or not _number(self.minimum_effect, 0.0001, 1)
            or not _number(self.confidence, 0.5, 0.999)
            or not _integer(self.bootstrap_samples, 100, 5_000)
            or not _integer(self.resampling_seed)
            or not _integer(self.planned_comparisons, 1, 1_000)):
            raise ValueError('invalid comparison policy')


@dataclass(frozen=True, slots=True)
class TrialKey:
    case_id: str
    domain: str
    verifier_sha256: str
    seed: int | None
    repetition: int

    def __post_init__(self):
        if (any(type(value) is not str or not _LABEL.fullmatch(value) for value in (self.case_id, self.domain))
            or type(self.verifier_sha256) is not str or not SHA256.fullmatch(self.verifier_sha256)
            or (self.seed is not None and not _integer(self.seed))
            or not _integer(self.repetition)):
            raise ValueError('invalid trial key')


@dataclass(frozen=True, slots=True)
class AssessmentPlan:
    parent: RunManifest
    child: RunManifest
    split: Split
    keys: tuple[TrialKey, ...]
    policy: ComparisonPolicy

    def __post_init__(self):
        if (type(self.parent) is not RunManifest or type(self.child) is not RunManifest
            or replace(self.parent, candidate_sha256=self.child.candidate_sha256) != self.child):
            raise ValueError('paired run manifests differ outside their candidate snapshot')
        if (type(self.split) is not Split or type(self.policy) is not ComparisonPolicy
            or type(self.keys) is not tuple or not 1 <= len(self.keys) <= MAX_PAIRS
            or any(type(key) is not TrialKey for key in self.keys)):
            raise ValueError('invalid comparison plan')
        settings = {}
        repetitions = set()
        for key in self.keys:
            condition = (key.domain, key.verifier_sha256)
            if settings.setdefault(key.case_id, condition) != condition or (key.case_id, key.repetition) in repetitions:
                raise ValueError('inconsistent or duplicate planned case repetition')
            repetitions.add((key.case_id, key.repetition))


@dataclass(frozen=True, slots=True)
class ResourceCost:
    wall_seconds: float
    prompt_tokens: int
    completion_tokens: int
    tool_calls: int

    def __post_init__(self):
        if (not _number(self.wall_seconds, 0, MAX_SAFE_INTEGER)
            or not all(_integer(value) for value in (self.prompt_tokens, self.completion_tokens, self.tool_calls))):
            raise ValueError('invalid measured resource cost')


@dataclass(frozen=True, slots=True)
class Trial:
    key: TrialKey
    manifest: RunManifest
    child: bool
    evaluation: Evaluation | None = None
    failure: Failure | None = None
    cost: ResourceCost | None = None

    def __post_init__(self):
        if (type(self.key) is not TrialKey or type(self.manifest) is not RunManifest or type(self.child) is not bool
            or (self.evaluation is None) == (self.failure is None)
            or (self.evaluation is not None and type(self.evaluation) is not Evaluation)
            or (self.failure is not None and type(self.failure) is not Failure)
            or (self.cost is not None and type(self.cost) is not ResourceCost)):
            raise ValueError('trial requires one typed evaluation or failure')


@dataclass(frozen=True, slots=True)
class TaskDelta:
    case_id: str
    domain: str
    repetitions: int
    parent_score: float
    child_score: float
    parent_pass_rate: float
    child_pass_rate: float

    @property
    def delta(self) -> float:
        return self.child_score - self.parent_score


@dataclass(frozen=True, slots=True)
class DomainMetrics:
    domain: str
    task_count: int
    score_delta: float
    pass_rate_delta: float


@dataclass(frozen=True, slots=True)
class ExcludedPair:
    key: TrialKey
    reasons: tuple[Failure, ...]


@dataclass(frozen=True, slots=True)
class BreakEvenTasks:
    wall_seconds: int | None
    prompt_tokens: int | None
    completion_tokens: int | None
    tool_calls: int | None


_COST_FIELDS = ('wall_seconds', 'prompt_tokens', 'completion_tokens', 'tool_calls')


@dataclass(frozen=True, slots=True)
class CostTotals:
    wall_seconds: float
    prompt_tokens: int
    completion_tokens: int
    tool_calls: int


@dataclass(frozen=True, slots=True)
class CostComparison:
    parent: CostTotals
    child: CostTotals
    measured_pairs: int

    def break_even_tasks(self, mutation_cost: ResourceCost) -> BreakEvenTasks:
        """Project break-even per metric from measured average savings per pair."""
        counts = []
        for field in _COST_FIELDS:
            saving = getattr(self.parent, field) - getattr(self.child, field)
            if saving <= 0:
                counts.append(None)
            else:
                projected = getattr(mutation_cost, field) * self.measured_pairs / saving
                counts.append(math.ceil(projected) if projected <= MAX_SAFE_INTEGER else None)
        return BreakEvenTasks(*counts)


@dataclass(frozen=True, slots=True)
class SplitReport:
    parent: RunManifest
    child: RunManifest
    split: Split
    policy: ComparisonPolicy
    mutation_state: MutationState
    outcome: EvidenceOutcome
    planned_case_ids: tuple[str, ...]
    task_deltas: tuple[TaskDelta, ...]
    domains: tuple[DomainMetrics, ...]
    pair_count: int
    missing_pairs: int
    exclusions: tuple[ExcludedPair, ...]
    attempt_failures: tuple[tuple[Failure, int], ...]
    score_delta: float | None
    interval: tuple[float, float] | None
    pass_rate_delta: float | None
    costs: CostComparison | None

    @property
    def task_count(self) -> int:
        return len(self.task_deltas)


@dataclass(frozen=True, slots=True)
class MutationReview:
    training: SplitReport
    holdout: SplitReport | None
    outcome: EvidenceOutcome

    def training_view(self) -> SplitReport:
        """Return the training report without the final review outcome or holdout references."""
        return self.training


@dataclass(frozen=True, slots=True)
class FileChange:
    path: str
    before: FileIdentity | None
    after: FileIdentity | None


def describe_changes(parent: SnapshotIdentity, child: SnapshotIdentity) -> tuple[FileChange, ...]:
    """List changed entries using identities already verified by the trusted snapshot store."""
    if (type(parent) is not SnapshotIdentity or type(child) is not SnapshotIdentity
        or parent.schema_version != child.schema_version):
        raise ValueError('comparable snapshot identities required')
    before = {item.path: item for item in parent.files}
    after = {item.path: item for item in child.files}
    return tuple(FileChange(path, before.get(path), after.get(path)) for path in sorted(before.keys() | after.keys())
                 if before.get(path) != after.get(path))


def _mutation_state(plan, screen):
    if False in (screen.integrity_passed, screen.smoke_passed):
        return MutationState.REJECTED
    if plan.parent.candidate_sha256 == plan.child.candidate_sha256:
        return MutationState.NO_OP
    if None in (screen.integrity_passed, screen.smoke_passed):
        return MutationState.PENDING
    return MutationState.COMMITTED


def _observation(trial, split):
    if trial.failure is not None:
        return 0.0, False, trial.failure
    result = trial.evaluation
    if result.case_id != trial.key.case_id or result.split is not split:
        raise ValueError('evaluation does not match planned case and split')
    if result.verdict is Verdict.INVALID_OBSERVATION:
        return 0.0, False, Failure.VERIFIER
    if result.verdict not in (Verdict.PASS, Verdict.FAIL) or not _number(result.score, 0, 1):
        raise ValueError('invalid completed verifier result')
    return result.score, result.verdict is Verdict.PASS, None


def _interval(deltas, policy):
    tail = (1 - policy.confidence) / (2 * policy.planned_comparisons)
    if len(deltas) < 2 or tail * policy.bootstrap_samples < 1:
        return None
    rng = Random(policy.resampling_seed)
    size = len(deltas)
    bootstrap = sorted(sum(rng.choices(deltas, k=size)) / size for _ in range(policy.bootstrap_samples))
    endpoint = len(bootstrap) - 1
    return bootstrap[math.floor(tail * endpoint)], bootstrap[math.ceil((1 - tail) * endpoint)]


def _total_cost(items):
    return CostTotals(*(sum(getattr(item, field) for item in items) for field in _COST_FIELDS))


def compare_assessment(plan: AssessmentPlan, trials: Iterable[Trial], screen: Screen) -> SplitReport:
    """Validate complete planned pairs and compare at the task level.

    Infrastructure, cancellation and verifier faults exclude affected pairs.
    Agent timeouts and budget revocations count as task failures. Results from
    partial plans are descriptive and cannot establish a gain or regression.
    """
    if type(plan) is not AssessmentPlan or type(screen) is not Screen:
        raise ValueError('typed assessment plan and screen required')
    expected_keys = set(plan.keys)
    indexed = {}
    failure_counts = Counter()
    for trial in trials:
        if type(trial) is not Trial or trial.key not in expected_keys:
            raise ValueError('unexpected trial or comparison condition')
        identity = (trial.key, trial.child)
        if identity in indexed or trial.manifest != (plan.child if trial.child else plan.parent):
            raise ValueError('duplicate trial or mismatched run manifest')
        score, passed, failure = _observation(trial, plan.split)
        indexed[identity] = (score, passed, failure, trial.cost)
        if failure is not None:
            failure_counts[failure] += 1

    pairs_by_case = defaultdict(list)
    parent_costs = []
    child_costs = []
    exclusions = []
    missing = 0
    pair_count = 0
    for key in sorted(plan.keys, key=lambda key: (key.case_id, key.repetition)):
        before, after = indexed.get((key, False)), indexed.get((key, True))
        if before is None or after is None:
            missing += 1
            continue
        reasons = tuple(failure for failure in (before[2], after[2]) if failure in _INVALID_PAIR_FAILURES)
        if reasons:
            exclusions.append(ExcludedPair(key, reasons))
            continue
        pairs_by_case[(key.case_id, key.domain)].append((before, after))
        pair_count += 1
        if before[3] is not None and after[3] is not None:
            parent_costs.append(before[3])
            child_costs.append(after[3])

    tasks = []
    domains = defaultdict(list)
    for (case_id, domain), pairs in pairs_by_case.items():
        task = TaskDelta(case_id, domain, len(pairs), mean(a[0] for a, _ in pairs), mean(b[0] for _, b in pairs),
                         mean(a[1] for a, _ in pairs), mean(b[1] for _, b in pairs))
        tasks.append(task)
        domains[domain].append(task)
    metrics = tuple(DomainMetrics(domain, len(group), mean(t.delta for t in group),
                                  mean(t.child_pass_rate - t.parent_pass_rate for t in group))
                    for domain, group in sorted(domains.items()))
    deltas = tuple(task.delta for task in tasks)
    interval = _interval(deltas, plan.policy)
    state = _mutation_state(plan, screen)
    outcome = EvidenceOutcome.INCONCLUSIVE
    if state in (MutationState.PENDING, MutationState.REJECTED) or not indexed:
        outcome = EvidenceOutcome.NOT_EVALUATED
    elif (state is MutationState.COMMITTED and len(tasks) >= plan.policy.minimum_tasks
          and not (missing or exclusions) and interval is not None):
        if interval[0] >= plan.policy.minimum_effect:
            outcome = EvidenceOutcome.OBSERVED_GAIN
        elif interval[1] <= -plan.policy.minimum_effect:
            outcome = EvidenceOutcome.REGRESSION

    costs = None
    if pair_count and len(parent_costs) == pair_count:
        costs = CostComparison(_total_cost(parent_costs), _total_cost(child_costs), pair_count)
    return SplitReport(plan.parent, plan.child, plan.split, plan.policy, state, outcome,
                       tuple(sorted({key.case_id for key in plan.keys})), tuple(tasks), metrics, pair_count,
                       missing, tuple(exclusions), tuple(sorted(failure_counts.items(), key=lambda item: item[0].value)),
                       mean(deltas) if tasks else None, interval,
                       mean(t.child_pass_rate - t.parent_pass_rate for t in tasks) if tasks else None, costs)


def review_mutation(training: SplitReport, holdout: SplitReport | None = None) -> MutationReview:
    """Combine evidence for human review, never for learning or selection."""
    if type(training) is not SplitReport or training.split is not Split.TRAIN:
        raise ValueError('training comparison required')
    outcome = training.outcome
    if holdout is not None:
        if (type(holdout) is not SplitReport or holdout.split is not Split.LOCKED_HOLDOUT
            or holdout.parent != training.parent or holdout.child != training.child
            or holdout.policy != training.policy or holdout.mutation_state is not training.mutation_state
            or not set(holdout.planned_case_ids).isdisjoint(training.planned_case_ids)):
            raise ValueError('holdout comparison must be disjoint and match the training comparison condition')
        if holdout.outcome is EvidenceOutcome.REGRESSION:
            outcome = EvidenceOutcome.REGRESSION
        elif outcome is EvidenceOutcome.OBSERVED_GAIN and holdout.outcome is EvidenceOutcome.OBSERVED_GAIN:
            outcome = EvidenceOutcome.VERIFIED_GAIN
    return MutationReview(training, holdout, outcome)
