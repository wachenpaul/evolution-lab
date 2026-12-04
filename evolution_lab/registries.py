"""Read-only operator registries for declared serving profiles and reviewed capabilities."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

from .capabilities import CapabilityGraph, CapabilityKey, CapabilityKind, CapabilityManifest, TrainingReference
from .evaluation import Split
from .inference_probe import load_profile_metadata
from .run_manifest import SHA256


_MAX_GRAPH_BYTES = 512 * 1024
_MAX_PROFILES = 16


@dataclass(frozen=True, slots=True)
class ProfileDeclaration:
    sha256: str
    engine: str
    engine_build: str
    model_sha256: str
    template_sha256: str
    quantization: str
    kv_cache: str
    mtp_depth: int
    initial_cache_state: str | None = None


def load_profile_catalog(paths: Sequence[Path]) -> tuple[ProfileDeclaration, ...]:
    """Reuse the inference probe parser, with no attempt to contact an engine."""
    if len(paths) > _MAX_PROFILES:
        raise ValueError('too many local profile declarations')
    profiles = {}
    for path in paths:
        data = load_profile_metadata(path, mode='preflight')
        canonical = json.dumps(data, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')
        digest = hashlib.sha256(canonical).hexdigest()
        fields = {key: value for key, value in data.items() if key != 'schema_version'}
        profiles[digest] = ProfileDeclaration(digest, **fields)
    return tuple(profiles[key] for key in sorted(profiles))


def _unique_pairs(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('duplicate capability registry fields')
    return result


def _versioned(data: object) -> dict:
    if type(data) is not dict or type(data.get('schema_version')) is not int or data['schema_version'] != 1:
        raise ValueError('unsupported capability registry schema')
    return {key: value for key, value in data.items() if key != 'schema_version'}


def _reference(data: dict) -> TrainingReference:
    return TrainingReference(data['source_sha256'], data['event_sequence'], Split(data['split']))


def _manifest(record: object) -> CapabilityManifest:
    data = _versioned(record)
    data['key'] = CapabilityKey(**data['key'])
    data['kind'] = CapabilityKind(data['kind'])
    data['dependencies'] = tuple(CapabilityKey(**key) for key in data['dependencies'])
    data['sources'] = tuple(_reference(source) for source in data['sources'])
    data['inputs'] = tuple(data['inputs'])
    data['tags'] = tuple(data['tags'])
    return CapabilityManifest(**data)


def load_capability_graph(path: Path, expected_sha256: str) -> CapabilityGraph:
    """Load a pinned export, recomputing dependency order and canonical identity."""
    if type(expected_sha256) is not str or SHA256.fullmatch(expected_sha256) is None:
        raise ValueError('an independent capability registry digest is required')
    try:
        if not path.is_file():
            raise ValueError('capability registry requires a regular file')
        with path.open('rb') as source:
            raw = source.read(_MAX_GRAPH_BYTES + 1)
    except OSError:
        raise ValueError('could not read the local capability registry') from None
    if len(raw) > _MAX_GRAPH_BYTES:
        raise ValueError('capability registry exceeds its byte limit')
    try:
        decoded = json.loads(raw, object_pairs_hook=_unique_pairs)
        data = _versioned(decoded)
        graph = CapabilityGraph(data['policy_sha256'], tuple(_manifest(item) for item in data['manifests']))
    except (ValueError, KeyError, TypeError, RecursionError):
        raise ValueError('invalid capability registry') from None
    if graph.sha256 != expected_sha256 or json.loads(graph.export()) != decoded:
        raise ValueError('capability registry hash or dependency order mismatch')
    return graph
