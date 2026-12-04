"""Pure parent selection over the trusted, human-reviewed training archive.

The caller supplies snapshots already approved for eligibility, scores from
comparable independent training evaluations, and the admitted attempt budget.
Candidate records validate the stated split and identity format. The caller
must establish actual provenance and approval before constructing the records.
"""

from __future__ import annotations

import math
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from random import Random
from typing import Literal, get_args

from .evaluation import Split


SelectionMethod = Literal['random', 'score_prop', 'score_child_prop', 'best', 'latest', 'no_darwin']
_METHODS = get_args(SelectionMethod)
_SHA256 = re.compile(r'[a-f0-9]{64}')


@dataclass(frozen=True, slots=True)
class ReviewedCandidate:
    snapshot_sha256: str
    training_score: float
    child_count: int
    split: Split

    def __post_init__(self) -> None:
        if self.split is not Split.TRAIN:
            raise ValueError('parent selection requires training provenance')
        if type(self.snapshot_sha256) is not str or not _SHA256.fullmatch(self.snapshot_sha256):
            raise ValueError('parent candidate requires a canonical snapshot SHA-256')
        if type(self.training_score) not in (int, float) or not 0 <= self.training_score <= 1:
            raise ValueError('parent candidate requires a training score between zero and one')
        if type(self.child_count) is not int or not 0 <= self.child_count <= sys.maxsize:
            raise ValueError('invalid parent candidate child count')


def select_parents(candidates: Sequence[ReviewedCandidate], attempts: int, *,
                   rng: Random, method: SelectionMethod = 'random') -> tuple[ReviewedCandidate, ...]:
    """Use a caller-seeded RNG and archive order from oldest to newest.

    ``best`` keeps archive order on ties and samples any excess attempts with
    replacement. ``latest`` and its upstream baseline alias ``no_darwin``
    return one parent for any positive attempt count.
    """
    if method not in _METHODS:
        raise ValueError('unknown parent selection method')
    if type(attempts) is not int or attempts < 0:
        raise ValueError('attempts must be a nonnegative integer')
    if type(rng) is not Random:
        raise ValueError('parent selection requires a caller-seeded random.Random instance')
    if not isinstance(candidates, Sequence):
        raise ValueError('parent selection requires candidates in archive order')
    archive = tuple(candidates)
    if any(type(candidate) is not ReviewedCandidate for candidate in archive):
        raise ValueError('parent selection requires reviewed candidates')
    if len({candidate.snapshot_sha256 for candidate in archive}) != len(archive):
        raise ValueError('duplicate parent snapshot')
    if not archive or not attempts:
        return ()
    if method in ('latest', 'no_darwin'):
        return archive[-1:]
    if method == 'best':
        ranked = tuple(sorted(archive, key=lambda candidate: candidate.training_score, reverse=True))
        if attempts > len(ranked):
            return ranked + tuple(rng.choices(ranked, k=attempts - len(ranked)))
        return ranked[:attempts]
    if method == 'random':
        return tuple(rng.choices(archive, k=attempts))

    weights = [1 / (1 + math.exp(-10 * (candidate.training_score - 0.5))) for candidate in archive]
    if method == 'score_child_prop':
        weights = [weight / (1 + candidate.child_count) for weight, candidate in zip(weights, archive)]
    return tuple(rng.choices(archive, weights=weights, k=attempts))
