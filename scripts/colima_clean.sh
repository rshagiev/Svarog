#!/usr/bin/env bash
set -euo pipefail

PROFILE="${COLIMA_PROFILE:-default}"
SOCKET_PATH="${HOME}/.colima/${PROFILE}/docker.sock"
DOCKER_HOST="unix://${SOCKET_PATH}"

colima_cmd() {
	colima --profile "${PROFILE}" "$@"
}

echo "→ Checking Colima profile \"${PROFILE}\""
if colima_cmd status >/dev/null 2>&1; then
	was_running=1
	echo "ℹ️  Colima is already running, will leave it up after cleanup."
else
	was_running=0
	echo "→ Starting Colima to perform cleanup..."
	colima_cmd start
fi

export DOCKER_HOST
echo "→ Using Docker host ${DOCKER_HOST}"

echo "→ Pruning unused containers/images/networks..."
docker system prune -af

echo "→ Pruning build cache..."
docker builder prune -af

echo "→ Trimming guest disk (fstrim)..."
if ! colima_cmd ssh -- sudo fstrim -av; then
	echo "⚠️  Failed to run fstrim inside the guest; disk space may not shrink on host."
fi

if [[ "${was_running}" -eq 0 ]]; then
	echo "→ Stopping Colima profile \"${PROFILE}\""
	colima_cmd stop
else
	echo "ℹ️  Leaving Colima running."
fi
