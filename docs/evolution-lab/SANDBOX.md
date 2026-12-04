# P1 fixture sandbox policy

`evolution_lab.sandbox` builds an immutable Docker create specification for a single synthetic fixture worker. The trusted supervisor supplies the full local image ID and verifies it against Docker image inspect data before planning container creation. This ID identifies the reviewed image configuration and its layer identities. Pin and review the image and fixture entrypoint on the authorized host before approving it for use.

`FixtureRequest` contains a fixture ID and up to 32 named scalar inputs. Its versioned UTF-8 JSON goes through standard input with a 16 KiB byte limit. All requests use the same executable and protocol argument. The fixture executable is responsible for treating every input as data. It receives only authorized public inputs from the broker.

The specification requires Linux/amd64, the local image ID, disabled pulling, a fixed non-root UID/GID, a read-only root filesystem, a private PID/IPC/cgroup environment, a disabled network, dropped capabilities, and no new privileges. It permits a 16 MiB writable `/work` tmpfs with `noexec`, `nosuid` and `nodev`, plus an 8 MiB Docker shared-memory allocation. CPU, memory including swap, and PIDs are capped at one CPU, 256 MiB and 64 PIDs. The environment contains three fixed variables. The plan includes a 30-second supervisor deadline and a shared 64 KiB output budget. Enforce both in the supervisor when attaching the worker streams.

The intended supervisor sequence is:

1. Establish host approval, trusted image provenance and a run admission reservation. Read the local image's inspect result on the trusted Docker control plane.
2. Call `prepare_fixture` to validate the image identity, platform and fixture-specific configuration. The returned plan contains the offline `docker container create` arguments and standard-input bytes.
3. Before any start, use exact container identity to read independent Docker container inspect data. `verify_created_container` checks the creation ID, unstarted state, image ID, entrypoint, environment, filesystem and mount declarations, protected system paths, network, privileges and limits. It rejects unsafe or missing policy settings without echoing observed values. Dispose of rejected containers under supervisor control.
4. The eventual supervisor must attach only to the verified ID, manage the bounded streams and monotonic deadline, and verify process exit before accepting output. Archive and verify fixture results separately from worker execution. On cancel, failure or restart, keep the reservation until bounded cleanup and verified exit or a recorded recovery requirement.

This increment provides the specification and inspect validators. The supervisor lifecycle, image build, trusted local Docker connection, real process deadlines and reaping, isolated artifact capture, and host-level control checks still require integration. Inspect reports configured limits, so the target must also measure cgroup enforcement, verify the default seccomp and host security policy, and prove that the local Docker daemon and runtime are correctly isolated. The unit tests use synthetic inspect records and require only Python.

```shell
python -m unittest discover -s tests_evolution_lab -p test_sandbox.py -v
```
