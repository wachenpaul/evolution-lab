"""Versioned synthetic cases with local, in-memory fixture state.

Trusted code owns cases, seeds, initial state and the verifier. A candidate
broker may relay only the public task, observation and allowlisted actions.
Python objects here are not a process boundary. No code, browser or network
actions take place in the fixture library.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from enum import Enum

from .evaluation import Check, Evaluation, PublicTask, Scalar, Split, TrustedCase, Verdict, verify


SUITE_VERSION = "general-agent-v1"
FAMILY_VERSION = 1
MAX_CASES = 256


class BenchmarkError(ValueError):
    """Rejected fixture operation or incompatible suite definition."""


class Family(Enum):
    NORMALIZE_TAGS = "normalize-tags"
    INVOICE_CALCULATOR = "invoice-calculator"
    ISSUE_TRIAGE = "issue-triage"
    CALENDAR_BOOKING = "calendar-booking"
    RELEASE_HANDOFF = "release-handoff"


class Difficulty(Enum):
    L1 = 1
    L2 = 2
    L3 = 3
    L4 = 4
    L5 = 5
    L6 = 6


REFERENCE_DIFFICULTIES = (Difficulty.L1, Difficulty.L2, Difficulty.L3)


@dataclass(frozen=True, slots=True)
class CaseRequest:
    family: Family
    difficulty: Difficulty
    seed: int
    split: Split

    def __post_init__(self) -> None:
        if not isinstance(self.family, Family) or not isinstance(self.difficulty, Difficulty):
            raise BenchmarkError("unknown family or difficulty")
        if self.family is not Family.RELEASE_HANDOFF and self.difficulty not in REFERENCE_DIFFICULTIES:
            raise BenchmarkError("the requested family has no advanced-tier fixture")
        if type(self.seed) is not int or not 0 <= self.seed < (1 << 64):
            raise BenchmarkError("seed must be an unsigned 64-bit integer")
        if not isinstance(self.split, Split):
            raise BenchmarkError("a benchmark request requires a declared split")


@dataclass(frozen=True, slots=True)
class _Action:
    name: str
    target: str
    value_type: type
    choices: tuple[Scalar, ...] = ()
    requires: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class BenchmarkCase:
    request: CaseRequest
    trusted_case: TrustedCase
    _initial: tuple[tuple[str, Scalar], ...]
    _actions: tuple[_Action, ...]
    _reference: tuple[tuple[str, Scalar], ...] = field(repr=False)
    family_version: int = field(default=FAMILY_VERSION, init=False)

    @property
    def public_task(self) -> PublicTask:
        return self.trusted_case.public_task

    @property
    def sha256(self) -> str:
        return hashlib.sha256(_encoded(_definition(self))).hexdigest()

    def open_session(self) -> FixtureSession:
        return FixtureSession(self)

    def evaluate(self, session: FixtureSession) -> Evaluation:
        if not isinstance(session, FixtureSession) or session._case is not self:
            raise BenchmarkError("session is not bound to this case")
        return verify(self.trusted_case, observed_state=session._state)


class FixtureSession:
    """Candidate-facing operations act on one fresh copy of the fixture state."""

    def __init__(self, case: BenchmarkCase):
        self._case = case
        self._state = dict(case._initial)
        self._actions = {action.name: action for action in case._actions}

    def observe(self) -> dict[str, Scalar]:
        return {action.target: self._state[action.target] for action in self._actions.values()}

    def public_actions(self) -> tuple[tuple[str, type], ...]:
        """Publish tool names and input types without private rules or solutions."""
        return tuple((action.name, action.value_type) for action in self._actions.values())

    def apply(self, action: str, value: Scalar) -> None:
        rule = self._actions.get(action) if type(action) is str else None
        if rule is None:
            raise BenchmarkError("action is unavailable for this fixture")
        if (type(value) is not rule.value_type
            or (type(value) is str and (not 0 < len(value) <= 512 or not value.isprintable()))
            or (type(value) is int and not 0 <= value <= 1_000_000)
            or (rule.choices and value not in rule.choices)
        ):
            raise BenchmarkError("action value is invalid for this fixture")
        if any(self._state[dependency] is None for dependency in rule.requires):
            raise BenchmarkError("complete the required prior fixture actions first")
        if self._state[rule.target] == value:
            return
        self._state[rule.target] = value
        # Dependencies precede their consumers, so a change can invalidate the
        # entire downstream workflow in a single pass.
        invalidated = {rule.target}
        for dependent in self._actions.values():
            if invalidated.intersection(dependent.requires):
                self._state[dependent.target] = None
                invalidated.add(dependent.target)


@dataclass(frozen=True, slots=True)
class BenchmarkSuite:
    version: str
    cases: tuple[BenchmarkCase, ...]
    sha256: str

    @property
    def training_tasks(self) -> tuple[PublicTask, ...]:
        return tuple(case.public_task for case in self.cases if case.request.split is Split.TRAIN)


def _encoded(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _variation(request: CaseRequest, key: str, modulus: int) -> int:
    material = [SUITE_VERSION, FAMILY_VERSION, request.family.value,
                request.difficulty.value, request.seed, key]
    digest = hashlib.sha256(_encoded(material)).digest()
    return int.from_bytes(digest[:8], "big") % modulus


def _case(request: CaseRequest, task: PublicTask, *, expected: dict[str, Scalar],
          actions: tuple[_Action, ...], reference: tuple[tuple[str, Scalar], ...],
          initial: dict[str, Scalar] | None = None) -> BenchmarkCase:
    case_id = f"{request.family.value}-v{FAMILY_VERSION}-{request.difficulty.name}-{request.split.value}-{request.seed}"
    checks = tuple(Check(name.replace("_", "-"), name, value) for name, value in expected.items())
    state = dict.fromkeys(expected)
    state.update(initial or {})
    prior_targets = set()
    action_names = set()
    for action in actions:
        if (action.name in action_names or action.target in prior_targets
            or action.target not in state or not prior_targets.issuperset(action.requires)
        ):
            raise BenchmarkError("invalid or unordered fixture action")
        prior_targets.add(action.target)
        action_names.add(action.name)
    return BenchmarkCase(request, TrustedCase(case_id, request.split, task, checks),
                         tuple(state.items()), actions, reference)


def _normalize_tags(request: CaseRequest) -> BenchmarkCase:
    tier = request.difficulty.value
    suffix = _variation(request, "suffix", 1_000_000)
    blue, amber, coral = (f"{name}{suffix}" for name in ("blue", "amber", "coral"))
    labels = [blue.upper(), f" {amber.title()} "]
    instructions = "Trim spaces and lowercase each label."
    expected_order = [blue, amber]
    if tier >= 2:
        labels.append(f" {blue} ")
        instructions += " Remove duplicates and keep first-occurrence order."
    if tier == 3:
        labels.insert(0, coral.upper())
        instructions = "Trim spaces, lowercase, deduplicate and sort the labels alphabetically."
        expected_order = [amber, blue, coral]
    instructions += " Submit one comma-separated line without spaces with submit_labels."
    line = ",".join(expected_order)
    task = PublicTask(instructions, (("labels", ",".join(labels)),))
    return _case(request, task, expected={"normalized_labels": line},
                 actions=(_Action("submit_labels", "normalized_labels", str),),
                 reference=(("submit_labels", line),))


def _invoice_calculator(request: CaseRequest) -> BenchmarkCase:
    tier = request.difficulty.value
    line_items = [(1 + _variation(request, f"quantity-{index}", 8),
                   100 + _variation(request, f"price-{index}", 10_000)) for index in range(tier)]
    discount = 15 + _variation(request, "discount", 80) if tier >= 2 else 0
    tax = 5 + _variation(request, "tax", 11) if tier == 3 else 0
    subtotal = sum(quantity * price for quantity, price in line_items)
    discounted = subtotal - discount
    total = discounted + (discounted * tax + 50) // 100
    task = PublicTask(
        "Compute the subtotal from the quantity x unit-price rows. Submit integer cents with submit_subtotal. "
        "Apply the fixed discount, then tax the discounted amount and round half up to whole cents. "
        "Submit the final amount with submit_total.",
        (("line_items", ";".join(f"{quantity}x{price}" for quantity, price in line_items)),
         ("discount_cents", discount), ("tax_percent", tax)),
    )
    return _case(request, task, expected={"subtotal_cents": subtotal, "total_cents": total},
                 actions=(_Action("submit_subtotal", "subtotal_cents", int),
                          _Action("submit_total", "total_cents", int, requires=("subtotal_cents",))),
                 reference=(("submit_subtotal", subtotal), ("submit_total", total)))


def _issue_triage(request: CaseRequest) -> BenchmarkCase:
    tier = request.difficulty.value
    issue = f"ISS-{_variation(request, 'issue', 1_000_000):06d}"
    assignee = "queue-a" if _variation(request, "assignee", 2) else "queue-b"
    instructions = "Use claim to assign the selected issue to the requested assignee."
    inputs = [("issue", issue), ("assignee", assignee)]
    expected = {"owner": assignee, "other_issue_status": "open"}
    actions = [_Action("claim", "owner", str, ("queue-a", "queue-b"))]
    reference = [("claim", assignee)]
    if tier >= 2:
        priority = "high" if _variation(request, "priority", 2) else "urgent"
        instructions += " Then use prioritize to set the required priority."
        inputs.append(("required_priority", priority))
        expected["priority"] = priority
        actions.append(_Action("prioritize", "priority", str, ("normal", "high", "urgent"), ("owner",)))
        reference.append(("prioritize", priority))
    if tier == 3:
        token = f"review-{_variation(request, 'review', 1_000_000):06d}"
        instructions += " Attach the exact review token with attach_review, then use move_issue to mark it ready."
        inputs.append(("review_token", token))
        expected.update(review_note=token, status="ready")
        actions.extend((_Action("attach_review", "review_note", str, requires=("priority",)),
                        _Action("move_issue", "status", str, ("ready", "blocked"), ("review_note",))))
        reference.extend((("attach_review", token), ("move_issue", "ready")))
    task = PublicTask(instructions, tuple(inputs))
    return _case(request, task, expected=expected, actions=tuple(actions), reference=tuple(reference),
                 initial={"other_issue_status": "open"})


def _calendar_booking(request: CaseRequest) -> BenchmarkCase:
    tier = request.difficulty.value
    start = 7 + _variation(request, "start", 6)
    end = start + 8 + _variation(request, "window-width", 3)
    pivot = start + 1 + _variation(request, "pivot", 2)
    room, attendee, duration = (), (), 1
    if tier == 2:
        room = tuple(range(start, pivot))
    elif tier == 3:
        room, attendee, duration = (start + 1, end - 1), (*range(start, pivot), pivot + 1), 2
    busy = set(room + attendee)
    choices = tuple(hour for hour in range(start, end - duration + 1)
                    if all(slot not in busy for slot in range(hour, hour + duration)))
    inputs = [("window_start", start), ("window_end", end), ("duration_hours", duration),
              ("room_busy_hours", ",".join(str(hour) for hour in room)),
              ("attendee_busy_hours", ",".join(str(hour) for hour in attendee))]
    instructions = ("Use book_start to reserve the earliest permitted start within the window. "
                    "Include every hour of the duration and avoid both busy calendars. The window end is exclusive.")
    expected = choices[0]
    if tier == 1:
        expected = start + _variation(request, "requested-start", end - start)
        inputs.append(("requested_start", expected))
        instructions = "Use book_start to reserve the requested start. The window end is exclusive."
    task = PublicTask(instructions, tuple(inputs))
    return _case(request, task, expected={"reserved_start": expected},
                 actions=(_Action("book_start", "reserved_start", int, choices),),
                 reference=(("book_start", expected),))


def _release_handoff(request: CaseRequest) -> BenchmarkCase:
    if request.difficulty not in REFERENCE_DIFFICULTIES:
        return _advanced_handoff(request)
    tier = request.difficulty.value
    version = f"1.{_variation(request, 'minor', 100)}.{_variation(request, 'patch', 1_000)}"
    title = "Improve local search"
    component = "catalog" if _variation(request, "component", 2) else "navigation"
    checks = 2 + _variation(request, "checks", 20)
    inputs: list[tuple[str, Scalar]] = [("version", version), ("issue_title", title)]
    template = "version: issue_title"
    note = f"{version}: {title}"
    if tier >= 2:
        inputs.append(("component", component))
        template = "version: [component] issue_title"
        note = f"{version}: [{component}] {title}"
    expected: dict[str, Scalar] = {"ready": True, "source_issue_title": title}
    actions = [_Action("save_release_note", "release_note", str)]
    ready_requires = ("release_note",)
    review_instructions = ""
    if tier == 3:
        inputs.append(("passed_tests", checks))
        template += " (passed_tests tests)"
        note += f" ({checks} tests)"
        expected["review_requested"] = True
        actions.append(_Action("request_review", "review_requested", bool, (True,), ("release_note",)))
        ready_requires = ("review_requested",)
        review_instructions = " Use request_review with true after saving the note."
    expected["release_note"] = note
    actions.append(_Action("mark_ready", "ready", bool, (True,), ready_requires))
    reference: list[tuple[str, Scalar]] = [("save_release_note", note)]
    if tier == 3:
        reference.append(("request_review", True))
    reference.append(("mark_ready", True))
    task = PublicTask(f"Format the local issue details as '{template}' using the input values. "
                      f"Use save_release_note to save that line.{review_instructions} "
                      "Use mark_ready with true to complete the local handoff.", tuple(inputs))
    return _case(request, task, expected=expected, actions=tuple(actions), reference=tuple(reference),
                 initial={"source_issue_title": title})


def _advanced_handoff(request: CaseRequest) -> BenchmarkCase:
    issue = f"ISS-{_variation(request, 'issue', 1_000_000):06d}"
    version = f"2.{_variation(request, 'version', 100_000)}"
    component = "catalog" if _variation(request, "component", 2) else "navigation"
    checks = 3 + _variation(request, "checks", 30)
    note = f"{version} | {issue} | {component}"
    expected: dict[str, Scalar] = {"source_issue": issue, "linked_issue": issue, "check_total": checks,
                                   "release_note": note, "reviewed": True, "disposition": "ready"}
    inputs: list[tuple[str, Scalar]] = [("issue", issue), ("version", version), ("component", component),
                                       ("passed_checks", checks)]
    actions = [_Action("link_issue", "linked_issue", str),
               _Action("publish_summary", "release_note", str, requires=("linked_issue",)),
               _Action("record_checks", "check_total", int, requires=("linked_issue",)),
               _Action("request_review", "reviewed", bool, (True,), ("release_note", "check_total"))]
    reference: list[tuple[str, Scalar]] = [("link_issue", issue), ("publish_summary", note),
                                          ("record_checks", checks), ("request_review", True)]
    instructions = ("Link the specified issue, publish a summary in the form 'version | issue | component', "
                    "and record the passed check count. Then request a review with true. ")
    requires = ("reviewed",)
    if request.difficulty.value >= Difficulty.L5.value:
        start = 8 + _variation(request, "window", 5)
        choices = (start + 2, start + 4, start + 5)
        inputs.extend((("window_start", start), ("window_end", start + 6),
                       ("team_busy_hours", f"{start},{start + 3}"), ("room_busy_hours", str(start + 1))))
        expected["reserved_start"] = choices[0]
        actions.append(_Action("schedule_window", "reserved_start", int, choices, ("reviewed",)))
        requires = ("reserved_start",)
        instructions += ("For a ready handoff, schedule the earliest hour available to both calendars inside the "
                         "window. The end hour is exclusive. ")
    if request.difficulty is Difficulty.L6:
        failed = request.seed % 2
        incident = f"followup-{_variation(request, 'followup', 1_000_000):06d}"
        inputs.extend((("failed_checks", failed), ("followup_key", incident)))
        actions.append(_Action("record_incident", "incident", str, requires=("reviewed",)))
        expected["incident"] = None
        instructions += ("When checks fail, record the follow-up key, leave the schedule empty and close as deferred. "
                         "When all checks pass, leave the incident empty. ")
        if failed:
            expected.update(disposition="deferred", reserved_start=None, incident=incident)
            reference.append(("record_incident", incident))
            requires = ("incident",)
    if expected.get("reserved_start") is not None:
        reference.append(("schedule_window", expected["reserved_start"]))
    actions.append(_Action("close_handoff", "disposition", str, ("ready", "deferred"), requires))
    reference.append(("close_handoff", expected["disposition"]))
    task = PublicTask(instructions + "Close the remaining eligible handoff as ready.", tuple(inputs))
    return _case(request, task, expected=expected, actions=tuple(actions), reference=tuple(reference),
                 initial={"source_issue": issue})


_GENERATORS = {
    Family.NORMALIZE_TAGS: _normalize_tags,
    Family.INVOICE_CALCULATOR: _invoice_calculator,
    Family.ISSUE_TRIAGE: _issue_triage,
    Family.CALENDAR_BOOKING: _calendar_booking,
    Family.RELEASE_HANDOFF: _release_handoff,
}


def generate_case(request: CaseRequest) -> BenchmarkCase:
    if type(request) is not CaseRequest:
        raise BenchmarkError("expected a versioned case request")
    return _GENERATORS[request.family](request)


def run_reference(case: BenchmarkCase) -> Evaluation:
    """Exercise the fixture through the same bounded actions used by a candidate."""
    session = case.open_session()
    for action, value in case._reference:
        session.apply(action, value)
    return case.evaluate(session)


def _definition(case: BenchmarkCase) -> dict:
    return {
        "case": asdict(case.trusted_case) | {"split": case.request.split.value},
        "initial_state": case._initial,
        "actions": [(action.name, action.target, action.value_type.__name__, action.choices, action.requires)
                    for action in case._actions],
        "reference": case._reference,
    }


def build_suite(requests: Iterable[CaseRequest]) -> BenchmarkSuite:
    cases = {}
    seed_splits = {}
    public_items = set()
    for request in requests:
        if len(cases) == MAX_CASES:
            raise BenchmarkError("suite exceeds the case count limit")
        case = generate_case(request)
        key = (request.family, request.seed)
        if seed_splits.setdefault(key, request.split) is not request.split:
            raise BenchmarkError("a seed for the same family cannot appear in multiple splits")
        case_id = case.trusted_case.case_id
        public_spec = _encoded(asdict(case.public_task))
        if case_id in cases or public_spec in public_items:
            raise BenchmarkError("duplicate case or public specification")
        if (run_reference(case).verdict is not Verdict.PASS
            or case.evaluate(case.open_session()).verdict is not Verdict.FAIL
        ):
            raise BenchmarkError("reference or negative fixture failed validation")
        cases[case_id] = case
        public_items.add(public_spec)
    if not cases:
        raise BenchmarkError("a suite must contain at least one case")
    ordered_cases = tuple(cases[case_id] for case_id in sorted(cases))
    definition = [_definition(case) for case in ordered_cases]
    digest = hashlib.sha256(_encoded({"version": SUITE_VERSION, "cases": definition})).hexdigest()
    return BenchmarkSuite(SUITE_VERSION, ordered_cases, digest)
