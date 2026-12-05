"""Versioned subprocess coding cases scored outside the worker.

The operator can execute the repository-owned reference only. A trusted
isolated worker may receive the challenge bytes. Expected outputs, identifiers
and scores stay in the evaluator.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from .benchmarks import CaseRequest, Difficulty, Family, REFERENCE_DIFFICULTIES
from .evaluation import Check, Evaluation, PublicTask, Split, TrustedCase, Verdict, verify


VERSION = 'coding-fixtures-v1'
_LIMIT = None  # optional output cap; None means unlimited
_INSTRUCTIONS = {
    Family.NORMALIZE_TAGS: ('Read one JSON document containing an examples array of tag lists. For each list, '
                            'strip surrounding whitespace, case-fold and normalize to NFC. Remove blank values '
                            'and duplicates, keeping first occurrence order. Write one JSON array of tag lists.'),
    Family.INVOICE_CALCULATOR: ('Read one JSON document containing an examples array of invoices. Invoice line '
                                'arrays contain quantity, unit price in cents and discount basis points. Apply '
                                'discount to the extended price, round each line half up to whole cents, and '
                                'sum lines. Add shipping unless the subtotal reaches the free-shipping threshold. '
                                'A null threshold never waives shipping. Write one JSON array of totals in cents.'),
}


def _wire(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=True, separators=(',', ':'), sort_keys=True, allow_nan=False).encode('ascii')


@dataclass(frozen=True, slots=True)
class CodingCase:
    trusted_case: TrustedCase = field(repr=False)
    _challenge: bytes = field(repr=False)
    sha256: str

    @property
    def public_task(self) -> PublicTask:
        return self.trusted_case.public_task

    def shard(self) -> bytes:
        """Return only the inputs that the isolated implementation must process."""
        return self._challenge

    def evaluate(self, output: bytes | None) -> Evaluation:
        checks = self.trusted_case.checks
        if type(output) is not bytes or (_LIMIT is not None and len(output) > _LIMIT):
            return verify(self.trusted_case, observed_state=None)
        try:
            results = json.loads(output.decode('utf-8'))
        except (ValueError, RecursionError):
            return verify(self.trusted_case, observed_state=None)
        if (type(results) is not list or len(results) != len(checks)
                or any(not _valid_result(item) for item in results)):
            return verify(self.trusted_case, observed_state=None)
        observed = {check.field: _wire(value).decode('ascii') for check, value in zip(checks, results, strict=True)}
        return verify(self.trusted_case, observed_state=observed)


def _valid_result(item: object) -> bool:
    return (type(item) is int and 0 <= item <= 1_000_000_000
            or type(item) is list and len(item) <= 64
            and all(type(value) is str and len(value) <= 160 for value in item))


def _tag_cases(tier: Difficulty, suffix: str) -> tuple[list, list]:
    azure, amber = f'azure-{suffix}', f'amber-{suffix}'
    samples = [[azure.upper(), f' {azure} ', amber, ' ', ''], [amber, azure.upper(), amber]]
    expected = [[azure, amber], [amber, azure]]
    if tier.value >= Difficulty.L2.value:
        samples.append(['\t ', f'\t{azure.title()}\n', '   ', amber.upper()])
        expected.append([azure, amber])
    if tier is Difficulty.L3:
        samples.append([' Café ', 'cafe\u0301', 'Straße', 'STRASSE', amber])
        expected.append(['café', 'strasse', amber])
    return samples, expected


def _invoice(lines: list, shipping: int = 0, free_at: int | None = None) -> dict:
    return {'lines': lines, 'shipping': shipping, 'free_shipping_threshold': free_at}


def _invoice_cases(tier: Difficulty, base: int) -> tuple[list, list]:
    samples = [_invoice([[3, base, 0], [1, 21, 0]]), _invoice([[0, base + 1, 0], [2, base, 0]])]
    expected = [3 * base + 21, 2 * base]
    if tier.value >= Difficulty.L2.value:
        samples.append(_invoice([[3, 2 * base + 1, 5000], [1, 99, 5000], [2, 400, 10000]], 7))
        expected.append(3 * base + 59)
    if tier is Difficulty.L3:
        samples.extend((_invoice([[1, base, 0]], 17, base), _invoice([[1, base - 1, 0]], 17, base)))
        expected.extend((base, base + 16))
    return samples, expected


def generate_coding_case(family: Family, difficulty: Difficulty, seed: int, split: Split) -> CodingCase:
    request = CaseRequest(family, difficulty, seed, split)
    if request.family not in _INSTRUCTIONS:
        raise ValueError('family does not implement the subprocess coding contract')
    provenance = [VERSION, family.value, difficulty.name, seed, split.value]
    variant = hashlib.sha256(_wire(provenance)).hexdigest()[:10]
    if family is Family.NORMALIZE_TAGS:
        samples, expected = _tag_cases(difficulty, variant)
    else:
        samples, expected = _invoice_cases(difficulty, 101 + int(variant, 16) % 100_000)
    challenge = {'family': family.value, 'examples': samples}
    task = PublicTask(_INSTRUCTIONS[family])
    checks = tuple(Check(f'example-{index}', f'result-{index}', _wire(value).decode('ascii'))
                   for index, value in enumerate(expected, 1))
    identity = hashlib.sha256(_wire([provenance, task.instructions, challenge, expected])).hexdigest()
    case = TrustedCase(f'{family.value}-{identity[:24]}', split, task, checks)
    return CodingCase(case, _wire(challenge) + b'\n', identity)


def check_coding_references() -> dict:
    """Execute a fixed, finite synthetic pilot with the reviewed Python reference."""
    cases = tuple(generate_coding_case(family, level, seed, Split.TRAIN)
                  for family in _INSTRUCTIONS for level in REFERENCE_DIFFICULTIES for seed in (7, 42, 105))
    reference = Path(__file__).with_name('coding_reference.py').resolve()
    reference_sha256 = hashlib.sha256(reference.read_bytes()).hexdigest()
    verified = negative_rejected = unavailable = 0
    with TemporaryDirectory() as work:
        for case in cases:
            try:
                result = subprocess.run((sys.executable, '-I', '-S', str(reference)), cwd=work,
                                        input=case.shard(), capture_output=True, timeout=3, env={}, check=False)
            except (OSError, subprocess.TimeoutExpired):
                unavailable += 1
                continue
            if result.returncode != 0 or result.stderr:
                unavailable += 1
                continue
            if case.evaluate(result.stdout).verdict is Verdict.PASS:
                verified += 1
                negative = json.loads(result.stdout)
                negative[0] = negative[0] + 1 if type(negative[0]) is int else []
                negative_rejected += case.evaluate(_wire(negative)).verdict is Verdict.FAIL
    suite_sha256 = hashlib.sha256(_wire([VERSION, reference_sha256, [case.sha256 for case in cases]])).hexdigest()
    return {'mode': 'trusted-coding-reference', 'version': VERSION, 'suite_sha256': suite_sha256,
            'cases': len(cases), 'valid': verified, 'negative_rejected': negative_rejected, 'unavailable': unavailable}
