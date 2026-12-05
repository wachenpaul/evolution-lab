# Synthetic General Agent Suite

See the [upstream report adapters](UPSTREAM-ADAPTERS.md) for controlled SWE-bench and Polyglot evidence import.

## Executable coding references

`python -m evolution_lab check-coding-fixtures` launches the repository-owned Python reference in a fresh temporary working directory and independently assesses its output. The pinned pilot covers tag normalization and invoice calculation, three seeds per family and tiers L1–L3. It tests Unicode equivalence, order preservation, line rounding, discount and shipping boundaries, and rejects one faulty response per case. The command emits only counts and a digest covering cases and reference source.

The public task describes the stdin/stdout contract. The benchmark worker receives example inputs, while expected results, case provenance and verdicts stay with the trusted evaluator. The reference command accepts no arbitrary executable or source. Candidate execution requires the approved isolation path.

## In-memory general agent fixtures

`general-agent-v1` provides five deterministic families with three difficulty
levels. The coding and application cases evaluate submitted data. The browser
cases simulate local application state transitions in memory. All case actions
are bounded data operations.

| Family | L1 | L2 | L3 |
|---|---|---|---|
| Normalize tags | Trim and lowercase | Deduplicate in first-occurrence order | Deduplicate and sort |
| Invoice calculator | Calculate one line | Calculate multiple lines and a discount | Apply and round tax after discount |
| Issue triage | Assign a local issue | Assign and prioritize | Record review evidence before marking ready |
| Calendar booking | Reserve a requested hour | Find the earliest free hour | Find a contiguous interval across two calendars |
| Release handoff | Format a note and mark a local handoff ready | Add the issue component | Include the test count and request review before marking ready |

Release handoff also has opt-in L4–L6 pilot cases. L4 joins issue, release and independent check metadata before review. L5 requires a common calendar window. L6 adds a deferred path for failed checks with a follow-up record and an empty schedule. Prerequisite edits invalidate dependent state. The nine tested cases span three seeds per tier and include both L6 outcomes. Difficulty and cost calibration require later pilot observations. The pinned 45-case reference suite retains its original contents and digest.

Trusted callers assemble `CaseRequest` values with a family, difficulty, seed
and split, then call `build_suite`. The suite fingerprint covers the public and
trusted definitions, initial state, action rules and reference plans. The suite
rejects duplicated public specifications and reuse of a seed in multiple splits
of the same family. It requires a passing reference replay and a failing
untouched fixture for each case. Changes to a published fixture contract require
a new version and a new fingerprint.

Open a new `BenchmarkCase.open_session()` for every attempt. A candidate broker
can relay `public_task`, `observe()` and `apply(action, value)`. Actions cannot
change unrelated fixture state. Changing a prerequisite invalidates dependent
actions. The trusted caller passes the bound session to `BenchmarkCase.evaluate`
and stores the resulting verdict, score and independent checks.

Keep the suite object, seeds, expected values, reference plans and verification
results in the trusted boundary. `BenchmarkSuite.training_tasks` releases only
public training tasks. `release_training_evidence` handles the separate training
result projection. The synthetic held-out examples in the repository exercise
those boundaries in tests. Real holdout seeds and outcomes require separately
protected storage and an independent review protocol.

The software tests cover 45 reference and untouched fixtures with three seeds per
family and difficulty. Additional negative cases cover wrong output, out-of-order
or invalid actions, unavailable calendar slots and edits after local review.

```bash
python -m unittest discover -s tests_evolution_lab -p test_benchmarks.py -v
```

Sandboxed candidate browser execution, executable coding artifacts, external suite adapters,
worker isolation and calibrated difficulty remain separate acceptance work.

## Local browser surface

`BrowserFixture` renders the synthetic issue-triage and calendar families as server-backed HTML forms. The browser receives the public task, allowed form controls and public state. Each fixture instance owns a fresh session. The trusted harness owns reset and independent verification. The local browser tests complete one case in each family, compare the authoritative state, and verify that another instance remains untouched and reset clears prior changes. The test server serves only disposable local fixtures. Candidate browser isolation and target browser adapters remain open.
