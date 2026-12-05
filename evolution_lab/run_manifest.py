"""Immutable identities and admission budget for a trusted run definition.

Digests identify reviewed inputs supplied by the supervisor. The manifest does
not perform preflight, inspect a runtime or authorize a worker.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import json
import re


MAX_SAFE_INTEGER = 2**53 - 1
GIT_COMMIT = re.compile(r'[a-f0-9]{40}')
SHA256 = re.compile(r'[a-f0-9]{64}')


def encode_run_manifest(record: dict) -> str:
    """Use the stable serialization already stored by the control ledger."""
    return json.dumps(record, sort_keys=True, separators=(',', ':'), allow_nan=False)


@dataclass(frozen=True, slots=True)
class AdmissionBudget:
    token_limit: int
    step_limit: int
    max_jobs: int
    wall_seconds: int

    def __post_init__(self):
        for name in ('token_limit', 'step_limit', 'max_jobs', 'wall_seconds'):
            value = getattr(self, name)
            if type(value) is not int or not 1 <= value <= MAX_SAFE_INTEGER:
                raise ValueError(f'invalid admission budget {name}')


@dataclass(frozen=True, slots=True)
class RunManifest:
    upstream_commit: str
    candidate_sha256: str
    model_checkpoint_sha256: str
    inference_profile_sha256: str
    benchmark_suite_sha256: str
    environment_sha256: str
    policy_sha256: str
    seed: int
    budget: AdmissionBudget
    schema_version: int = field(default=1, init=False)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(encode_run_manifest(asdict(self)).encode()).hexdigest()

    def __post_init__(self):
        if type(self.upstream_commit) is not str or not GIT_COMMIT.fullmatch(self.upstream_commit):
            raise ValueError('invalid upstream commit')
        for name in ('candidate_sha256', 'model_checkpoint_sha256', 'inference_profile_sha256',
                     'benchmark_suite_sha256', 'environment_sha256', 'policy_sha256'):
            value = getattr(self, name)
            if type(value) is not str or not SHA256.fullmatch(value):
                raise ValueError(f'invalid run manifest {name}')
        if type(self.seed) is not int or not 0 <= self.seed <= MAX_SAFE_INTEGER:
            raise ValueError('invalid run seed')
        if type(self.budget) is not AdmissionBudget:
            raise ValueError('run manifest requires an immutable admission budget')
