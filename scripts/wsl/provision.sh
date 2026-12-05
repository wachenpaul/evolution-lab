#!/usr/bin/env bash
# Prepare the EvolutionLab WSL distribution for the Windows acceptance (stage 1).
#
# Runs as root inside the dedicated Debian 13 distribution that
# scripts/windows-acceptance.ps1 imports. It is safe to run again: packages,
# the checkout, the Python environment and the browsers are brought up to date.
#
# Usage: provision.sh REPO_URL|WINDOWS_CHECKOUT_PATH BRANCH COMMIT|-
# A local path (the Windows checkout under /mnt/...) needs no GitHub credentials, so a private
# repository works without signing in inside WSL.
set -euo pipefail

URL=${1:?repository URL}
BRANCH=${2:?branch}
COMMIT=${3:--}
BASE=${EVOLUTION_LAB_BASE:-/opt/evolution-lab}
REPO=$BASE/repo
DESKTOP_CLI=/mnt/wsl/docker-desktop/cli-tools/usr/bin

# Never pick up Windows programs through WSL interop (python.exe, docker.exe).
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8
export PLAYWRIGHT_BROWSERS_PATH=$BASE/ms-playwright

fail() { echo "provision: $*" >&2; exit 2; }

[ "$(id -u)" = 0 ] || fail "run as root"
. /etc/os-release
[ "${ID:-}" = debian ] && [ "${VERSION_CODENAME:-}" = trixie ] || fail "expected Debian 13 (trixie), found ${PRETTY_NAME:-unknown}"

echo "==> Debian packages"
apt-get update -qq
apt-get install -y -qq --no-install-recommends \
    ca-certificates curl git gcc libc6-dev procps util-linux \
    python3 python3-venv nodejs npm >/dev/null

echo "==> Docker Engine of Docker Desktop"
if [ ! -x /usr/bin/docker ] && [ -x "$DESKTOP_CLI/docker" ]; then
    ln -s "$DESKTOP_CLI/docker" /usr/bin/docker
fi
[ -x /usr/bin/docker ] || fail "the Docker client is missing; enable Docker Desktop's WSL integration for this distribution"
[ -S /var/run/docker.sock ] || fail "the Docker socket is missing; enable Docker Desktop's WSL integration for this distribution"
echo "    server $(docker version --format '{{.Server.Version}}')"

echo "==> Repository"
mkdir -p "$BASE"
if [ -d "$URL" ]; then
    # The Windows checkout belongs to another user as WSL sees it; trust exactly this path.
    git config --system --get-all safe.directory | grep -qxF "$URL" || git config --system --add safe.directory "$URL"
    git config --system --get-all safe.directory | grep -qxF "$URL/.git" || git config --system --add safe.directory "$URL/.git"
fi
if [ ! -d "$REPO/.git" ]; then
    git clone --quiet --branch "$BRANCH" "$URL" "$REPO"
fi
cd "$REPO"
git remote set-url origin "$URL"
git fetch --quiet origin "$BRANCH"
if [ "$COMMIT" != - ] && git cat-file -e "$COMMIT^{commit}" 2>/dev/null; then
    git checkout --quiet --force --detach "$COMMIT"
else
    [ "$COMMIT" = - ] || echo "    commit $COMMIT is not on origin/$BRANCH; using the branch head"
    git checkout --quiet --force --detach FETCH_HEAD
fi
git clean -fdxq -e web/node_modules
echo "    $(git rev-parse HEAD)"

echo "==> Python environment"
[ -x "$BASE/venv/bin/python" ] || python3 -m venv "$BASE/venv"
"$BASE/venv/bin/pip" install --quiet --disable-pip-version-check -r requirements_evolution_lab_dev.txt
"$BASE/venv/bin/python" --version

echo "==> Web dependencies and Playwright browsers"
cd web
npm ci --no-audit --no-fund --loglevel=error
npx --no-install playwright install --with-deps chromium >/dev/null
# The browser broker starts Chromium as nobody, so the browsers must be readable by everyone.
chmod -R a+rX "$PLAYWRIGHT_BROWSERS_PATH"
echo "    node $(node --version)"
echo "provisioned"
