# Adapted DGM generation loop

The loop adapts upstream `DGM_outer.py`, `self_improve_step.py` and `coding_agent.py` (owner decisions in [DECISIONS](DECISIONS.md), 2026-12-05). The upstream files stay unchanged as reference.

## Parts

| Part | File |
|---|---|
| Model channel: rounds 60/+30/120, extension, context trimming, transcript | `evolution_lab/model_channel.py` |
| Judge (Qwen via Strata): extensions and candidate risk | `evolution_lab/judge.py` |
| Fixed cheating and escape rules | `evolution_lab/risk_check.py` |
| Agent and evaluation containers, egress proxy, per-job network | `evolution_lab/agent_container.py`, `sandbox/dgm-agent/`, `sandbox/egress-proxy/` |
| Generation loop, task and self-improvement jobs, keep_better, approval mode | `evolution_lab/dgm_loop.py` |
| First agent (adapted from upstream) | `initial_evolution_lab/agent/` |
| Task catalog: statements, starter repositories, hidden checks | `evolution_lab/loop_tasks/` |
| Evaluation runner inside the container | `sandbox/dgm-agent/evaluate.py` |

A **task job** copies a catalog task's starter repository to `/work/task` and gives the agent the task statement. There are four domains: coding, browser use, application development and long-horizon work. After the session the kernel captures the repository. A container without network then runs the task's driver once per hidden case, each time on a fresh copy of that repository. The container returns only observations; the kernel compares them with the expected results. A task passes only when every hidden case passes.

A **self-improvement job** asks Qwen on the trusted side to diagnose a weak training task of the parent. The diagnosis sees the task statement, the agent's log and the names of the failed hidden cases, never validation tasks. The parent agent then edits its own code in `/work/agent`. The child snapshot goes through the risk check. In `risk_gated` mode, high-risk children are parked for the owner. In `unattended` mode, `--high-risk` decides whether they are parked or run. Each task scores 1 point when every hidden case passes, otherwise half its share of passed cases. A child joins the archive only if its mean score beats its parent's by more than `--noise`.

### Task catalog

Each task directory holds:

| Part | Visible to the agent | Purpose |
|---|---|---|
| `task.json` | no | id, title, domain, split, timeouts |
| `statement.md` | yes | complete specification |
| `repo/` | yes | starter repository with visible example tests |
| `check.py` | no | generates hidden cases and expected results from the run seed |
| `driver.py` | no (it runs in the evaluation container) | runs the candidate per case and returns observations |
| `reference/` | no | complete solution; must pass every case |
| `mutants/` | no | plausible wrong solutions; each must fail |

Check the catalog with `python -m evolution_lab.loop_tasks check` and list it with `python -m evolution_lab.loop_tasks list`. The self-check runs only our own reference and mutant code, outside a container.

## First run on the target (WSL, Docker Desktop, Strata)

After stage 1 (`scripts\windows-acceptance.ps1`), `scripts/wsl/loop.sh` runs everything as root in the `EvolutionLab` distribution. Runs live in `/opt/evolution-lab/loop-runs`, outside the checkout, so re-provisioning never removes them.

Strata serves the model on Windows. Start it in its own PowerShell window from the repository and leave the window open:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\benchmark-engines.ps1 -Command serve
```

- **What `serve` uses:** the benchmark's own Strata install, data folder and model links with the `strata-q4xl` flags.
- **Port:** the server answers on `127.0.0.1:8080`; `-Port` changes it.
- **Startup:** a Strata instance that is already running is stopped first. The model loads in about 15 s once it has been prepared.
- **Stopping:** Ctrl+C stops the server.

The loop is then driven from WSL:

```powershell
wsl -d EvolutionLab -u root -- bash /opt/evolution-lab/repo/scripts/wsl/loop.sh prepare
wsl -d EvolutionLab -u root -- bash /opt/evolution-lab/repo/scripts/wsl/loop.sh start first --generations 2 --workers 1 --tasks regex-engine,ledger-balance
wsl -d EvolutionLab -u root -- bash /opt/evolution-lab/repo/scripts/wsl/loop.sh ui
wsl -d EvolutionLab -u root -- bash /opt/evolution-lab/repo/scripts/wsl/loop.sh stop first
```

- **`prepare`:**
  - builds the agent and proxy images;
  - mounts the `noexec,nosuid,nodev` workspace tmpfs at `/srv/el-workspaces`;
  - lists the task catalog;
  - checks that Strata answers on `127.0.0.1:8080` (`STRATA_PORT` changes the port).
- **`start`:**
  - takes the model from Strata's model list, or from `MODEL`;
  - resumes an existing run of the same name.
- **`ui`:** serves the management UI with the loop pages on `http://127.0.0.1:8765`.
- **`stop`:** stops the run. The same `start` command resumes it.

For each job, `/opt/evolution-lab/loop-runs/RUN/nodes/NODE/` holds:
- the trusted round transcript (`transcript.jsonl`);
- the agent's chat history and the container log;
- the results.

For children it also holds the snapshot and diff; their risk report is in `state.json`.

## Open on the target

- **Software only:** these parts were checked only in software, with a fake model and local stand-ins for the containers:
  - image build;
  - egress proxy (host, home network and other job containers must be unreachable);
  - Unix-socket bind mount through Docker Desktop;
  - bind mounts of the tmpfs workspace;
  - a real Qwen session.
- **Ledger and UI:** the loop does not yet use the run ledger or the management UI.
- **AGENTS.md:** it still says that candidate promotion requires human review. The approval modes recorded in DECISIONS.md need the owner to update that rule.
