# Target acceptance for P0 and P1

P0 target verification and P1 runtime acceptance are open. This page records the evidence required on an authorized Windows/WSL2 target. Record the verified Git revision and keep raw host diagnostics and probe reports under the ignored `results/` directory. Only reviewed summaries belong in Git.

## Windows acceptance, stage 1

The trusted kernel is Linux code. On the Windows target it runs in a dedicated WSL2 distribution, and Docker Desktop provides the Docker Engine (owner decision in [DECISIONS](DECISIONS.md)). From the repository on the Windows PC:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\windows-acceptance.ps1
```

The script prepares the PC and then runs every software test without a model:

1. It checks WSL2 and installs it if needed. Installation asks once for administrator approval and needs a restart; run the script again afterwards.
2. It sets `networkingMode=mirrored` in `%UserProfile%\.wslconfig`, keeping a backup of an existing file, and restarts WSL once. WSL then reaches Strata on Windows through 127.0.0.1.
3. It installs Docker Desktop with winget if needed (administrator approval once, then sign out and back in and accept Docker's terms) and starts it.
4. It imports the `EvolutionLab` distribution from the pinned `debian:trixie-20261123` image. Debian 13 provides CPython 3.13 under `/usr`, which the coding image tests need.
5. It enables Docker Desktop's WSL integration for that distribution only.
6. `scripts/wsl/provision.sh` installs the Debian packages, clones the Windows checkout (no GitHub sign-in inside WSL, so the private repository works) at the same commit, and installs the Python environment, the web dependencies and the Playwright browsers.
7. `scripts/wsl/acceptance.sh` runs as root: every Evolution Lab test with the Docker checks enabled, then a check that no test was skipped, the upstream tests, the web build and API contract check, the Playwright UI tests, a GPU reading through WSL's `nvidia-smi`, and an optional check that Strata answers on the Windows loopback port (8080 by default, `-StrataPort` to change).

Reports go to `results\windows-acceptance\<timestamp>\`: `summary.md`, `environment.json` and one log per step. Provisioning passed on Debian 13 from the pinned image. In that image all 409 tests, including the Chromium tests, and the web build and UI tests passed; the ten Docker checks were not enabled there. Chromium needs unprivileged user namespaces for its sandbox. A WSL distribution has them, but a Docker container with the default seccomp profile does not. `acceptance.sh` passed every step on the development cloud with Docker 29.9.3: all 409 tests without a skip, the upstream tests, the web build and the UI tests, with a recorded `nvidia-smi` stand-in. The Windows steps, Docker Desktop's handling of the workspace bind mounts and the mirrored loopback path need the first run on the target.

Stage 2, a real Qwen run on one task family through Strata with approvals in the operator UI, starts after stage 1 passes.

## P0 inference evidence

1. Record the Windows and WSL2 versions, Linux kernel, Docker client and server versions, GPU and driver, CUDA build and pinned Python version. Verify the served model checkpoint and chat template against their digests. Record the engine build, quantization, KV format, MTP depth and cache condition. Follow the [probe instructions](README.md) for recording the declared profile.
2. With the reviewed Qwen4 endpoint already running on loopback, run the read-only preflight. Use the existing explicitly confirmed synthetic bake-off for the initial protocol and capacity screening. Keep endpoint access and credentials on the trusted side. The existing screen covers protocol and output checks with bounded synthetic prompts.
3. Run the [engine benchmark](ENGINE-BENCHMARK.md) once to measure all pinned engine profiles automatically. Review its summary and skipped profiles. Then compare 1, 2, 4 and 8 simultaneous requests where the target configuration supports them. Record cold and warm runs with identical workloads and at least three repeats for screening. Start with the reference profile and compare like-for-like profiles before varying quantization. Record concurrency verified by the engine, sample counts, correctness, cross-session isolation, failures, latency, throughput and GPU memory. Preserve unknown values for unavailable cache and device metrics.
4. Bind the small, independently evaluated closed-loop quality check to the same suite, model and limits after its P1 isolation and P2 verifier prerequisites are verified. Select a pinned profile and fallback using comparable quality and measured throughput. Record missing evidence explicitly and leave P0 open until the target criteria are met.

## P1 runtime evidence

| Area | Target evidence |
|---|---|
| Worker environment | A reviewed, nonprivileged runtime with a pinned image and toolchain. Verify fixed CPU, memory, process, storage and time bounds. |
| Trust boundary | Use harmless negative fixtures to check workspace containment, symlink rejection, unavailable host mounts other than the job's own workspace directory, unavailable credentials, no external network, and inaccessible verifier inputs and management controls. |
| Export and evaluation | Mount the candidate workspace root as a dedicated size-bounded `noexec,nosuid,nodev` filesystem and run `execute-workspace-batch` once. Verify worker exit before capture. Check contained regular-file export against its digest. Evaluate using independent trusted state and compare the parent and child on matched cases, profile and budgets. |
| Stop and recovery | Exercise real cancellation and cleanup, including timed-out tools, lost workers and restarts. Confirm no duplicate jobs, no reserved-budget loss and no remaining processes after a verified stop. |
| Review and activation | Keep candidate admission and promotion under human review. Obtain explicit approval for the bounded baseline after the preceding checks. The upstream runner remains a comparison reference. |

## Native coding handoff

The software path has already been exercised with mock model output and cloud Docker. The Windows/WSL2 acceptance run needs its own records for each trust boundary.

1. Prepare one `coding-proposal-spec` tied to the reviewed local Qwen endpoint and recorded profile. Confirm the request budget and retain the returned private draft's digest. Review the exact draft before preparing a candidate image. [Local provider workflow](LOCAL-PROVIDER.md)
2. Record the reviewed image ID, its source label and the native runtime digest next to the approved `coding-fixture-spec`. Bind the separate execution manifest to the fixture and retain the independent preflight attestation. [Native coding workflow](BENCHMARKS.md)
3. Record isolation and verified cleanup from the target daemon. Retain the independent verdict and the exact run manifest digest in the operator archive. Use the protected archive for locked cases.
4. Record Windows launch and shutdown, cross-process Stop, recovery of outstanding reservations and the bounded soak result. Close phase and release gates using the actual target evidence.
