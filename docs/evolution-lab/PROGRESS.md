# Evolution Lab implementation progress

## P0 foundation

- [x] Verified fork and upstream match at `a565fd2d1dca504ef5104a7cc0f3bdc4ab9b4fd2` through GitHub metadata/commit reads.
- [x] Inspected upstream README, DGM_outer.py, self_improve_step.py, llm.py, coding_agent.py and utils/docker_utils.py.
- [x] Reviewed existing local configuration and full private Masterplan v2.0.
- [x] Added standalone read-only preflight and bounded synthetic endpoint bake-off; no agent execution.
- [x] 20 tests passed on Python 3.13.5, including actual HTTP/SSE mock-server requests and four simultaneous client requests.
- [x] The development branch contains P0 commit `fd50244a704acc48ff406902351ed42ba02c25ec`. Its pinned upstream commit is an ancestor and matches `origin/main` at the time of this check.
- [x] The development checkout uses `origin` for `wachenpaul/evolution-lab` and `upstream` for `jennyzzt/dgm`. The upstream pin and Apache-2.0 license remain intact.
- [ ] Target verification is deferred until the software implementation is ready. Qwen, RTX 5090, Windows/WSL2 and real container isolation remain unverified. The historical preflight returned exit code 2 and produced no hardware throughput measurement.
- [ ] P0 remaining: exact model/engine revisions, real hardware matrix and profile selection; full-loop pilot depends on P1 and P2.

## P0 profile verification preparation

- [x] Added optional schema-versioned operator declarations for model and template digests, engine build, quantization, KV cache, MTP depth and the starting cache condition. Malformed declarations stop the probe before endpoint I/O. Report provenance is explicit.
- [x] `python -m unittest discover -s tests_evolution_lab -p test_inference_probe.py -v` passed all 26 tests against synthetic inputs and a local mock endpoint. No target profile was selected.

## Upstream review findings to address at P1

1. `DGM_outer.py` argparse choices concatenate `score_child_prop` and `best` (missing comma). The `best` selection branch sorts in ascending order and takes the first candidates. Add focused regression tests; preserve an explicitly documented upstream comparison mode.
2. `DGM_outer.py` compares `unresolved_ids == 0` although the variable is a list. A fully solved candidate can reach random choice of an empty list. Test empty population, fully solved candidates and valid parents; distinguish no candidate from infrastructure failure.
3. `llm.py` has no Qwen4 adapter; `self_improve_step.py` uses a fixed o1 diagnosis model and `coding_agent.py` uses Claude. A local provider needs separate integration and verified chat/tool contracts; do not silently fall back to paid cloud inference.
4. `utils/docker_utils.py` calls `client.containers.run(image=..., name=..., detach=True)` without explicit network isolation, read-only filesystem, unprivileged user or resource controls in that call. Docker's defaults alone do not satisfy the trusted-boundary acceptance criteria. Review all container build/run paths before enabling model-generated code; no use of upstream runner as a production sandbox by default.
5. Preserve old population separately and do not import historical CAD sessions. Original v3 demo includes historical data; retain it privately and rebuild production UI with synthetic placeholders and then actual authorized API data.

## P1 increment A

- [x] Verified P0 commit `fd50244a704acc48ff406902351ed42ba02c25ec` on the owner's development branch, with all seven expected files.
- [x] Implemented transactional control ledger: state transitions, revisioned/idempotent accepted commands, audit cursor, bounded parallel admissions, conservative accounting and explicit crash reconciliation. No worker execution or cancellation is implemented here.
- [x] Implemented canonical identity over bounded, already-exported agent file bytes; rejects nonportable paths and collisions, does not read or execute files.
- [x] 52 tests passed with Python 3.12.14 using `python -m unittest discover -s tests_evolution_lab -v` (20 P0, 25 control, 7 snapshot). Eight simultaneous admission attempts admitted three reservations with a budget of 100 and request cost 30. Other fixtures cover tighter host limits, expired jobs, crash reconciliation, pause/drain/stop and snapshot no-op checks.
- [x] `python -m pytest -q tests` passed all 22 upstream unit tests in an isolated environment with pytest 9.2.0. The legacy Bash test suite emits a subprocess teardown warning when the asyncio event loop closes. This suite does not validate isolation or process cleanup.
- [ ] P1 acceptance remains partial. See the current evidence and open target and candidate integration checks in the phase table.

## P1 control invariants

- [x] Added seven regressions covering wall-clock rollback and clock callback failure, schema-1 migration, read transactions alongside an active SQLite writer, verified stop during a clock fault, and an overrun reported during stop.
- [x] `python -m unittest discover -s tests_evolution_lab -p test_control.py -v` passed all 32 ledger tests. Target monotonic timers, supervisor cleanup and isolation remain open.

## P1 provider protocol

- [x] Added a bounded, typed SSE decoder for single-choice OpenAI-compatible responses. It checks response identity, terminal reason, usage and completion, and validates structured tool calls before releasing them as data. It does not authorize or execute tools.
- [x] `python -m unittest discover -s tests_evolution_lab -p test_provider_protocol.py -v` passed all 10 decoder tests. Target Qwen4 compatibility and hard transport cancellation remain open.
- [x] The existing bounded loopback probe uses the same decoder. Synthetic tool fixtures check the declared tool, exact arguments and absence of prose. All 31 probe tests passed with `python -m unittest discover -s tests_evolution_lab -p test_inference_probe.py -v`.

## P1 evaluation contract and P2 fixture preparation

- [x] Added an explicit public task projection and a trusted verifier over captured synthetic fixture state. Named critical checks determine success; missing, extra or malformed observations never receive a score.
- [x] The learning projection accepts only valid training results. It excludes validation and holdout records, IDs, scores and detailed check results. The verifier input has to come from a trusted state capture in the future isolated runtime.
- [x] `python -m unittest discover -s tests_evolution_lab -p test_evaluation.py -v` passed all 10 verifier contract tests. Real browser reset, protected verifier execution and benchmark pilots remain open.

## P1 artifact validation

- [x] Added an in-memory reader for bounded, uncompressed USTAR exports of regular `agent/` files. It rejects links, extension metadata, unsafe paths, malformed framing and excess data before returning immutable bytes and their identity.
- [x] `python -m unittest discover -s tests_evolution_lab -p 'test_snapshot*.py' -v` passed 17 tests. A GNU USTAR one-file round trip also passed. Trusted capture after verified worker exit remains open.

## P1 baseline parent selection

- [x] Added pure selection for DGM's `random`, `score_prop`, `score_child_prop`, `best` and latest (`no_darwin`) strategies. It handles an empty archive, ranks `best` by descending score and accepts only records identified as reviewed training candidates. It leaves the legacy reference entry point unchanged.
- [x] `python -m unittest discover -s tests_evolution_lab -p test_selection.py -v` passed all nine tests. Staged evaluation and upstream baseline orchestration remain open.

## P1 run manifests

- [x] Added immutable, schema-versioned run manifests tied to candidate, model, profile, suite, environment, policy, upstream commit, seed and admission budget. The control ledger rejects a manifest whose budget disagrees with its admission limits.
- [x] `python -m unittest discover -s tests_evolution_lab -p test_run_manifest.py -v` passed all six tests. A trusted preflight still has to verify the referenced content, runtime and hardware.

## Combined verification

- [x] The synthetic baseline contract test covers archive identity, a bound manifest, preflight-gated admission, parsed usage, independent verification, holdout filtering, reviewed parent selection and a verified ledger stop. It uses captured fixture data and no worker process.
- [x] `python -m unittest discover -s tests_evolution_lab -v` passed all 116 tests on Python 3.12.14. `python -m pytest -q tests` passed all 22 legacy unit tests with the existing asyncio subprocess teardown warning.
- [ ] Follow the [target acceptance checklist](TARGET-ACCEPTANCE.md) once authorized target access is available.

## Software integration

- The pinned synthetic reference suite covers five families, three difficulty levels and three seeds. The explicit local fixture run passed all 45 cases and recorded independently assessed outcomes, job admissions and settlements. The CLI starts only a fixed reference implementation in this mode.
- A bounded agent session uses the loopback transport against synthetic fixture actions. A mocked native tool call goes through the broker, and the independent verifier checks the resulting state. Tests cover false claims, missing usage, excessive reported cost, cancellation, undeclared tools and duplicate calls.
- The loopback API validates draft manifests, checks revisions and local credentials, restores command acknowledgements after a restart, and serves cursor replay, scheduler state and an optional activity archive. Store-backed metrics retain absence and source. Protected activity and raw blobs stay outside the default dashboard projection.
- Playwright exercised the built React app against the actual loopback API and disposable fixture data. It covered operator access, archive navigation and replay, source-linked summaries, the benchmark factory projection, scheduler adjustment, confirmed stop, keyboard focus, a narrow viewport and dark mode.
- A Chromium pilot submitted real local HTML forms in the synthetic issue-triage and calendar apps. The harness independently verified both outcomes, confirmed a fresh instance was unaffected, and reset all fixtures.
- The operator artifact index supports inert previews for declared reports, diffs and PNGs plus exact byte downloads and verified USTAR snapshots. Chromium verified preview and download of the generated synthetic fixture report. Archive tests cover schema migration, digest validation and exclusion of protected artifacts.
- All 349 Evolution Lab tests passed on Python 3.12.14 with the eight opt-in Docker release checks enabled. The upstream suite passed 22 tests with the existing asyncio subprocess cleanup warning. All five Chromium browser tests passed, including explicit benchmark approval. The generated API contracts matched the backend schema.
- The operator API can control an explicitly prepared managed reference run. Tests covered start, pause, verified resume, idempotent acknowledgement, rejection of unrelated runs and clean service shutdown. Snapshot jobs separately verify the pinned archive after cleanup and respect stop commands across processes.
- The operator UI and API expose revisioned human decisions for independently validated benchmark drafts and mutation evidence. The capability graph is loaded by a canonical digest and registered engine profiles carry a declared status. Checked-in TypeScript contracts are generated and checked against the offline API schema.
- The activity archive releases bounded tool metadata only for complete, explicitly approved training traces. The operator Live Session shows pattern findings with publication citations. The API tests cover incomplete traces, authorization and exclusion of raw and held-out content.
- The executable coding pilot runs two fixed reference families in fresh subprocesses and scores stdout using independent expected results. All 18 L1–L3 cases passed and 18 altered outputs were rejected. The reference CLI takes no candidate commands or source.
- The study archive persists matched cross-run plans and immutable paired reports. A four-mode synthetic test verified restart and reproducible export, GPU normalization only for measured arm pairs, rejection of mismatched evidence and exclusion of held-out observations.
- The reference supervisor archives curriculum frontier and anchor counts derived from independent training results. The authenticated API verifies the report and suite after restart. Chromium covered the Benchmarks view's fresh counts and its request for more evidence at a narrow viewport.
- The fixed snapshot reference has a reproducible Linux/amd64 build and scratch image recipe. The executable emits only the pinned USTAR fixture. The explicit operator command binds the existing run to its preflight and image, settles only after verified cleanup and writes the verified archive. Software tests used the compiled binary and synthetic Docker responses.
- The Linux workspace exporter captures a quiescent `agent/` tree over pinned descriptors with byte and entry limits. Software tests used real symlinks, hardlinks and a FIFO plus simulated mount and content changes. The independent USTAR reader checked exact bytes and digests, and a sibling file stayed outside the captured tree.
- The supervisor can run one allowlisted model-driven training fixture against a pinned run plan with ledger admission and independent scoring. An actual local HTTP/SSE mock completed the path. Separate tests verified stop, failed preflight binding and conservative reservations after an ambiguous transport failure. This path uses synthetic fixture actions.
- The offline training publisher builds exact family case sets from the trusted registry and requires the same versions and specification digests to have independent validation and manual approval. The managed reference runtime verifies the retained publication and prepares the matching queue in `READY`. Tests rejected quarantine, changed seeds, held-out cases and edited evidence.
- The mixed release handoff family includes three seeded L4–L6 pilot tiers with independent state checks for issue linkage, review, shared scheduling and deferral after a failed check. All nine cases passed positive and untouched-negative software checks, and the original 45-case reference pin stayed reproducible.
- Activity backup and restore checks inspect committed WAL state, schema, blob digests, counters and training provenance. Tests restored the training projection with protected activity still excluded and rejected corrupted blobs and injected protected publications. Control ledger backups use their original compatible format.
- Docker 29.9.2 on the Linux/amd64 development cloud ran the source-built snapshot fixture and isolated declarative tool and skill pilots. The snapshot matched its independently pinned identity. Each capability passed four cases after confirmed cleanup. Tests also rejected malformed output, unapproved operations, wrong program pins and unclear cleanup. The target PC and native candidate execution remain separate acceptance work.
- The SWE-bench and DGM Polyglot report adapters validate pinned plans, complete case classification, reported counters and cleanup status. Independent run receipts bind the source report and exact candidate manifest before paired evaluation. Synthetic tests cover missing cases, ambiguous failures, unrelated cases, altered evidence and protected splits.
- The opt-in Docker release checks exercised real scratch fixture builds, snapshot and capability verification, stop before launch and stop after the daemon confirmed a worker was running. A separate worker checked UID, no new privileges, seccomp, capabilities, mount flags and loopback-only networking from inside the container. Closed-run ledger and artifact evidence matched after separate backup and restore.
- The fixed snapshot smoke test now writes its artifact under `agent/` in container scratch space. After the writer child has exited, the trusted fixture captures it through a pinned directory reference and emits USTAR. The test verifies both the actual file bytes and the independent archive identity and rejects a pre-existing linked tree. General candidate workspace capture remains a separate integration gate.
- Two fixed declarative candidates ran under matching manifests and budgets in separate Docker containers. The verifier produced four paired training observations, and the review store rejected approval without sealed holdout evidence. The paired projection rejects a mismatched program, run manifest or test plan.
- The approved two-slot snapshot batch publishes verified results for both predeclared jobs. A separate real Docker test observed two running workers concurrently, committed Stop through the ledger and verified both exact container removals. A stopped queue refuses admission and contacts no workers.
- The native Python coding path verified tag normalization and invoice calculation in cloud Docker using a pinned scratch image. The supervisor matched the run, source label and image before execution and scored the result after cleanup. A separately built, deliberately faulty synthetic candidate failed a locked case. Its report remained confined to the trusted archive. This path handles standalone Python fixtures and supplies no automatic model-driven activation.
- The ledger admits one local coding proposal under a pinned plan. A mock HTTP/SSE response was parsed into a private draft without executing code on the supervisor. In the Docker end-to-end fixture, a mock proposal was exported, reviewed by exact source bytes, built into an explicitly admitted image and rejected by the independent locked verifier. The Qwen provider and a broader DGM candidate cycle remain target work.

## Phase acceptance

| Phase | Status | Open acceptance evidence |
|---|---|---|
| P0 | Software probe ready, target deferred | Reproducible target setup, pinned Qwen4 profile, parser and concurrency validation, independently evaluated baseline and measured hardware performance. |
| P1 | Ledger-bound fixtures, Linux workspace exporter and actual cloud Docker isolation and stop checks | Candidate scheduler integration with the quiescent exporter, target-host isolation, cleanup and recovery, and Qwen baseline. |
| P2 | Native standalone coding, synthetic browser fixtures and both upstream report adapters verified | General candidate workspace and browser execution and licensed isolated dataset pilots. |
| P3 | Local management and archive plus bounded real Docker parallel fixture scheduling and stop | General candidate worker integration, full event publishers, hardware telemetry and target cancellation/concurrency. |
| P4 | Staged evaluation in software and a paired declarative comparison with the review gate exercised in Docker | Broader native candidate trials and the independent locked suite on the target. |
| P5 | Train-only trace analysis and isolated declarative tool and skill pilots verified | Evidence from real trajectories and approved evaluation of capability proposals beyond the declarative pilot. |
| P6 | Versioned deterministic L1–L3 suites and mixed L4–L6 pilot cases verified in software | Broader advanced-tier families and measured calibration of difficulty and costs. |
| P7 | Curriculum allocation, frontier recommendations, quarantine decisions and approved suite publication verified in software | A controlled adaptive curriculum pilot and independently reviewed additional family generators. |
| P8 | Capability provenance and reproducible cross-run evidence verified in software | Measured observations from limited authorized comparative experiments. |
| P9 | Local browser checks, real cloud Docker stop and cleanup, and verified separate backups | End-to-end target soak, Windows launch verification and final release review. |
