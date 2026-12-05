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

A **task job** gives the agent a coding task (`normalize-tags`, `invoice-calculator`, levels L1–L3, train and validation splits) in `/work/task`. Afterwards a container without network runs `task/solution.py` on hidden inputs, and the kernel scores the output. A **self-improvement job** asks Qwen on the trusted side to diagnose a weak train task of the parent. It then lets the parent agent edit its own code in `/work/agent`. The child snapshot goes through the risk check. In `risk_gated` mode, high-risk children are parked for the owner. In `unattended` mode, `--high-risk` decides whether they are parked or run. A child joins the archive only if its score beats its parent's by more than `--noise`.

## First run on the target (WSL, Docker Desktop, Strata)

```bash
python -m evolution_lab.dgm_loop build-images
sudo mkdir -p /srv/el-workspaces
sudo mount -t tmpfs -o size=64g,noexec,nosuid,nodev,mode=0700 tmpfs /srv/el-workspaces
sudo chown "$(id -u):$(id -g)" /srv/el-workspaces
python -m evolution_lab.dgm_loop run --run-dir results/loop/first --workspaces /srv/el-workspaces \
  --url http://127.0.0.1:PORT/v1 --model MODEL --generations 2 --workers 1 --difficulties L1
python -m evolution_lab.dgm_loop review --run-dir results/loop/first
```

`touch results/loop/first/STOP` stops the run; the same `run` command resumes it. For each job, `results/loop/RUN/nodes/NODE/` holds:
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
