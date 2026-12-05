#!/usr/bin/env bash
# Prepare and start DGM loop runs in the EvolutionLab WSL distribution (after stage 1).
#
# Runs as root inside the distribution that scripts/windows-acceptance.ps1 provisions.
#   loop.sh prepare              build the agent and proxy images, mount the workspace tmpfs, check Strata
#   loop.sh start RUN [ARGS...]  start or resume run RUN; ARGS go to `dgm_loop run` (e.g. --tasks, --generations)
#   loop.sh ui                   serve the management UI with the loop pages on http://127.0.0.1:8765
#   loop.sh stop RUN             ask run RUN to stop (resume later with `start RUN`)
# Environment: STRATA_PORT (default 8080), MODEL (default: the first model Strata lists).
# Runs and UI data live outside the checkout, so re-provisioning (git clean) never removes them.
set -euo pipefail

BASE=${EVOLUTION_LAB_BASE:-/opt/evolution-lab}
REPO=$BASE/repo
PY=$BASE/venv/bin/python
RUNS=$BASE/loop-runs
DATA=$BASE/data
WORKSPACES=/srv/el-workspaces
URL=http://127.0.0.1:${STRATA_PORT:-8080}/v1
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export PLAYWRIGHT_BROWSERS_PATH=$BASE/ms-playwright

fail() { echo "loop: $*" >&2; exit 2; }
[ "$(id -u)" = 0 ] || fail "run as root"
[ -x "$PY" ] || fail "the Python environment is missing; run scripts\\windows-acceptance.ps1 first"
cd "$REPO"

mount_workspaces() {
    mkdir -p "$WORKSPACES"
    if ! mountpoint -q "$WORKSPACES"; then
        mount -t tmpfs -o size=64g,noexec,nosuid,nodev,mode=0700 tmpfs "$WORKSPACES"
    fi
    chmod 0700 "$WORKSPACES"
}

model() {
    if [ -n "${MODEL:-}" ]; then echo "$MODEL"; return; fi
    curl -fsS --max-time 10 "$URL/models" | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["data"][0]["id"])'
}

case "${1:-}" in
    prepare)
        echo "==> Agent and proxy images"
        "$PY" -m evolution_lab.dgm_loop build-images
        docker image ls --format '    {{.Repository}}:{{.Tag}}  {{.Size}}' | grep evolution-lab/ || true
        echo "==> Workspace tmpfs $WORKSPACES"
        mount_workspaces
        findmnt -no OPTIONS "$WORKSPACES" | sed 's/^/    /'
        echo "==> Task catalog"
        "$PY" -m evolution_lab.loop_tasks list | sed 's/^/    /'
        echo "==> Strata at $URL"
        if found=$(model 2>/dev/null); then
            echo "    model: $found"
        else
            echo "    Strata does not answer. Before 'loop.sh start', run in Windows PowerShell from the repository:"
            echo "    powershell -ExecutionPolicy Bypass -File scripts\\benchmark-engines.ps1 -Command serve"
        fi
        mkdir -p "$RUNS" "$DATA"
        echo "Ready."
        ;;
    start)
        run=${2:?run name, e.g. first}
        shift 2
        mount_workspaces
        found=$(model 2>/dev/null) || fail "Strata does not answer at $URL. Start it in Windows PowerShell with
    powershell -ExecutionPolicy Bypass -File scripts\\benchmark-engines.ps1 -Command serve
and keep that window open (or set STRATA_PORT for another port)."
        mkdir -p "$RUNS"
        rm -f "$RUNS/$run/STOP"
        echo "Run $RUNS/$run with model $found"
        exec "$PY" -m evolution_lab.dgm_loop run --run-dir "$RUNS/$run" --workspaces "$WORKSPACES" \
            --url "$URL" --model "$found" "$@"
        ;;
    ui)
        mkdir -p "$DATA" "$RUNS"
        [ -f web/dist/index.html ] || (cd web && npm run build >/dev/null)
        exec "$PY" -m evolution_lab serve --db "$DATA/control.db" --port 8765 --web web/dist --loop-root "$RUNS"
        ;;
    stop)
        run=${2:?run name}
        touch "$RUNS/$run/STOP"
        echo "Stop requested; containers stop within seconds. Resume with: loop.sh start $run"
        ;;
    *)
        sed -n '2,10p' "$0"
        exit 2
        ;;
esac
