# Curriculum, benchmark review and capability provenance

## Curriculum and anchor

`CurriculumSuite` binds each eligible case to a suite digest, a case digest, a capability and a difficulty. Validation cases require an explicit release digest from the trusted benchmark service. The learning input accepts training and released validation while the holdout store stays behind the verifier boundary. The caller supplies authoritative `Evaluation` objects from that service. `CurriculumEvidence` checks that the scores and verdicts agree with the recorded checks.

Anchor results report separately from fresh-case advancement. The anchor digest remains comparable across suite versions when the pinned anchor contents and metadata agree. Duplicate cases and results fail closed. Invalid observations stay out of promotion denominators. Each frontier assessment covers one capability and level. The initial software policy requests eight distinct valid fresh cases, advances difficulty at an 85% pass rate and recommends subskill practice at 50% or less. These defaults await calibration with independent pilot data. A frontier recommendation can change curriculum difficulty within its policy ceiling.

The operator Benchmarks view shows frontier recommendations from the selected synthetic reference run when its archived report is available. The trusted supervisor derives the report from independent training evaluations and pins the anchor and suite. The fixed reference run includes one anchor and two fresh cases per family and tier, so its successful cases yield a request for more evidence. Recommendations in this view do not change the run queue.

`allocate_budget()` apportions a trusted integer resource budget across pools and across primary domains. Initial pool weights are 20% regression, 50% frontier, 20% exploration and 10% stretch. Domain weights are 30% software engineering, 25% long horizon, 20% browser, 15% visual and 10% cross-environment. Until the visual mode passes its own gate, its share is redistributed proportionally. `remaining_budget()` charges each unit once to the total and checks both margins. Production admission and atomic reservation remain with the control ledger.

## Benchmark factory

`BenchmarkFactory` keeps drafts in a single trusted operator's in-memory review queue. Independent validation binds the draft specification to reference, verifier and report digests. It requires a passing reference, rejection of every included negative case and a recorded verifier review. Draft records retain failed validation attempts. A separate manual decision pins the exact validated report. An approved record becomes eligible for subsequent suite construction. Rejected drafts and duplicate family versions cannot be resubmitted as the same version.

`FactoryStore` persists the queue, independent validation and operator decisions. The trusted evaluation service verifies referenced report contents. The management API authenticates operator requests and checks the current revision and report digest when saving a decision.

`publish-training-suite` accepts explicit `--case FAMILY LEVEL SEED` entries. The publisher builds each family's selected cases with the installed trusted generator and uses that family suite digest as the draft specification digest. Each family version and complete case set must match the independent validation and approval in the factory journal. Use `--factory-db PATH --output PATH` and retain the separate `publication_sha256` receipt. The file pins train-only cases, suite identity and approved evidence digests.

Supply `--training-suite PATH --training-suite-sha256 DIGEST --factory-db PATH` with the managed reference-run options to prepare the published suite. The runtime rebuilds and checks the reviewed contents before preparing the queue. Start remains explicit. A newly proposed family needs a trusted, installed generator and version before it can enter this workflow.

## Capability catalog and comparison design

`CapabilityGraph` indexes reviewed immutable skill, tool, knowledge and library manifests by name and version. Entries pin their bodies, tests, reviews, introduction snapshots and policy. The graph validates dependencies, rejects policy drift and cycles, and produces a reproducible fingerprint and JSON export. Discovery exposes metadata. Code activation and artifact access stay with the trusted runtime and human approval path.

Usage accepts released training results linked to run, case and graph. The report counts observed invocations and case outcomes. It carries no claim about the capability's causal effect. `ExperimentMemory` preserves cited training findings, inherited capability references, and reviewed hypothesis decisions with their own provenance. `comparable_arms()` checks equal pinned run conditions across Vanilla-compatible, Experience-only, Curriculum-only and Full research designs while allowing the candidate under comparison to differ. `ComparisonArchive` persists matched studies and paired training reports with optional measured GPU normalization. Persistence for experiment memory and causal evaluation require further integration and validation.

## Isolated capability pilot

The pilot accepts a versioned declarative program. It can apply only the built-in ASCII text operations to bounded case inputs. The fixture worker receives the operation sequence and inputs. It has no test expectations, interpreter, shell, file tools or network access. The supervisor independently checks every output after confirmed container cleanup. The report records versioned program, test, fixture and image digests plus aggregate verdicts. Promotion still requires human review.

`python -m evolution_lab prepare-capability-image --context PATH` builds a static scratch context. Build and approve its image using the [fixture sandbox workflow](SANDBOX.md). `python -m evolution_lab capability-fixture-spec --pilot trim-tool --image-id IMAGE_ID` prints the expected manifest pins and step reservation. `normalize-skill` is the second built-in pilot. Once the trusted ledger has the matching manifest and an independent preflight and the operator has started the run, use `execute-capability-fixture` with the same `--pilot` and the snapshot fixture's Docker, run and confirmation options.

On Linux/amd64 in the development cloud, Docker 29.9.2 with cgroup v2 ran the fixed snapshot smoke test and both capability pilots. The tool and skill passed four independent cases each. The supervisor verified removal and released each reservation. This is reference-fixture evidence for the cloud environment. Native generated capabilities and target-host acceptance have separate gates.

A same-suite comparison can pair individual checks from two isolated runs. The projection binds the result to the exact ledger manifest and private test digest. The opt-in release test compares two fixed normalization programs with the same budget. The training improvement stays in `TRAIN_RECORDED`. The human approval path requires an independent sealed holdout result.

## Local checks

```bash
python -m unittest discover -s tests_evolution_lab -p test_curriculum.py -v
python -m unittest discover -s tests_evolution_lab -p test_capabilities.py -v
```

These deterministic checks cover simulated learning progression, budget accounting, quarantine and review, graph integrity and exports, and matched comparison manifests. P7 and P8 acceptance remain open for controlled runs and application integration.
