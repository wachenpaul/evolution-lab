# Evolution Lab — public implementation roadmap

This is the public project roadmap derived from the privately held Masterplan v2.0. It intentionally excludes private run logs, hardware-owner information and archived agent transcripts. The full private specification remains the authoritative source for detailed acceptance criteria.

| Phase | Deliverable | Gate |
|---|---|---|
| P0 | Real DGM fork, provider discovery, local Qwen4 inference screening | pinned revisions; repeatable actual host measurements and quality checks |
| P1 | Trusted research kernel and compatible baseline | tested isolation, limits, cancellation, immutable evaluation and candidate approval |
| P2 | General agent benchmark suite | independent verifiers, synthetic browser environments, reproducible coding/app fixtures |
| P3 | Parallel execution, event archive, web API/UI | worker isolation, true concurrency, replay, audited control and observed metrics |
| P4 | Mutation evidence | no-op detection, paired comparisons, uncertainty, efficiency and protected holdout |
| P5 | Experience analysis and skill infrastructure | train-only source-linked observations, isolated tested capability proposals |
| P6 | Procedural benchmark families | seeded versioned generators, private tests, reference solutions, negative cases |
| P7 | Adaptive curriculum | validated tasks, difficulty calibrated on training, no holdout feedback |
| P8 | Capability research | provenance, experiment memory, human-reviewed bounded comparisons and consolidation |
| P9 | Integration and release | target-host testing, security review, verified stop/recovery and documentation |

## Evaluation and UI

Anchor, adaptive train, regression, fresh validation and locked holdout pools have separate purposes. Train-only learning material; no holdout results or tests to the improver. Paired parent/child cases with identical budgets and pinned model/runtime. Human-controlled promotion, distinguish no-op, invalid, observed, verified, regression and inconclusive. Keep failed attempts and cost data. Track quality, generalization, reliability and efficiency. Start from coding and simulated browser environments, then combine tasks with dependencies and multiple tools. Do not interact with real accounts or websites. Stage evaluation from smoke to small paired cases, then extended fresh tests and independent holdout. Procedural generators and proposed task families require independent validation and approval. Treat difficulty and evaluation sizes as pilot settings rather than established facts.

The UI follows the Evolution Lab design: Overview, parallel Live Session and inspector, Evolution Lineage and Self-Modification views (source-linked summaries, raw trace and actual changes), Benchmarks, Capabilities, Artifacts, Runtime, Settings and Experiment Control. Additional learning, curriculum and mutation-evidence views follow the relevant phases. The control page provides start/pause/drain/resume/stop with server ACK, preflight, queue, model/profile, budget, health and metrics. No dummy data presented as live. Browser is not directly connected to inference. Raw archive separate from summaries, authorization enforced, no private traces committed.

See the original masterplan for full requirements, feature dependencies and phase gates. This document does not supersede it.
