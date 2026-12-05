"""Publish exactly reviewed training cases through the trusted generator registry."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .benchmarks import FAMILY_VERSION, MAX_CASES, BenchmarkSuite, CaseRequest, Difficulty, Family, build_suite
from .curriculum import FactoryState
from .evaluation import Split
from .factory_store import FactoryStore
from .run_manifest import SHA256


_MAX_BYTES = 64 * 1024


def _encoded(value: object) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True) + '\n').encode('ascii')


@dataclass(frozen=True, slots=True)
class PublishedTrainingSuite:
    suite: BenchmarkSuite = field(repr=False)
    contents: bytes = field(repr=False)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.contents).hexdigest()

    def write(self, destination: Path) -> None:
        """Publish an atomic, new operator file without replacing existing evidence."""
        with NamedTemporaryFile(dir=destination.parent, prefix='.training-suite-', delete=False) as pending:
            path = Path(pending.name)
            try:
                pending.write(self.contents)
                pending.flush()
                os.fsync(pending.fileno())
                pending.close()
                os.link(path, destination)
            finally:
                path.unlink()


def build_approved_training_suite(factory: FactoryStore, requests: tuple[CaseRequest, ...]) -> PublishedTrainingSuite:
    """Read one factory snapshot and revalidate the exact approved per-family cases."""
    if (type(requests) is not tuple or not 1 <= len(requests) <= MAX_CASES
            or any(type(request) is not CaseRequest or request.split is not Split.TRAIN for request in requests)):
        raise ValueError('publication requires a bounded immutable training-only plan')
    selected: dict[Family, list[CaseRequest]] = {}
    for request in requests:
        selected.setdefault(request.family, []).append(request)
    approved = {record.draft.family: record for record in factory.snapshot().records
                if record.state is FactoryState.APPROVED and record.draft.version == FAMILY_VERSION}
    pins = []
    for family, members in sorted(selected.items(), key=lambda item: item[0].value):
        record = approved.get(family.value)
        if record is None or record.validation is None or record.decision is None:
            raise ValueError('training publication requires independent validation and approval for every family')
        family_suite = build_suite(members)
        evidence = record.validation
        if family_suite.sha256 != record.draft.specification_sha256 or evidence.report_sha256 != record.decision.report_sha256:
            raise ValueError('training plan does not match the reviewed family specification and report')
        pins.append({'family': family.value, 'version': record.draft.version, 'draft_sha256': record.draft.sha256,
                     'family_suite_sha256': family_suite.sha256, 'report_sha256': evidence.report_sha256,
                     'reference_sha256': evidence.reference_sha256, 'verifier_sha256': evidence.verifier_sha256})
    suite = build_suite(requests)
    cases = [{'family': case.request.family.value, 'difficulty': case.request.difficulty.value, 'seed': case.request.seed}
             for case in suite.cases]
    return PublishedTrainingSuite(suite, _encoded({'schema_version': 1, 'suite_sha256': suite.sha256,
                                                    'families': pins, 'cases': cases}))


def load_approved_training_suite(factory: FactoryStore, path: Path, expected_sha256: str) -> PublishedTrainingSuite:
    """Rebuild pinned cases from an intact publication and the trusted factory journal."""
    if type(expected_sha256) is not str or SHA256.fullmatch(expected_sha256) is None or not path.is_file():
        raise ValueError('an existing training publication and retained digest are required')
    with path.open('rb') as source:
        contents = source.read(_MAX_BYTES + 1)
    if len(contents) > _MAX_BYTES or hashlib.sha256(contents).hexdigest() != expected_sha256:
        raise ValueError('training publication digest or size mismatch')
    try:
        document = json.loads(contents)
        cases = document['cases']
        if (type(cases) is not list or not 1 <= len(cases) <= MAX_CASES
                or any(type(case.get('difficulty')) is not int for case in cases)):
            raise ValueError('invalid published training cases')
        requests = tuple(CaseRequest(Family(case['family']), Difficulty(case['difficulty']), case['seed'], Split.TRAIN)
                         for case in cases)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise ValueError('invalid training publication') from None
    publication = build_approved_training_suite(factory, requests)
    if publication.contents != contents:
        raise ValueError('training publication does not match reviewed and regenerated cases')
    return publication
