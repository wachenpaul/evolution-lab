# P1 increment A — trusted control ledger and snapshot identity

This increment is a **library and test harness**, not an executable evolution system. It cannot launch Qwen, Docker, browser or model-generated code. It does not change upstream DGM behavior or certify sandbox safety.

## Control ledger

`evolution_lab/control.py` uses Python's SQLite standard library. The database belongs exclusively to a trusted host supervisor. Never expose the methods directly to an untrusted worker or map browser-provided flags to `supervisor_verified`, `cleanup_verified`, `checkpoint_verified`, or preflight verdicts. The future API must authenticate operators, enforce permissions and redact sensitive metadata. Use one supervisor and one authoritative database per host. A SQLite transaction is not an OS process lock.

- Immutable run manifest and digest; hard host-configured admission ceilings. One active/paused/recovering campaign per database. Parallel jobs reserve token and step maxima transactionally before admission. An expired job, stricter host limits, exhausted budget or a closed run state blocks new admissions. Deadlines are wall-clock metadata only; the supervisor must enforce monotonic timers and terminate/reap workers independently. No claim of hard runtime cancellation yet.
- DRAFT / PREFLIGHT / READY, RUNNING, PAUSING, DRAINING, PAUSED, STOPPING, STOPPED, COMPLETED, RECOVERY_REQUIRED. The supervisor must provide a durable verified checkpoint before pause/drain ACK, and revalidate it before resume. Stop confirmation closes admission but STOPPED is recorded only after all jobs settle and the supervisor verifies idle. There is no automatic process restart or job ID reuse. A crash reconciliation preserves outstanding reservations and marks workers UNKNOWN. Unknown workers must be independently cleaned up and conservatively charged before stopping. Recovery in this increment is deliberately stop-and-review only, not automatic resume. FAILED transition and full retry/checkpoint orchestration are deferred.
- Successful control commands have immutable IDs and optimistic revisions; duplicate command with identical payload returns the original ACK. Conflicting IDs/stale revisions reject. Revisions also change on admission/settlement. Event cursor replay is ordered and atomic with state updates. Rejected command audit, authentication, durable external worker IDs/leases, WAL configuration, migration framework and web API are still future work.
- Unknown usage charges the full reservation. Measured overruns are recorded in full and force recovery unless stop is already underway. An in-progress stop retains its cleanup confirmation requirement. An external trusted gateway must enforce every request's remaining budget, including prompt/output tokens and tool steps. No automatic release on elapsed deadlines.
- Database schema 2 persists the latest valid wall-clock sample from write transactions, including rejected admissions. It migrates schema 1 using the newest audit timestamp. Invalid, unavailable or regressed clocks close admission while verified stop and cleanup remain available. Audit events use the last valid time during clock faults, and the run view reports `clock_reliable`. Read-only views retain observations in the supervisor's ledger instance; the next write makes them durable. The target supervisor still needs independent monotonic deadlines, cancellation and reaping.
- Manifest, checkpoint and report references are opaque trusted metadata, not content validation. Do not include secrets or private traces. The future trusted verifier must actually check their contents.

A typed `RunManifest` binds the upstream commit, candidate and model digests, inference profile, benchmark suite, environment, policy, seed and admission budget. The ledger records a canonical digest and requires every declared budget field to match its admission limits. Host limits still apply. The original plain-dictionary interface remains available for earlier fixtures. Runtime preflight must check the actual inputs behind the digests.

## Snapshot identity

`evolution_lab/snapshot.py` computes a schema-versioned SHA-256 identity from a bounded collection of explicit `agent/` paths and exact immutable byte strings. It never opens a path. Identity is stable under enumeration order, sensitive to byte changes, filenames and additions/deletions. Conservative v1 portable path grammar rejects traversal, Windows device names, alternate streams, case/file-directory collisions, hidden components and unsupported file types. By default there is no limit on file count, file size or total size; a caller can set each one. This is an identity of the supplied export, **not** a complete dependency attestation, a secret scanner or a safety approval. A trusted exporter must independently reject symlinks/hardlinks, special files, escapes and races; engine/model/runtime/environment identity stays separate. No import or execution takes place here. Identical digest means identical covered bytes and paths, not identical stochastic outcomes.

`read_snapshot_archive()` accepts an uncompressed POSIX USTAR file list captured by the trusted supervisor after verified worker exit. It validates regular `agent/` entries and returns immutable bytes with their snapshot identity. The format requires explicit file entries and standard zero padding. Archive parsing and validation run entirely in memory. The supervisor still has to verify source containment and avoid dereferencing links during capture.

## Run the tests

From the repository root, Python 3.10+:

```powershell
python -m unittest discover -s tests_evolution_lab -v
```

This increment adds 32 tests (25 ledger, 7 snapshot) to the previous 20 protocol tests. The tests use temporary databases, injected clocks, concurrent threads, synthetic exported bytes and the existing mock HTTP server. They do not execute candidates or access real websites. Real GPU, Docker/WSL2, broker and sandbox tests are not included.

## Remaining P1 gates

Independent worker isolation and external stop controls, trusted export and review, typed provider integration with upstream diagnosis and coding agent, fixed-selection tests, protected verifier boundary, real cancellation/reaping and checkpoint recovery, real local Qwen pilot. P0 hardware validation remains pending. Do not run the upstream self-modification loop yet.
