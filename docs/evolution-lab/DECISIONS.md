# Decisions

- Upstream DGM remains the Git ancestor; new files are namespaced. Do not modify the upstream baseline without explicit review. Fix small defects directly in the fork after that review instead of building parallel replacements. Develop on a separate branch, PR to main after tests.
- Local Qwen4 is mandatory; engine and quantization remain measurement-dependent. No external API fallback.
- Initial domains: coding, browser use, application development, long-horizon tasks. Visual mode requires confirmed model and runtime support. CAD/PCB are deferred transfer tasks.
- No imported evolution population. Existing logs and prototype stay private; do not commit them to the public fork without review.
- P0 uses Python standard library only, a local model endpoint, deterministic fixtures and a JSON report. Engine-native telemetry, real coding/browser evaluation and sandbox execution are out of scope for this increment.
- Future architecture: separate immutable trusted kernel and mutable candidate workspace; no access to protected evaluation, host secrets, real websites, arbitrary external services or management controls. Human-approved candidates and task families, strict resource caps, audited stop.

- P1 increment A uses a trusted transactional SQLite ledger and a pure exported-byte identity library before connecting worker processes. One campaign per ledger/host; recovery conservatively blocks new admission until the supervisor verifies worker cleanup. No automatic restarts. A ledger ACK never substitutes for OS-level cancellation or checkpoint validation. Snapshot v1 restricts portable paths and size; trusted export and human-reviewed promotion remain separate gates.
- Parent selection uses upstream `choose_selfimproves` with the reviewed fixes (CLI `best` choice, descending `best` ranking, fully solved and empty archives). No separate selection module. Trust in archived approval and evaluation provenance belongs to the kernel.
