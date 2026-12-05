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

Licensed external dataset pilots and difficulty calibration remain open.

## Native coding fixture

The tags and invoice references run as normal Python programs in a pinned scratch image. The supervisor sends the challenge input and verifies the returned JSON independently after confirming worker cleanup. Expected results remain outside the container. A locked evaluation uses the protected archive projection.

On Debian-compatible Linux/amd64 with CPython 3.13 installed under `/usr`, run `python -m evolution_lab prepare-coding-image --context results/coding-image`. This prepares a fixed offline build context and prints source, runtime and recipe digests. Build it with the existing [fixture image workflow](SANDBOX.md). Use `coding-fixture-spec --family normalize-tags --image-id IMAGE_ID` for the expected manifest pins, or select `invoice-calculator`. Once the matching trusted ledger run has independent preflight approval and an explicit Start, run `execute-coding-fixture` with the same family, image and operator options as the snapshot fixture.

For standalone source reviewed and authorized by the operator, add `--candidate-source PATH --candidate-sha256 DIGEST` to image preparation and pass that digest to the specification and execution commands. Preparation copies the pinned source as data using the fixed recipe. Review the final immutable image and its source label before approving the run. The build remains local. Distribution would require review of the bundled Python and Debian runtime terms.

## Local browser surface

`BrowserFixture` renders the synthetic issue-triage and calendar families as server-backed HTML forms. The browser receives the public task, allowed form controls and public state. Each fixture instance owns a fresh session. The trusted harness owns reset and independent verification. The local browser tests complete one case in each family, compare the authoritative state, and verify that another instance remains untouched and reset clears prior changes. The test server serves only disposable local fixtures.

## Model-driven browser sessions

`browser_broker.ChromiumLauncher` starts headless Chromium on the trusted host (owner decision in [DECISIONS.md](DECISIONS.md)). Each session gets a fresh profile and its own process group. The DevTools protocol runs over a private pipe, not a port. Chromium starts with a dead proxy and an unresolvable host map. The broker also intercepts every request: only the fixture origin is answered, from the in-process `BrowserFixture`, with a restrictive content security policy. Every other request fails and is counted in `blocked_requests`. As root, the supervisor starts Chromium as `nobody` through `setpriv`, so Chromium's own sandbox stays on. `--no-sandbox` is never used. Closing a session ends the process group and deletes the profile.

`browser_agent.evaluate_browser_fixture` gives the model four tools: `browser_observe`, `browser_fill`, `browser_select` and `browser_click`. The model sees the public task and an indexed list of interactive elements. Its tool calls carry only an element index and a text value. The broker passes them to fixed page scripts as JSON data, never as code. Arguments outside the declared schema end the session as a protocol error. The trusted fixture state is scored independently after the session; the model's final message counts for nothing. `AgentFixtureJob(..., surface='browser')` runs the same session as a ledger-bound job. The job requires the operator-approved launcher, and the surface is part of the job digest.

```bash
EVOLUTION_LAB_CHROMIUM=/path/to/chrome-headless-shell python -m unittest discover -s tests_evolution_lab -p test_browser_agent.py -v
```

Without `EVOLUTION_LAB_CHROMIUM` the tests look for Playwright's `chromium_headless_shell` and skip if it is missing. They cover a solved task, a claim without actions, out-of-contract arguments, blocked navigation to loopback, external and `file:` URLs, process and profile cleanup, cancellation, and a ledger job with observer events. Real-site tasks need a separate security review first.
