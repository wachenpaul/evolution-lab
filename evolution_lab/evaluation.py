"""Data contracts for evaluating trusted fixture state independently of the agent.

Only the broker supplies ``PublicTask`` to an agent. The case definition,
observations and evaluation results stay with the trusted verifier. The caller
must collect observations directly from the trusted fixture after the task. This
module supplies no isolation, executes no agents and accepts no agent claims.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import Enum


Scalar = str | int | bool | None


def _is_scalar(value: object) -> bool:
    return value is None or type(value) in (str, int, bool)


def _is_label(value: object) -> bool:
    return type(value) is str and bool(value.strip())


class Split(Enum):
    TRAIN = "train"
    VALIDATION = "validation"
    LOCKED_HOLDOUT = "locked_holdout"


class Verdict(Enum):
    PASS = "pass"
    FAIL = "fail"
    INVALID_OBSERVATION = "invalid_observation"


@dataclass(frozen=True, slots=True)
class PublicTask:
    """The complete agent-facing task projection."""

    instructions: str
    inputs: tuple[tuple[str, Scalar], ...] = ()
    schema_version: int = field(default=1, init=False)

    def __post_init__(self) -> None:
        if not _is_label(self.instructions) or type(self.inputs) is not tuple:
            raise ValueError("a public task requires instructions and immutable inputs")
        names = set()
        for item in self.inputs:
            if type(item) is not tuple or len(item) != 2:
                raise ValueError("expected a public input name and value")
            name, value = item
            if not _is_label(name) or name in names or not _is_scalar(value):
                raise ValueError("invalid or duplicate public input")
            names.add(name)


@dataclass(frozen=True, slots=True)
class Check:
    name: str
    field: str
    expected: Scalar
    critical: bool = True

    def __post_init__(self) -> None:
        if not _is_label(self.name) or not _is_label(self.field):
            raise ValueError("a check requires a name and a trusted observation field")
        if not _is_scalar(self.expected) or type(self.critical) is not bool:
            raise ValueError("invalid check expectation or critical flag")


@dataclass(frozen=True, slots=True)
class TrustedCase:
    case_id: str
    split: Split
    public_task: PublicTask
    checks: tuple[Check, ...]
    schema_version: int = field(default=1, init=False)

    def __post_init__(self) -> None:
        if not _is_label(self.case_id) or not isinstance(self.split, Split):
            raise ValueError("a trusted case requires an ID and a declared split")
        if type(self.public_task) is not PublicTask:
            raise ValueError("a trusted case requires an explicit public projection")
        if type(self.checks) is not tuple or any(type(check) is not Check for check in self.checks):
            raise ValueError("a trusted case requires immutable verifier checks")
        if not any(check.critical for check in self.checks):
            raise ValueError("a trusted case requires at least one critical check")
        if len({check.name for check in self.checks}) != len(self.checks):
            raise ValueError("duplicate check name")


@dataclass(frozen=True, slots=True)
class CheckResult:
    name: str
    critical: bool
    passed: bool


@dataclass(frozen=True, slots=True)
class Evaluation:
    """Authoritative verifier result for the trusted evaluation store."""

    case_id: str
    split: Split
    verdict: Verdict
    score: float | None = None
    checks: tuple[CheckResult, ...] = ()
    schema_version: int = field(default=1, init=False)


@dataclass(frozen=True, slots=True)
class TrainingEvidence:
    case_id: str
    passed: bool
    score: float
    schema_version: int = field(default=1, init=False)


def verify(case: TrustedCase, *, observed_state: object) -> Evaluation:
    """Compare a trusted state capture with the private requirements of a case."""
    state = observed_state.copy() if type(observed_state) is dict else None
    if (state is None
        or any(type(name) is not str or not _is_scalar(value) for name, value in state.items())
        or state.keys() != {check.field for check in case.checks}
    ):
        return Evaluation(case.case_id, case.split, Verdict.INVALID_OBSERVATION)

    checks = []
    for check in case.checks:
        actual = state[check.field]
        passed = type(actual) is type(check.expected) and actual == check.expected
        checks.append(CheckResult(check.name, check.critical, passed))
    passed = all(check.passed for check in checks if check.critical)
    score = sum(check.passed for check in checks) / len(checks)
    verdict = Verdict.PASS if passed else Verdict.FAIL
    return Evaluation(case.case_id, case.split, verdict, score, tuple(checks))


def release_training_evidence(results: Iterable[Evaluation]) -> tuple[TrainingEvidence, ...]:
    """Project trusted training results without exposing other splits or check internals."""
    return tuple(
        TrainingEvidence(result.case_id, result.verdict is Verdict.PASS, result.score)
        for result in results
        if result.split is Split.TRAIN and result.verdict in (Verdict.PASS, Verdict.FAIL)
        and result.score is not None
    )
