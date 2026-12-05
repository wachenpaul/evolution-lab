"""Prepare a static image context for the single reviewed snapshot fixture."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from tarfile import BLOCKSIZE

from .evaluation import Split
from .fixture_image import FIXTURE_SOURCES, build_static_fixture_context
from .sandbox import FixtureRequest, PinnedSandboxImage
from .snapshot import identify
from .snapshot_archive import write_snapshot_archive
from .snapshot_job import SnapshotBatch, SnapshotJob


_FILE = ('agent/fixture.txt', b'Fixed Evolution Lab fixture.\n')
CANDIDATE_SHA256 = identify((_FILE,)).sha256


def reference_job() -> SnapshotJob:
    return SnapshotJob('snapshot-fixture-v1', FixtureRequest('snapshot-fixture-v1'), Split.TRAIN, 10)


def reference_batch() -> SnapshotBatch:
    job = reference_job()
    return SnapshotBatch(tuple(replace(job, job_id=f'snapshot-fixture-{index}') for index in (1, 2)), slots=2)


def fixture_spec(image: PinnedSandboxImage) -> dict:
    job = reference_job()
    return {'schema_version': 1, 'job_id': job.job_id, 'image_id': image.image_id,
            'candidate_sha256': CANDIDATE_SHA256, 'benchmark_suite_sha256': job.fingerprint(image),
            'job_wall_seconds': job.wall_seconds}


def batch_spec(image: PinnedSandboxImage) -> dict:
    batch = reference_batch()
    return {'schema_version': 1, 'jobs': [job.job_id for job in batch.jobs], 'image_id': image.image_id,
            'candidate_sha256': CANDIDATE_SHA256, 'benchmark_suite_sha256': batch.fingerprint(image),
            'steps': len(batch.jobs), 'slots': batch.slots, 'job_wall_seconds': batch.jobs[0].wall_seconds}


def _array(name: str, data: bytes) -> str:
    rows = (','.join(str(value) for value in data[index:index + 24]) for index in range(0, len(data), 24))
    return f'static const unsigned char {name}[] = {{\n' + ',\n'.join(rows) + '\n};\n'


def prepare_image_context(context: Path) -> dict:
    request = reference_job().request.stdin
    archive = write_snapshot_archive((_FILE,))
    body = _FILE[1]
    header = (_array('fixture_request', request) + _array('fixture_body', body)
              + _array('fixture_tar_header', archive[:BLOCKSIZE]) + _array('fixture_tar_tail', archive[BLOCKSIZE + len(body):]))
    build = build_static_fixture_context(context, FIXTURE_SOURCES / 'snapshot-fixture' / 'worker.c', header=header)
    return dict(build, candidate_sha256=CANDIDATE_SHA256)
