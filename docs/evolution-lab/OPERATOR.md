# Local operator workflow

Install the files in `requirements_evolution_lab_dev.txt` in an isolated Python environment for development. The optional management server uses `requirements_evolution_lab.txt`. From the repository root:

```sh
python -m pip install -r requirements_evolution_lab_dev.txt
python -m unittest discover -s tests_evolution_lab -v
python -m pytest -q tests
python -m evolution_lab check-fixtures
```

`check-fixtures` executes the pinned deterministic suite directly against independent trusted state. It produces a software check with a suite digest and pass count. GPU, Docker and real browser work are deferred to the [target acceptance checklist](TARGET-ACCEPTANCE.md).

Record a bounded synthetic reference run when you want to inspect the actual persisted jobs and events. Use a fresh run ID. The command creates one run, records its independent results and exits.

```sh
mkdir -p results/activity
python -m evolution_lab run-fixtures --db results/control.db --archive-dir results/activity reference-suite --confirm
```

## Management interface

Build the local web assets with `npm ci` and `npm run build` in `web/`. Use the same origin for API and UI in normal operation:

```sh
mkdir -p results
python -m evolution_lab serve --db results/control.db --web web/dist --archive-dir results/activity
```

The server binds to `127.0.0.1:8765`. Omit `--web` for an API-only deployment or `--archive-dir` to run without an activity archive. On Windows, `scripts/start-evolution-lab.ps1` starts the same loopback server and includes the frontend and activity archive when present. Optionally add `--metrics-db` with the local path of an authorized metrics store.

Provide `EVOLUTION_LAB_CONTROL_TOKEN` through the operator environment to authorize management writes and protect read access. Enter the token into the UI for the current page session. Without a token the service offers local read access. Preflight and Start require a supervisor prepared for the selected run. The server projects control state, budget, ordered job and event history, benchmark family metadata and optional metrics recorded by an authorized source. It keeps manifest details, private verifier outputs and operator reasons out of these projections.

With an operator token configured, `--review-db` and `--factory-db` connect the trusted mutation review and benchmark factory stores. Evolution shows review summaries for the selected run's candidate. Benchmarks shows proposed families. Open a row to inspect evidence and record an explicit decision against the current revision. Mutation decisions require a reason. Independent evidence gates approval and the recorded decision is separate from candidate activation. These views omit private reports and evaluator identities.

Use `--capability-graph PATH --capability-sha256 DIGEST` to display an exported capability graph pinned to its canonical SHA-256. Use `--profile-metadata PATH` to list versioned operator declarations for model and engine metadata. The registry marks each profile as declared. Runtime approval and measured performance have their own evidence.

Live Session shows an observer summary and cited tool-pattern findings when the archive contains explicitly approved training activity. The findings use bounded tool metadata and do not load raw transcripts.

## Activity events and telemetry

The trusted job paths publish their own lifecycle to the activity archive. Batches record `job_queued` for each predeclared job and `job_cancelled` for jobs that a stopped run never admits. Each admitted job records `job_started` after its ledger reservation, then one terminal event. Model-driven fixture jobs also record `turn_finished` and `tool_result` events. These hold status, token counts, durations and the declared tool name only. Model text, tool arguments and page content stay out of them. The `execute-*` commands add `run_started` and `run_stopped` around supervised execution. Archive failures in these events are logged and never change a ledger settlement.

Add `--metrics-db PATH` to `serve` (managed reference run) or to an `execute-*` command to publish run metrics. The supervisor records each model turn as a request, each released independent verdict and the run's GPU reservation. Locked holdout verdicts never enter the metrics store. A background thread polls `nvidia-smi` every 5 seconds for the GPU named by `--gpu-index` (default 0). Every 5 minutes, and once when the run ends, it stores the aggregated point samples and records the due `5m`, `15m`, `1h` and `run` windows. Use `--nvidia-smi PATH` to pin the executable. Without the tool or a GPU, hardware values appear as `unavailable`. GPU time is the run's reservation from the start of supervised execution to its end (see [DECISIONS.md](DECISIONS.md)). A failed metric write never stops a job. It withdraws the coverage claim, so later windows show the affected values as `unavailable`. The metrics store caps each run at 8,192 records, and every model turn takes one. Very long model runs therefore lose request coverage once the cap is reached.

The Artifacts view requires operator access. It previews UTF-8 logs, structured reports, diffs and bounded PNG screenshots. Downloads include the original bytes and SHA-256 metadata remains visible in the preview. Verified USTAR snapshots are available as downloads. The fixed synthetic reference run publishes its own `fixture-report.json`. Held-out material and raw, undeclared archive blobs stay outside this view.

To exercise Start, Pause, Drain, Resume and Stop against a managed synthetic reference run, supply an operator token and a fresh run ID. The service prepares the fixture queue in `READY`. Work begins only after an operator selects Start. Resume requires the supervisor to verify its checkpoint. The managed queue contains only the fixed training reference suite.

```sh
python -m evolution_lab serve --db results/control.db --web web/dist --archive-dir results/activity --reference-run managed-reference --confirm-fixtures
```

## CLI stop and recovery

```sh
python -m evolution_lab status --db results/control.db RUN_ID
python -m evolution_lab stop --db results/control.db RUN_ID --confirm
```

The CLI can record the stop without the web service. A committed stop closes admission. The trusted supervisor owns active cancellation and reports verified idle before the run becomes `STOPPED`.

Use the local backup commands with a fresh destination. Retain the SHA-256 printed by `backup` alongside the operator's recovery record.

```sh
python -m evolution_lab backup --db results/control.db --output results/control.backup.db
python -m evolution_lab verify-backup results/control.backup.db --sha256 EXPECTED_DIGEST
python -m evolution_lab restore results/control.backup.db --sha256 EXPECTED_DIGEST --output results/restored.db
```

Treat backups as private operational data. A restore preserves the ledger's recorded state, including in-flight reservations. Before new work after a crash, independently verify cleanup and reconcile any uncertain jobs through the trusted supervisor.

Use the corresponding commands for the private activity archive. Its backup includes protected blobs. Keep the backup under the same operator access controls as the source. When making a recovery pair, stop the supervisor and other writers before taking both snapshots so the ledger and activity data describe the same point in the run.

```sh
mkdir -p results/restored-activity
python -m evolution_lab backup --activity-dir results/activity --output results/activity.backup.db
python -m evolution_lab verify-backup results/activity.backup.db --activity --sha256 EXPECTED_DIGEST
python -m evolution_lab restore results/activity.backup.db --activity --sha256 EXPECTED_DIGEST --output results/restored-activity/activity.sqlite3
```

Verification checks the schema, foreign keys, content digests, storage counts and training publication provenance. Point the loopback server at a verified restored directory. The archive's ordinary projections still enforce split visibility.

## Browser checks

Run `npm test` from `web/` with the development Python environment active. The suite builds the frontend, starts the actual loopback API on a disposable ledger and runs Playwright. Install Playwright's Chromium or set `EVOLUTION_LAB_CHROMIUM` to an installed Chromium executable.

After changing an API response, use `npm run generate:api` from `web/` with the development Python environment active. `npm run check:api` verifies the checked-in TypeScript declarations against the backend schema without starting a server.
