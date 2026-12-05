# Decisions

- Upstream DGM remains the Git ancestor; new files are namespaced. Do not modify the upstream baseline without explicit review. Fix small defects directly in the fork after that review instead of building parallel replacements. Develop on a separate branch, PR to main after tests.
- Local Qwen4 is mandatory; engine and quantization remain measurement-dependent. No external API fallback.
- Initial domains: coding, browser use, application development, long-horizon tasks. Visual mode requires confirmed model and runtime support. CAD/PCB are deferred transfer tasks.
- No imported evolution population. Existing logs and prototype stay private; do not commit them to the public fork without review.
- P0 uses Python standard library only, a local model endpoint, deterministic fixtures and a JSON report. Engine-native telemetry, real coding/browser evaluation and sandbox execution are out of scope for this increment.
- Future architecture: separate immutable trusted kernel and mutable candidate workspace; no access to protected evaluation, host secrets, real websites, arbitrary external services or management controls. Human-approved candidates and task families, strict resource caps, audited stop.

- P1 increment A uses a trusted transactional SQLite ledger and a pure exported-byte identity library before connecting worker processes. One campaign per ledger/host; recovery conservatively blocks new admission until the supervisor verifies worker cleanup. No automatic restarts. A ledger ACK never substitutes for OS-level cancellation or checkpoint validation. Snapshot v1 restricts portable paths and size; trusted export and human-reviewed promotion remain separate gates.
- Parent selection uses upstream `choose_selfimproves` with the reviewed fixes (CLI `best` choice, descending `best` ranking, fully solved and empty archives). No separate selection module. Trust in archived approval and evaluation provenance belongs to the kernel.

## Owner decisions (December 2026)

- Candidate workspaces are host directories bind-mounted as `/work`. The trusted supervisor captures `agent/` with `capture_workspace` only after Docker has confirmed the worker's exit and removal. Because a bind mount has no size limit of its own, the workspace root must be a dedicated filesystem that is size-bounded and mounted `noexec,nosuid,nodev`. The supervisor checks this before every job. This intentionally replaces the earlier target criterion of no host mounts for the candidate workspace. Every other host path stays unavailable.
- Browser tasks use headless Chromium on the trusted host. Chromium gets no network access: every page request is intercepted over the DevTools protocol and answered from the trusted fixture, and the model only sends validated browser actions.
- The owner wants browser and agent tasks that also run against real internet sites, not only local fixtures. Before that, the security model must be reviewed again (real accounts, real side effects, untrusted page content reaching the model, data leaving the host). One alternative to evaluate in that review is building local fixture replicas of real sites. Until that review, browser work stays on local fixtures.
- GPU time for `verified_tasks_per_gpu_hour` is the run's reservation: from the start of supervised execution until the run is retired. Only one run holds the host admission lease, so the GPU is reserved for the whole run. Idle time counts as cost.
- Hardware telemetry polls `nvidia-smi` from a trusted supervisor thread (standard library only, no NVML dependency). Values are point samples, not peaks. Missing tool, missing GPU or failed reads appear as `unavailable`, never as zero.
- Open architectural questions and workarounds for existing code go to the owner before implementation (see `AGENTS.md`).
