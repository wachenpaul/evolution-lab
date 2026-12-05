"""Repository-owned reference candidate for host workspace capture checks."""

from __future__ import annotations

from pathlib import Path

from .candidate_job import CandidateBatch, CandidateJob
from .fixture_image import FIXTURE_SOURCES, build_static_fixture_context
from .sandbox import FixtureRequest, PinnedSandboxImage
from .snapshot import identify
from .snapshot_archive import SnapshotArchive, read_snapshot_archive, write_snapshot_archive


_SEED = b'Parent agent fixture.\n'
_EDITED = b'Parent agent fixture.\nEdited by the workspace fixture.\n'
_CHILD = b'Child note written in the candidate workspace.\n'
PARENT_FILES = (('agent/fixture.txt', _SEED), ('agent/tools/README.md', b'Reference parent tool notes.\n'))
CHILD_FILES = (('agent/fixture.txt', _EDITED), ('agent/notes/child.txt', _CHILD),
               ('agent/tools/README.md', b'Reference parent tool notes.\n'))
PARENT_SHA256 = identify(PARENT_FILES).sha256
CHILD_SHA256 = identify(CHILD_FILES).sha256
MODES = ('edit', 'unchanged', 'symlink', 'fail')
_FRAME = 'workspace-fixture-v1'


def parent_snapshot() -> SnapshotArchive:
    return read_snapshot_archive(write_snapshot_archive(PARENT_FILES))


def request(mode: str) -> FixtureRequest:
    if mode not in MODES:
        raise ValueError('unknown workspace fixture mode')
    return FixtureRequest(_FRAME, (('mode', mode),))


def reference_job(mode: str = 'edit', *, job_id: str | None = None) -> CandidateJob:
    return CandidateJob(job_id or f'workspace-{mode}', parent_snapshot(), request(mode), 10)


def reference_batch() -> CandidateBatch:
    """Two editing workers and one that leaves the parent unchanged."""
    return CandidateBatch((reference_job(job_id='workspace-edit-1'), reference_job(job_id='workspace-edit-2'),
                           reference_job('unchanged')), slots=2)


def batch_spec(image: PinnedSandboxImage) -> dict:
    batch = reference_batch()
    return {'schema_version': 1, 'jobs': [job.job_id for job in batch.jobs], 'image_id': image.image_id,
            'candidate_sha256': PARENT_SHA256, 'expected_child_sha256': CHILD_SHA256,
            'benchmark_suite_sha256': batch.fingerprint(image), 'steps': len(batch.jobs), 'slots': batch.slots,
            'job_wall_seconds': batch.jobs[0].wall_seconds}


def _array(name: str, data: bytes) -> str:
    rows = (','.join(str(value) for value in data[index:index + 24]) for index in range(0, len(data), 24))
    return f'static const unsigned char {name}[] = {{\n' + ',\n'.join(rows) + '\n};\n'


def prepare_image_context(context: Path) -> dict:
    header = ''.join(_array(f'request_{mode}', request(mode).stdin) for mode in MODES)
    header += _array('workspace_seed', _SEED) + _array('workspace_edited', _EDITED) + _array('workspace_child', _CHILD)
    build = build_static_fixture_context(context, FIXTURE_SOURCES / 'workspace-fixture' / 'worker.c', header=header)
    return dict(build, candidate_sha256=PARENT_SHA256, expected_child_sha256=CHILD_SHA256)
