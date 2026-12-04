"""Read-only, source-linked summaries of approved training activity."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
from enum import Enum
import hashlib
import json
from typing import Protocol

from .archive import ActivityPreview
from .evaluation import Split


class ApprovedActivityReader(Protocol):
    def replay_training(self, run_id: str, *, after: int, limit: int) -> tuple[ActivityPreview, ...]: ...


class SummaryStatus(str, Enum):
    UNAVAILABLE = 'unavailable'
    INCOMPLETE = 'incomplete'
    COMPLETE = 'complete'


@dataclass(frozen=True, slots=True)
class SourceEvent:
    cursor: int
    occurred_at: float
    kind: str
    job_id: str
    turn_id: str | None
    step: int | None


@dataclass(frozen=True, slots=True)
class TrainingActivitySummary:
    run_id: str
    status: SummaryStatus
    source_sha256: str | None = None
    sources: tuple[SourceEvent, ...] = ()
    event_counts: tuple[tuple[str, int], ...] = ()
    next_cursor: int | None = None
    schema_version: int = field(default=1, init=False)


def summarize_training_activity(reader: ApprovedActivityReader, run_id: str, *, after: int = 0,
                                limit: int = 50) -> TrainingActivitySummary:
    """Summarize one page from the approved train projection and cite every event."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('invalid observer page size')
    events = reader.replay_training(run_id, after=after, limit=limit + 1)
    if not events:
        return TrainingActivitySummary(run_id, SummaryStatus.UNAVAILABLE)
    cites = []
    previous = after
    for event in events[:limit]:
        if (type(event) is not ActivityPreview or event.split is not Split.TRAIN or event.run_id != run_id
                or event.job_id is None or type(event.cursor) is not int or event.cursor <= previous):
            raise ValueError('invalid approved training activity')
        cites.append(SourceEvent(event.cursor, event.occurred_at, event.kind.value, event.job_id,
                                 event.turn_id, event.step))
        previous = event.cursor
    source = {'schema_version': 1, 'run_id': run_id, 'events': [asdict(cite) for cite in cites]}
    payload = json.dumps(source, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False)
    digest = hashlib.sha256(payload.encode('ascii')).hexdigest()
    counts = tuple(sorted(Counter(source.kind for source in cites).items()))
    incomplete = len(events) > limit
    status = SummaryStatus.INCOMPLETE if incomplete else SummaryStatus.COMPLETE
    return TrainingActivitySummary(run_id, status, digest, tuple(cites), counts,
                                   cites[-1].cursor if incomplete else None)
