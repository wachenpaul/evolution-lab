#!/usr/bin/env bash
# Stage 1 of the Windows acceptance: every software test inside the EvolutionLab WSL distribution.
#
# Runs as root after provision.sh. Writes one log per step, environment.json and
# summary.md into REPORT_DIR. No model is contacted; the Strata check only asks
# whether something answers on the Windows loopback port.
#
# Usage: acceptance.sh REPORT_DIR [STRATA_PORT]
# Exit codes: 0 every required step passed, 3 a required step failed, 2 usage error.
set -u

OUT=${1:?report directory}
STRATA_PORT=${2:-8080}
BASE=${EVOLUTION_LAB_BASE:-/opt/evolution-lab}
REPO=${EVOLUTION_LAB_REPO:-$BASE/repo}
SMI=${EVOLUTION_LAB_NVIDIA_SMI:-/usr/lib/wsl/lib/nvidia-smi}

export PATH=$BASE/venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export PLAYWRIGHT_BROWSERS_PATH=${PLAYWRIGHT_BROWSERS_PATH:-$BASE/ms-playwright}
export LANG=C.UTF-8 PYTHONUTF8=1 CI=1

[ "$(id -u)" = 0 ] || { echo "acceptance: run as root (the workspace and Docker checks need it)" >&2; exit 2; }
[[ "$STRATA_PORT" =~ ^[0-9]{1,5}$ ]] || { echo "acceptance: invalid Strata port" >&2; exit 2; }
mkdir -p "$OUT" || exit 2
cd "$REPO" || exit 2

HEADLESS=$(ls "$PLAYWRIGHT_BROWSERS_PATH"/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell 2>/dev/null | sort | tail -n 1)
ROWS=()
FAILED=0

# step NAME required|optional COMMAND...
step() {
    local name=$1 kind=$2 log="$OUT/$1.log" start code seconds status
    shift 2
    echo "==> $name"
    start=$(date +%s)
    "$@" >"$log" 2>&1
    code=$?
    seconds=$(( $(date +%s) - start ))
    if [ "$code" = 0 ]; then
        status=passed
    elif [ "$kind" = required ]; then
        status="FAILED (exit $code)"
        FAILED=1
    else
        status="not available (exit $code)"
    fi
    ROWS+=("| \`$name\` | $kind | $status | ${seconds} s |")
    echo "    $status after ${seconds} s"
}

python_tests() {
    EVOLUTION_LAB_CHECK_DOCKER=1 EVOLUTION_LAB_CHROMIUM="$HEADLESS" \
        python -m unittest discover -s tests_evolution_lab -v
}

# Every test must run here: a skip means Docker, Chromium or root was not available.
no_skipped_tests() {
    local skipped
    skipped=$(grep -E '\.\.\. skipped' "$OUT/python-tests.log")
    if [ -n "$skipped" ]; then
        echo "$skipped"
        return 1
    fi
    grep -E '^Ran [0-9]+ tests' "$OUT/python-tests.log"
}

web_build() (
    cd web && npm ci --no-audit --no-fund --loglevel=error && npm run build && npm run check:api
)

web_ui_tests() (
    cd web && npx --no-install playwright test --reporter=list
)

gpu_telemetry() {
    python - "$SMI" <<'EOF'
import sys
from evolution_lab.publishers import NvidiaSmi

smi = NvidiaSmi(sys.argv[1], timeout_seconds=20)
reading = smi.read()
print(reading if reading is not None else f'no reading: {smi.last_error}')
sys.exit(0 if reading is not None and reading.memory_total_mib else 1)
EOF
}

strata_loopback() {
    local code
    code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "http://127.0.0.1:$STRATA_PORT/v1/models")
    echo "HTTP $code from http://127.0.0.1:$STRATA_PORT/v1/models"
    # Any HTTP answer, including 401 without a key, proves the mirrored loopback path.
    [ "$code" != 000 ]
}

step python-tests required python_tests
step no-skipped-tests required no_skipped_tests
step upstream-tests required python -m pytest -q tests
step web-build required web_build
step web-ui-tests required web_ui_tests
step gpu-telemetry required gpu_telemetry
step strata-loopback optional strata_loopback

python - "$OUT/environment.json" "$SMI" <<'EOF'
import json, platform, subprocess, sys

def run(*argv):
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=30).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None

facts = {
    'kernel': platform.release(),
    'debian': run('cat', '/etc/debian_version'),
    'python': platform.python_version(),
    'docker_server': run('docker', 'version', '--format', '{{.Server.Version}}'),
    'docker_os': run('docker', 'info', '--format', '{{.OperatingSystem}}'),
    'node': run('node', '--version'),
    'commit': run('git', 'rev-parse', 'HEAD'),
    'gpu': run(sys.argv[2], '--query-gpu=name,driver_version,memory.total', '--format=csv,noheader'),
}
with open(sys.argv[1], 'w', encoding='utf-8') as handle:
    json.dump(facts, handle, indent=2)
    handle.write('\n')
EOF

{
    echo "# Windows acceptance, stage 1"
    echo
    echo "Commit \`$(git rev-parse --short HEAD)\`, $(date -u +%Y-%m-%dT%H:%M:%SZ). Details in environment.json and one log per step."
    echo
    echo "| Step | Kind | Result | Time |"
    echo "|---|---|---|---|"
    printf '%s\n' "${ROWS[@]}"
    echo
    grep -E '^Ran [0-9]+ tests|^(OK|FAILED)' "$OUT/python-tests.log" | sed 's/^/    /'
    if [ "$FAILED" = 0 ]; then
        echo
        echo "Stage 1 passed. Stage 2 (a real Qwen run through Strata) can be prepared."
    fi
} >"$OUT/summary.md"

cat "$OUT/summary.md"
[ "$FAILED" = 0 ] || exit 3
