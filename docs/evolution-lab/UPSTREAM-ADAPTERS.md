# SWE-bench and Polyglot report adapters

## Evidence boundary

Evolution Lab can read independently generated aggregate reports for SWE-bench and the DGM Polyglot evaluator. The current supported formats come from SWE-bench's schema-2 reporting at commit `02e7a74ffd0b707aab73d203fe87bdc7c76afc8e` and the DGM fork's `polyglot/run_evaluation.py` at commit `a565fd2d1dca504ef5104a7cc0f3bdc4ab9b4fd2`. These adapters consume report JSON. The existing upstream harnesses remain reference implementations. [SWE-bench reporting](https://github.com/SWE-bench/SWE-bench/blob/02e7a74ffd0b707aab73d203fe87bdc7c76afc8e/swebench/harness/reporting.py) · [DGM Polyglot evaluator](https://github.com/jennyzzt/dgm/blob/a565fd2d1dca504ef5104a7cc0f3bdc4ab9b4fd2/polyglot/run_evaluation.py)

A trusted operator exports a `ReportPlan` before evaluation. The plan pins the evaluation split, exact case IDs, reviewed dataset contents, verifier revision and digest, environment digest, and independent approval. The evaluator binds its exact output digest to that plan and to the ledger's run manifest digest in a `ReportReceipt`. Holdout evidence retains the holdout split through pairing and stays outside the learning projection.

```sh
python -m evolution_lab inspect-upstream-report \
  --plan results/upstream-plan.json --plan-sha256 PLAN_SHA256 \
  --report results/upstream-report.json --report-sha256 REPORT_SHA256
```

The operator command emits aggregate counts and digests. The adapter checks complete classification of the planned set, reported counters, cleanup state and exact content. In paired evaluation, a missing case stays missing. Empty patches count as failed submissions. Infrastructure, ambiguous and verifier errors are excluded from scored pairs and appear in the evidence. Raw report details stay in the trusted store.

## Controlled external pilot prerequisites

Review licenses for the selected dataset, source repositories, exercise tests and redistributable images. Pin all evaluated revisions and choose the exact safe subset before execution. Public benchmark exposure remains a possible source of contamination. Restrict execution to a supervised local fixture, preserve the independent evaluator and apply the same network, user, mount, process, time and cleanup requirements as the trusted runtime. Record the approved image and verifier receipts with the results.

The DGM Polyglot runner applies patches and starts test commands through its legacy Docker paths, with root used for patch application. The DGM SWE-bench report command delegates to a separately installed harness and accepts predictions from a filesystem directory. Importing the aggregate report leaves those execution paths outside Evolution Lab's trusted sandbox. The software tests use synthetic report documents for both formats. Licensed dataset ingestion and an actual isolated external pilot remain open.
