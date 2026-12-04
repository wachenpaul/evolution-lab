# P1 fixture sandbox policy

`evolution_lab.sandbox` builds an immutable Docker create specification for a single synthetic fixture worker. The trusted supervisor supplies the full local image ID and verifies it against Docker image inspect data before planning container creation. This ID identifies the reviewed image configuration and its layer identities. Pin and review the image and fixture entrypoint on the authorized host before approving it for use.

`FixtureRequest` contains a fixture ID and up to 32 named scalar inputs. Its versioned UTF-8 JSON goes through standard input with a 16 KiB byte limit. All requests use the same executable and protocol argument. The fixture executable is responsible for treating every input as data. It receives only authorized public inputs from the broker.

The specification requires Linux/amd64, the local image ID, disabled pulling, a fixed non-root UID/GID, a read-only root filesystem, a private PID/IPC/cgroup environment, a disabled network, dropped capabilities, and no new privileges. It permits a 16 MiB writable `/work` tmpfs with `noexec`, `nosuid` and `nodev`, plus an 8 MiB Docker shared-memory allocation. CPU, memory including swap, and PIDs are capped at one CPU, 256 MiB and 64 PIDs. The environment contains three fixed variables. The plan includes a 30-second supervisor deadline and a shared 64 KiB output budget. Enforce both in the supervisor when attaching the worker streams.

The intended supervisor sequence is:

1. Establish host approval, trusted image provenance and a run admission reservation. Read the local image's inspect result on the trusted Docker control plane.
2. Call `prepare_fixture` to validate the image identity, platform and fixture-specific configuration. The returned plan contains the offline `docker container create` arguments and standard-input bytes.
3. Before any start, use exact container identity to read independent Docker container inspect data. `verify_created_container` checks the creation ID, unstarted state, image ID, entrypoint, environment, filesystem and mount declarations, protected system paths, network, privileges and limits. It rejects unsafe or missing policy settings without echoing observed values. Dispose of rejected containers under supervisor control.
4. The supervisor attaches only to the verified ID, manages bounded streams and a monotonic deadline, and verifies process exit and container removal before accepting output. Archive and verify fixture results separately from worker execution. On cancel, failure or restart, keep the reservation until bounded cleanup and verified exit or a recorded recovery requirement.

`execute_fixture()` implements this lifecycle for one typed approval and request. Its `LocalDockerBackend` accepts an approved absolute executable and an empty trusted CLI configuration directory. It connects only to the local Unix socket from Linux or WSL2. Its subprocess transport bounds both output pipes and cancels and reaps the client. A separate cleanup deadline applies to the exact container ID. Creation without a verified ID, and cleanup without an independently confirmed absence, return `RECOVERY_REQUIRED` with output suppressed.

The test suite uses synthetic inspect records, an injected CLI transport, and short local test subprocesses. No Docker daemon is required for these tests. The reviewed fixture image, daemon and runtime compatibility, cgroup and seccomp enforcement, isolated artifact capture, and integration into the live scheduler remain open for target verification and approval.

`execute_snapshot_job()` connects this lifecycle to the ledger. It checks the approved image, fixture, expected snapshot, host policy and preflight pins before reserving a worker slot. The worker polls the ledger for pause or stop even if the request comes from a different process. It passes only an opaque fixture request to the container. After cleanup, the trusted verifier checks the USTAR contents against the pinned snapshot digest. Verified artifacts follow the archive's split rules. An uncertain worker retains its reservation and requires independent cleanup before settlement.

```shell
python -m unittest discover -s tests_evolution_lab -p test_sandbox.py -v
```
