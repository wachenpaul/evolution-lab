"""Versioned capability metadata, observed use and comparison conditions.

These records describe digests from the trusted archive. They grant no runtime
permissions and do not load, invoke or inherit executable code.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, replace
from enum import Enum
from graphlib import CycleError, TopologicalSorter
import hashlib
import json
import math
import re

from .evaluation import Split, TrainingEvidence
from .run_manifest import MAX_SAFE_INTEGER, RunManifest, SHA256


_IDENTIFIER = re.compile(r'[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*')


def _validate_sha256(value: str) -> None:
    if type(value) is not str or SHA256.fullmatch(value) is None:
        raise ValueError('expected a canonical SHA-256 digest')


def _validate_identifier(value: str) -> None:
    if type(value) is not str or len(value) > 64 or _IDENTIFIER.fullmatch(value) is None:
        raise ValueError('invalid capability identifier')


def _immutable_items(items: tuple, item_type: type) -> bool:
    return type(items) is tuple and all(type(item) is item_type for item in items)


def _json(record: dict) -> str:
    return json.dumps(record, sort_keys=True, separators=(',', ':'), ensure_ascii=True)


class CapabilityKind(str, Enum):
    SKILL = 'skill'
    TOOL = 'tool'
    KNOWLEDGE = 'knowledge'
    LIBRARY = 'library'


@dataclass(frozen=True, order=True, slots=True)
class CapabilityKey:
    name: str
    version: int

    def __post_init__(self) -> None:
        _validate_identifier(self.name)
        if type(self.version) is not int or not 1 <= self.version <= MAX_SAFE_INTEGER:
            raise ValueError('invalid capability version')


@dataclass(frozen=True, slots=True)
class TrainingReference:
    source_sha256: str
    event_sequence: int
    split: Split

    def __post_init__(self) -> None:
        _validate_sha256(self.source_sha256)
        if self.split is not Split.TRAIN:
            raise ValueError('capability learning requires training provenance')
        if type(self.event_sequence) is not int or not 1 <= self.event_sequence <= MAX_SAFE_INTEGER:
            raise ValueError('invalid training source event sequence')

    def record(self) -> dict:
        return {'source_sha256': self.source_sha256, 'event_sequence': self.event_sequence, 'split': self.split.value}


@dataclass(frozen=True, slots=True)
class CapabilityManifest:
    key: CapabilityKey
    kind: CapabilityKind
    body_sha256: str
    tests_sha256: str
    reviewed_sha256: str
    introduced_in_sha256: str
    policy_sha256: str
    dependencies: tuple[CapabilityKey, ...] = ()
    sources: tuple[TrainingReference, ...] = ()
    inputs: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    schema_version: int = field(default=1, init=False)

    def __post_init__(self) -> None:
        if type(self.key) is not CapabilityKey or type(self.kind) is not CapabilityKind:
            raise ValueError('capability manifest requires a versioned key and typed kind')
        for value in (self.body_sha256, self.tests_sha256, self.reviewed_sha256,
                      self.introduced_in_sha256, self.policy_sha256):
            _validate_sha256(value)
        for items, item_type in ((self.dependencies, CapabilityKey), (self.sources, TrainingReference),
                                 (self.inputs, str), (self.tags, str)):
            if not _immutable_items(items, item_type) or len(items) != len(set(items)):
                raise ValueError('capability metadata requires unique immutable entries')
        for identifier in (*self.inputs, *self.tags):
            _validate_identifier(identifier)
        object.__setattr__(self, 'dependencies', tuple(sorted(self.dependencies)))
        object.__setattr__(self, 'tags', tuple(sorted(self.tags)))
        object.__setattr__(self, 'sources', tuple(sorted(self.sources,
                            key=lambda source: (source.source_sha256, source.event_sequence))))

    def record(self) -> dict:
        record = asdict(self)
        record['sources'] = [source.record() for source in self.sources]
        return record


@dataclass(frozen=True, slots=True)
class CapabilityUsage:
    graph_sha256: str
    key: CapabilityKey
    run_sha256: str
    invocations: int
    evidence: TrainingEvidence

    def __post_init__(self) -> None:
        _validate_sha256(self.graph_sha256)
        _validate_sha256(self.run_sha256)
        if type(self.key) is not CapabilityKey or type(self.evidence) is not TrainingEvidence:
            raise ValueError('observations require a known capability key and released training evidence')
        if type(self.invocations) is not int or not 1 <= self.invocations <= MAX_SAFE_INTEGER:
            raise ValueError('invalid capability invocation count')
        case_id, passed, score = self.evidence.case_id, self.evidence.passed, self.evidence.score
        if (type(case_id) is not str or not case_id.strip() or len(case_id) > 160 or not case_id.isprintable()
            or type(passed) is not bool or type(score) not in (int, float) or not 0 <= score <= 1
        ):
            raise ValueError('invalid training observation')


@dataclass(frozen=True, slots=True)
class UsageSummary:
    key: CapabilityKey
    cases: int
    passes: int
    invocations: int
    mean_score: float | None


@dataclass(frozen=True, slots=True)
class CapabilityGraph:
    policy_sha256: str
    manifests: tuple[CapabilityManifest, ...]
    schema_version: int = field(default=1, init=False)
    sha256: str = field(init=False)
    dependency_order: tuple[CapabilityKey, ...] = field(init=False)

    def __post_init__(self) -> None:
        _validate_sha256(self.policy_sha256)
        if not _immutable_items(self.manifests, CapabilityManifest):
            raise ValueError('capability graph requires immutable manifests')
        ordered = tuple(sorted(self.manifests, key=lambda manifest: manifest.key))
        keys = {manifest.key for manifest in ordered}
        if len(keys) != len(ordered):
            raise ValueError('duplicate capability version')
        for manifest in ordered:
            if manifest.policy_sha256 != self.policy_sha256:
                raise ValueError('capability manifest policy differs from the graph policy')
            if any(dependency not in keys for dependency in manifest.dependencies):
                raise ValueError('unknown capability dependency')
        edges = {manifest.key: tuple(sorted(manifest.dependencies)) for manifest in ordered}
        try:
            dependency_order = tuple(TopologicalSorter(edges).static_order())
        except CycleError:
            raise ValueError('cyclic capability dependencies') from None
        object.__setattr__(self, 'manifests', ordered)
        object.__setattr__(self, 'dependency_order', dependency_order)
        canonical = _json(self._record())
        object.__setattr__(self, 'sha256', hashlib.sha256(canonical.encode('ascii')).hexdigest())

    def _record(self) -> dict:
        return {'schema_version': self.schema_version, 'policy_sha256': self.policy_sha256,
                'dependency_order': [asdict(key) for key in self.dependency_order],
                'manifests': [manifest.record() for manifest in self.manifests]}

    def export(self) -> str:
        return _json(dict(self._record(), sha256=self.sha256))

    def discover(self, *, kind: CapabilityKind | None = None, tag: str | None = None) -> tuple[CapabilityManifest, ...]:
        if kind is not None and type(kind) is not CapabilityKind:
            raise ValueError('expected a typed capability kind')
        if tag is not None:
            _validate_identifier(tag)
        return tuple(manifest for manifest in self.manifests
                     if (kind is None or manifest.kind is kind) and (tag is None or tag in manifest.tags))

    def report_usage(self, observations: Iterable[CapabilityUsage]) -> tuple[UsageSummary, ...]:
        """Summarize observed train case/runs per capability without causal inference."""
        groups: dict[CapabilityKey, list[CapabilityUsage]] = {manifest.key: [] for manifest in self.manifests}
        seen = set()
        for item in observations:
            if type(item) is not CapabilityUsage or item.graph_sha256 != self.sha256 or item.key not in groups:
                raise ValueError('observation requires a capability in the pinned graph')
            observation_key = item.key, item.run_sha256, item.evidence.case_id
            if observation_key in seen:
                raise ValueError('duplicate capability observation for one case and run')
            seen.add(observation_key)
            groups[item.key].append(item)
        return tuple(UsageSummary(key, len(items), sum(item.evidence.passed for item in items),
                                  sum(item.invocations for item in items),
                                  math.fsum(sorted(item.evidence.score for item in items)) / len(items) if items else None)
                     for key, items in groups.items())


@dataclass(frozen=True, slots=True)
class TrainingFinding:
    statement: str
    sources: tuple[TrainingReference, ...]

    def __post_init__(self) -> None:
        if (type(self.statement) is not str or not self.statement.strip()
            or len(self.statement) > 2000 or not self.statement.isprintable()
            or not self.sources or not _immutable_items(self.sources, TrainingReference)
        ):
            raise ValueError('a bounded training finding needs trusted source citations')

    def record(self) -> dict:
        return {'statement': self.statement, 'sources': [source.record() for source in self.sources]}


class HypothesisVerdict(str, Enum):
    SUPPORTED = 'supported'
    REJECTED = 'rejected'
    INCONCLUSIVE = 'inconclusive'


@dataclass(frozen=True, slots=True)
class HypothesisDecision:
    hypothesis_sha256: str
    verdict: HypothesisVerdict
    training_evidence_sha256: str
    review_sha256: str
    evidence_split: Split

    def __post_init__(self) -> None:
        for value in (self.hypothesis_sha256, self.training_evidence_sha256, self.review_sha256):
            _validate_sha256(value)
        if type(self.verdict) is not HypothesisVerdict:
            raise ValueError('expected a reviewed hypothesis verdict')
        if self.evidence_split is not Split.TRAIN:
            raise ValueError('experiment learning requires training provenance')

    def record(self) -> dict:
        return dict(asdict(self), evidence_split=self.evidence_split.value)


@dataclass(frozen=True, slots=True)
class ExperimentMemory:
    graph: CapabilityGraph
    inherited: tuple[CapabilityKey, ...]
    findings: tuple[TrainingFinding, ...]
    hypotheses: tuple[HypothesisDecision, ...]
    schema_version: int = field(default=1, init=False)

    def __post_init__(self) -> None:
        if (type(self.graph) is not CapabilityGraph or not _immutable_items(self.inherited, CapabilityKey)
            or not _immutable_items(self.findings, TrainingFinding)
            or not _immutable_items(self.hypotheses, HypothesisDecision)
        ):
            raise ValueError('experiment memory requires typed immutable provenance')
        keys = {manifest.key for manifest in self.graph.manifests}
        if len(set(self.inherited)) != len(self.inherited) or not set(self.inherited) <= keys:
            raise ValueError('inherited capabilities must exist in the pinned graph')
        if len({item.hypothesis_sha256 for item in self.hypotheses}) != len(self.hypotheses):
            raise ValueError('duplicate hypothesis in the reviewed experiment memory')

    def export(self) -> str:
        return _json({'schema_version': self.schema_version, 'graph_sha256': self.graph.sha256,
                      'inherited': [asdict(key) for key in sorted(self.inherited)],
                      'findings': [finding.record() for finding in self.findings],
                      'hypotheses': [item.record() for item in sorted(self.hypotheses,
                                                                     key=lambda item: item.hypothesis_sha256)]})


class ExperimentMode(str, Enum):
    VANILLA = 'vanilla_compatible'
    EXPERIENCE = 'experience_only'
    CURRICULUM = 'curriculum_only'
    FULL = 'full_research'


@dataclass(frozen=True, slots=True)
class ComparisonArm:
    mode: ExperimentMode
    manifest: RunManifest

    def __post_init__(self) -> None:
        if type(self.mode) is not ExperimentMode or type(self.manifest) is not RunManifest:
            raise ValueError('comparison arms require a mode and pinned run manifest')


def comparable_arms(arms: Iterable[ComparisonArm]) -> tuple[ComparisonArm, ...]:
    """Validate the static match between the declared conditions of each arm."""
    ordered = tuple(arms)
    if len(ordered) < 2 or any(type(arm) is not ComparisonArm for arm in ordered):
        raise ValueError('a comparison requires at least two typed arms')
    if len({arm.mode for arm in ordered}) != len(ordered):
        raise ValueError('duplicate comparison mode')
    baseline = ordered[0].manifest
    if any(replace(arm.manifest, candidate_sha256=baseline.candidate_sha256) != baseline for arm in ordered[1:]):
        raise ValueError('comparison arms must share the same run conditions')
    return tuple(sorted(ordered, key=lambda arm: tuple(ExperimentMode).index(arm.mode)))
