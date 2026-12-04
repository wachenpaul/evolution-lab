# Mutation evidence and training experience

## Paired assessment

The trusted evaluator declares an `AssessmentPlan` before collecting observations. Its parent and child `RunManifest` differ only in candidate snapshot identity. The plan fixes the split, expected case and verifier IDs, seeds where supported, repetitions and comparison policy. Each `Trial` binds the actual run manifest and either an independent verifier result or a typed failure. `describe_changes()` compares verified snapshot identities and returns added, removed and modified file entries with their hashes and sizes.

`compare_assessment()` reports mutation state separately from effect. An identical snapshot is a no-op even when scores vary. Integrity and smoke checks are required for an observed gain. Duplicate or mismatched trial records are rejected. Infrastructure, verifier and cancellation failures exclude the affected pair and remain visible in the report. Agent timeouts and budget revocations count as task failures. Missing or excluded pairs leave a descriptive comparison.

The comparison averages repeated paired results within each task before estimating suite effects, giving each task equal weight. It reports per-task and per-domain deltas, pass rates and sample counts. The interval uses a seeded, task-level percentile bootstrap with a two-sided Bonferroni adjustment for the declared comparison count. An insufficient number of independent tasks or draws leaves the effect inconclusive. The configured minimum effect and the interval must support a gain or regression. This is a statistical screening estimate under the paired design. Record model behavior, task dependence and sampling assumptions with any interpretation.

Costs are reported from complete measured pairs. Wall time, prompt tokens, completion tokens and tool calls have separate totals. An optional measured mutation cost gives a projected break-even count per metric based on observed per-pair savings. Unavailable measurements stay unknown.

`review_mutation()` provides a human-facing result. A verified gain requires a compatible, disjoint locked-holdout result supporting a training-observed gain. The application must keep this review within the trusted evaluation store and has to authorize promotion separately. Learners consume `training_view()`, which returns the same train report regardless of holdout observations.

`MutationReviewStore` persists the exact training report and seals an independently produced holdout report after a screened training gain. An operator can then record an approval only after a verified gain, or retain a declined decision with a reason. Revision checks and report digests protect the recorded decision. A repeated training submission returns the same receipt before and after the closed review. Training export returns only the initial report. The store records a human decision without activating a candidate or updating the training archive.

`StagedProtocol` pins the same parent, child and policy across regression, fresh training, repetitions and locked holdout. The trusted `StagedAssessment` accepts digests for static and smoke checks, rejects failed screening or regressions, and requires complete paired trials and a repeated improvement before accepting a holdout report. The learner-facing training projection stays identical after holdout assessment. The completed review can be persisted or retried with the same evidence; a human approval remains a separate operation.

## Experience mining

`mine_experience()` reads immutable, approved training traces. The trusted recorder supplies a trace SHA-256, monotone event IDs, typed tool metadata and measured durations. It identifies consecutive reads of the same versioned subject, repeated error classes, recurring successful tool sequences and equivalent Python AST fingerprints. The recorder can hash the file identity and version as the subject ID. The AST helper parses bounded source from approved training traces without executing it.

Each opportunity includes source event references, observed occurrence count and duration, a proposed validation and a regression risk. Workflow and script findings require observations across distinct traces. Repeated windows of the same workflow exclude overlap when totaling duration. Tool-sequence similarity motivates a targeted test. It provides no evidence of interchangeable inputs or outcomes or of time savings. The output contains no event bodies or raw script text.

The local observer reads the archived projection of explicitly approved training activity. It reports bounded event counts and cites the archive publication cursor, job, turn and step for each source. A digest covers the exact source records and the response indicates when another page is available. The observer never loads blobs or runs inference. The Live Session view displays this projection when the configured archive contains approved training activity.

The trusted activity recorder can attach typed metadata to tool results. The archive builds complete bounded traces only from explicitly approved training jobs. The Live Session API returns the resulting findings and publication citations, with no raw transcript in the response. The staged protocol and operator review endpoints use independent synthetic evidence in software tests. Isolated evaluation of proposed capabilities and scheduling of the protected target pilot require the approved runtime.

## Cross-run comparisons

`ComparisonArchive` stores a predeclared `ComparisonStudy` with a review digest, matched run manifests and paired trial keys. The study compares the vanilla-compatible arm with each selected mode. A publication requires exactly one trusted training observation per arm and trial key. It keeps excluded pairs visible and reports GPU-normalized pass counts only for contrast arms with measured GPU time for all complete pairs. These reports support human research review and do not launch experiments or grant promotion.

`python -m evolution_lab export-comparison --db PATH STUDY_SHA256` verifies stored digests and exports the plan and its immutable report. The report binds the supplied observations by SHA-256. Retain the source observations in the trusted evaluation store for replay. Use synthetic data for software conformance checks.

```bash
python -m unittest discover -s tests_evolution_lab -p test_evidence.py -v
python -m unittest discover -s tests_evolution_lab -p test_experience.py -v
```
