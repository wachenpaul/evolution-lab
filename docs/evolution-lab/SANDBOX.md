# P1 fixture sandbox policy

`evolution_lab.sandbox` builds an immutable Docker create specification for a single synthetic fixture worker. The trusted supervisor supplies the full local image ID and verifies it against Docker image inspect data before planning container creation. This ID identifies the reviewed image configuration and its layer identities. Pin and review the image and fixture entrypoint on the authorized host before approving it for use.

`FixtureRequest` contains a fixture ID and up to 32 named scalar inputs. Its versioned UTF-8 JSON goes through standard input without a size limit. All requests use the same executable and protocol argument. The fixture executable is responsible for treating every input as data. It receives only authorized public inputs from the broker.

The specification requires Linux/amd64, the local image ID, disabled pulling, a fixed non-root UID/GID, a read-only root filesystem, a private PID/IPC/cgroup environment, a disabled network, dropped capabilities, and no new privileges. It permits a writable `/work` tmpfs with `noexec`, `nosuid` and `nodev` and no size of its own, plus a 16 GiB Docker shared-memory allocation. Memory including swap is capped at 16 GiB; tmpfs and shared memory count against that cap (owner decision, see [DECISIONS](DECISIONS.md)). CPU and PIDs stay capped at one CPU and 64 PIDs. The environment contains three fixed variables. The plan includes a 30-second supervisor deadline, which the supervisor enforces when attaching the worker streams. Container output has no size limit by default; a caller can still set one.

The intended supervisor sequence is:

1. Establish host approval, trusted image provenance and a run admission reservation. Read the local image's inspect result on the trusted Docker control plane.
2. Call `prepare_fixture` to validate the image identity, platform and fixture-specific configuration. The returned plan contains the offline `docker container create` arguments and standard-input bytes.
3. Before any start, use exact container identity to read independent Docker container inspect data. `verify_created_container` checks the creation ID, unstarted state, image ID, entrypoint, environment, filesystem and mount declarations, protected system paths, network, privileges and limits. It rejects unsafe or missing policy settings without echoing observed values. Dispose of rejected containers under supervisor control.
4. The supervisor attaches only to the verified ID, manages bounded streams and a monotonic deadline, and verifies process exit and container removal before accepting output. Archive and verify fixture results separately from worker execution. On cancel, failure or restart, keep the reservation until bounded cleanup and verified exit or a recorded recovery requirement.

`execute_fixture()` implements this lifecycle for one typed approval and request. Its `LocalDockerBackend` accepts an approved absolute executable and an empty trusted CLI configuration directory. It connects only to the local Unix socket from Linux or WSL2. Its subprocess transport bounds both output pipes and cancels and reaps the client. A separate cleanup deadline applies to the exact container ID. Creation without a verified ID, and cleanup without an independently confirmed absence, return `RECOVERY_REQUIRED` with output suppressed.

The test suite uses synthetic inspect records, an injected CLI transport, and short local test subprocesses. Daemon compatibility and enforcement of cgroup, seccomp and workspace boundaries require target verification before any candidate run.

`execute_snapshot_job()` connects this lifecycle to the ledger. It checks the approved image, fixture, expected snapshot, host policy and preflight pins before reserving a worker slot. The worker polls the ledger for pause or stop even if the request comes from a different process. It passes only an opaque fixture request to the container. After cleanup, the trusted verifier checks the USTAR contents against the pinned snapshot digest. Verified artifacts follow the archive's split rules. An uncertain worker retains its reservation and requires independent cleanup before settlement.

## Fixed snapshot reference image

On Linux/amd64, `python -m evolution_lab prepare-snapshot-image --context results/snapshot-image` compiles the repository-owned fixture with `/usr/bin/cc` and a static C library. It prepares a fresh two-file Docker context without contacting Docker. Retain the emitted source, recipe and executable digests with the toolchain version. The worker accepts one exact fixture request. A fixed child writes `agent/fixture.txt` in the workspace. Its parent waits for a successful exit, reopens the regular single-link file through the workspace directory descriptor and encodes the captured bytes in USTAR. The scratch image contains the fixture binary and no toolchain. The trusted supervisor checks the resulting snapshot identity after verified container cleanup.

On the approved target, build that context with `docker build --platform linux/amd64 --network=none --iidfile results/snapshot-image.id results/snapshot-image`. Review the image contents, full image ID and actual host configuration independently. `python -m evolution_lab snapshot-fixture-spec --image-id IMAGE_ID` prints the expected snapshot identity and the image-bound benchmark digest for the trusted run manifest. Set a single job slot and one step. The ledger must already contain the matching run, successful independent preflight attestation and operator Start before the CLI can contact Docker.

On that same authorized host run `python -m evolution_lab execute-snapshot-fixture --db results/control.db --run RUN_ID --image-id IMAGE_ID --docker-config EMPTY_CONFIG --archive-dir results/activity --confirm-fixture`. Use `--docker-bin` if the approved client lives outside `/usr/bin/docker`. This one-job command reaches `COMPLETED` after successful verification and cleanup. Uncertain cleanup retains the reservation. Software tests compare two builds and exercise independent archive verification with simulated and real cloud Docker. The Windows/WSL2 target has its own acceptance checklist.

`snapshot-batch-spec --image-id IMAGE_ID` prints the plan digest for a fixed two-job snapshot batch, with two slots and two reserved steps. Create and start a run whose independently reviewed manifest matches that plan. Use `execute-snapshot-batch` with the same operator arguments as the single fixture. Each worker reserves its capacity in the ledger before Docker is contacted. Stop closes admission for queued jobs and signals active workers. The batch records each outcome and keeps uncertain reservations for reconciliation.

## Workspace export after cleanup

The trusted Linux supervisor can use `capture_workspace(workspace_fd)` after confirming that the workspace is quiescent and its descriptor is bound to the approved fixture. The exporter walks only `agent/` using pinned directory and file descriptors. It records symbolic links as target text without following them, reads hard-linked files as ordinary files, keeps the executable bit, and skips and reports special files and names that are not UTF-8. It rejects mount crossings, unstable files, and depth, count or byte overruns. It emits a canonical tar for independent inspection via `read_snapshot_archive()`. The capture does not itself verify candidate process cleanup; the candidate scheduler below enforces that precondition.

## Candidate workspaces

Candidate workers edit their agent code in a host directory that the supervisor owns (owner decision, see [DECISIONS](DECISIONS.md)). `evolution_lab.candidate_workspace.WorkspaceRoot` accepts an operator-provided root directory only if:

- the path is canonical and absolute, contains no links, and is a private (`0700`) directory owned by the supervisor;
- its filesystem is mounted `noexec,nosuid,nodev`;
- if the operator configures `--workspace-max-bytes`, the whole filesystem is at most that size. By default there is no size limit (owner decision, see [DECISIONS](DECISIONS.md)). A bind mount has no size limit of its own, so a dedicated filesystem is the limit. A candidate that fills it only makes jobs on that filesystem fail.

The supervisor repeats these checks before every job. For each job it creates a fresh directory, writes the parent's `agent/` files into it through pinned descriptors and binds that directory as the worker's `/work`. Docker applies the source filesystem's `noexec,nosuid,nodev` flags inside the container. A supervisor running as root hands the directory to UID/GID 10001 and runs the worker as that user. A non-root supervisor runs the worker under its own UID and GID, which must not be root. The other sandbox settings are unchanged: no network, read-only root filesystem, no capabilities, no new privileges, and the same CPU, memory and process limits.

Before start, `verify_created_container()` requires exactly one bind mount at `/work` with the expected source, read-write access and `rprivate` propagation, and no tmpfs, legacy binds or further mounts. Plans without a workspace still reject every bind mount.

`execute_candidate_job()` and `execute_candidate_batch()` admit each job through the ledger. Capture happens only after Docker has reported the worker's exit and the container's verified removal. A container's main process ending also ends every remaining process in its PID namespace. Each job ends with one of these results:

- `captured`: the child snapshot differs from the parent. The archive receives the child as `candidate.tar`, a bounded `workspace.diff` and a `workspace-report.json` listing added, removed and modified paths.
- `unchanged`: the worker left the parent's bytes as they were. Only the report is archived.
- `invalid_workspace`: the worker left links, special files or oversized content. Nothing is captured.
- `worker_failed`, `cancelled` or `admission_closed`: the worker failed, was stopped, or the ledger did not admit it.
- `recovery_required`: removal could not be confirmed. The ledger keeps the reservation, the workspace stays on disk for review and nothing is captured.
- `workspace_unavailable`: the root failed its checks. The ledger and Docker are never contacted.

All jobs of a batch start from the parent that the run manifest pins as its candidate. A child snapshot is evidence for paired evaluation and human review. It is never promoted automatically.

The repository-owned reference worker (`sandbox/workspace-fixture/worker.c`) edits and adds files, leaves the parent unchanged, plants a symlink or fails, depending on its fixed request. In edit mode it also leaves a background process behind that would write a file two seconds later. Prepare and run the reference batch on an authorized host:

```sh
python -m evolution_lab prepare-workspace-image --context results/workspace-image
docker build --platform linux/amd64 --network=none --iidfile results/workspace-image.id results/workspace-image
python -m evolution_lab workspace-batch-spec --image-id IMAGE_ID
sudo mount -t tmpfs -o size=64m,noexec,nosuid,nodev,mode=0700 tmpfs /srv/evolution-lab/workspaces
python -m evolution_lab execute-workspace-batch --db results/control.db --run RUN_ID --image-id IMAGE_ID \
    --docker-config EMPTY_CONFIG --archive-dir results/activity --workspace-root /srv/evolution-lab/workspaces --confirm-fixture
```

Create the tmpfs as the user that will run the supervisor, or `chown` it to that user afterwards. `python -m unittest discover -s tests_evolution_lab -p test_candidate_workspace.py -v` covers the policy, root checks, capture and every outcome with a simulated daemon. With `EVOLUTION_LAB_CHECK_DOCKER=1` and root privileges, `test_candidate_workspace_docker.py` mounts a 32 MiB tmpfs and runs the reference worker in real containers. These checks cover parallel capture through the operator command, capture of a planted link as link text, worker failure, and the fact that container exit ends the straggler before capture.

## Docker software release checks

From an authorized Linux/amd64 development host with the local Docker socket, static C compiler and Debian-compatible CPython 3.13 runtime available, explicitly opt in to eight source-built scratch-image checks.

```sh
EVOLUTION_LAB_CHECK_DOCKER=1 python -m unittest discover -s tests_evolution_lab -p test_docker_reference_integration.py -v
```

The tests verify single-worker and two-worker snapshot evidence, capability evidence, stop before container start, and a stop while Docker independently observes two workers running in parallel. They check exact container removal, safe ledger settlement and separate backup and restore. A paired run verifies improvement between two fixed declarative candidates and confirms that approval requires independent locked evidence. Native coding checks cover successful references and a deliberately faulty synthetic candidate in a protected split. The guard worker confirms its non-root identity, dropped capabilities, seccomp filtering, no new privileges, read-only root, constrained writable scratch and loopback-only interfaces from inside the container. These checks passed with cloud Docker 29.9.2 and cgroup v2. They exercise fixed benign fixtures and complement the separate target acceptance checks.

```shell
python -m unittest discover -s tests_evolution_lab -p test_sandbox.py -v
```
