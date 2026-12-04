"""Ordered gate for a predeclared candidate comparison.

All observations come from the trusted assessment service. The gate schedules
no workers and never releases locked evaluation details to learning callers.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from enum import Enum
from typing import TYPE_CHECKING

from .evaluation import Split
from .evidence import AssessmentPlan, EvidenceOutcome, MutationReview, Screen, SplitReport, Trial, compare_assessment, review_mutation
from .run_manifest import SHA256

if TYPE_CHECKING:
    from .mutation_reviews import MutationReviewStore, ReviewReceipt


class AssessmentStage(str, Enum):
    INTEGRITY = 'integrity'
    SMOKE = 'smoke'
    REGRESSION = 'regression'
    FRESH_TRAIN = 'fresh_train'
    REPEAT_TRAIN = 'repeat_train'
    HOLDOUT = 'holdout'


class AssessmentStatus(str, Enum):
    ACTIVE = 'active'
    NO_OP = 'no_op'
    REJECTED = 'rejected'
    INCONCLUSIVE = 'inconclusive'
    REVIEW_READY = 'review_ready'


@dataclass(frozen=True, slots=True)
class StagedProtocol:
    regression: AssessmentPlan
    fresh: AssessmentPlan
    repetition: AssessmentPlan
    holdout: AssessmentPlan

    def __post_init__(self):
        plans = (self.regression, self.fresh, self.repetition, self.holdout)
        if any(type(stage) is not AssessmentPlan for stage in plans):
            raise ValueError('staged protocol requires typed comparison plans')
        for stage, split in zip(plans, (Split.TRAIN, Split.TRAIN, Split.TRAIN, Split.LOCKED_HOLDOUT)):
            if (stage.split is not split or stage.parent != self.fresh.parent or stage.child != self.fresh.child
                    or stage.policy != self.fresh.policy):
                raise ValueError('stages must share the same snapshots and assessment policy')

        regression, fresh, repetition, holdout = ({key.case_id for key in stage.keys} for stage in plans)
        if (regression & fresh or (regression | fresh) & holdout or repetition != fresh):
            raise ValueError('stages must use disjoint regression, fresh and holdout cases and repeat the fresh cases')
        self.paired_training_plan()

    def paired_training_plan(self) -> AssessmentPlan:
        return replace(self.fresh, keys=self.fresh.keys + self.repetition.keys)


@dataclass(frozen=True, slots=True)
class ScreenEvidence:
    stage: AssessmentStage
    sha256: str
    passed: bool


@dataclass(frozen=True, slots=True)
class StageReport:
    stage: AssessmentStage
    comparison: SplitReport


class StagedAssessment:
    """Single-writer assessment state in the trusted research service."""

    def __init__(self, protocol: StagedProtocol):
        if type(protocol) is not StagedProtocol:
            raise ValueError('typed staged protocol required')
        self._protocol = protocol
        self._status = AssessmentStatus.ACTIVE
        self._stage: AssessmentStage | None = AssessmentStage.INTEGRITY
        self._checks: list[ScreenEvidence] = []
        self._training: list[StageReport] = []
        self._fresh_trials: tuple[Trial, ...] = ()
        self._combined: SplitReport | None = None
        self._review: MutationReview | None = None
        if protocol.fresh.parent.candidate_sha256 == protocol.fresh.child.candidate_sha256:
            self._finish(AssessmentStatus.NO_OP)

    @property
    def status(self) -> AssessmentStatus:
        return self._status

    @property
    def stage(self) -> AssessmentStage | None:
        return self._stage

    def _finish(self, status: AssessmentStatus) -> None:
        self._status = status
        self._stage = None

    def _require(self, stage: AssessmentStage) -> None:
        if self._status is not AssessmentStatus.ACTIVE or stage is not self._stage:
            raise ValueError('comparison stage is not currently authorized')

    def record_screen(self, stage: AssessmentStage, *, evidence_sha256: str, passed: bool) -> None:
        self._require(stage)
        if (stage not in (AssessmentStage.INTEGRITY, AssessmentStage.SMOKE)
                or type(evidence_sha256) is not str or SHA256.fullmatch(evidence_sha256) is None
                or type(passed) is not bool):
            raise ValueError('invalid trusted screening evidence')
        self._checks.append(ScreenEvidence(stage, evidence_sha256, passed))
        if not passed:
            self._finish(AssessmentStatus.REJECTED)
        else:
            self._stage = AssessmentStage.SMOKE if stage is AssessmentStage.INTEGRITY else AssessmentStage.REGRESSION

    def record_trials(self, stage: AssessmentStage, trials: Iterable[Trial]) -> SplitReport:
        self._require(stage)
        plan = {
            AssessmentStage.REGRESSION: self._protocol.regression,
            AssessmentStage.FRESH_TRAIN: self._protocol.fresh,
            AssessmentStage.REPEAT_TRAIN: self._protocol.repetition,
            AssessmentStage.HOLDOUT: self._protocol.holdout,
        }.get(stage)
        if plan is None:
            raise ValueError('this stage requires screening evidence')
        bounded = []
        for trial in trials:
            if len(bounded) >= 2 * len(plan.keys):
                raise ValueError('trial batch exceeds its declared plan')
            bounded.append(trial)
        trusted_screen = Screen(True, True)
        report = compare_assessment(plan, bounded, trusted_screen)
        if stage is AssessmentStage.HOLDOUT:
            if self._combined is None:
                raise ValueError('combined training evidence required')
            self._review = review_mutation(self._combined, report)
            self._finish(AssessmentStatus.REVIEW_READY)
            return report

        self._training.append(StageReport(stage, report))
        if report.missing_pairs or report.exclusions:
            self._finish(AssessmentStatus.INCONCLUSIVE)
        elif stage is AssessmentStage.REGRESSION:
            regressed = report.outcome is EvidenceOutcome.REGRESSION or any(
                task.child_pass_rate < task.parent_pass_rate or task.delta < -plan.policy.minimum_effect
                for task in report.task_deltas
            )
            if regressed:
                self._finish(AssessmentStatus.REJECTED)
            else:
                self._stage = AssessmentStage.FRESH_TRAIN
        elif report.outcome is not EvidenceOutcome.OBSERVED_GAIN:
            self._finish(AssessmentStatus.INCONCLUSIVE)
        elif stage is AssessmentStage.FRESH_TRAIN:
            self._fresh_trials = tuple(bounded)
            self._stage = AssessmentStage.REPEAT_TRAIN
        else:
            self._combined = compare_assessment(self._protocol.paired_training_plan(),
                                                (*self._fresh_trials, *bounded), trusted_screen)
            if self._combined.outcome is EvidenceOutcome.OBSERVED_GAIN:
                self._stage = AssessmentStage.HOLDOUT
            else:
                self._finish(AssessmentStatus.INCONCLUSIVE)
        return report

    def training_reports(self) -> tuple[StageReport, ...]:
        """Keep the training projection identical before and after the locked stage."""
        return tuple(self._training)

    def screen_evidence(self) -> tuple[ScreenEvidence, ...]:
        return tuple(self._checks)

    def operator_review(self) -> MutationReview:
        if self._review is None:
            raise ValueError('independent holdout review is unavailable')
        return self._review

    def persist_evidence(self, store: MutationReviewStore) -> ReviewReceipt:
        return store.publish_review(self.operator_review())
