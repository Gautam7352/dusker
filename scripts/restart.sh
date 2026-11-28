#!/usr/bin/env bash
# Stop, recompile, and restart both Dusker backend (Go daemon + Python agent) and frontend (Web Dashboard).
# Usage:
#   ./scripts/restart.sh           # Stop, rebuild, and restart both
#   ./scripts/restart.sh --no-build
#   ./scripts/restart.sh --stop
set -euo pipefail

NO_BUILD=0
STOP_ONLY=0
HOST="${DUSKER_DASHBOARD_HOST:-127.0.0.1}"
PORT="${DUSKER_DASHBOARD_PORT:-7860}"

for arg in "$@"; do
  case "$arg" in
    --no-build) NO_BUILD=1 ;;
    --stop) STOP_ONLY=1 ;;
  esac
done

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LOG_DIR="$REPO_ROOT/logs"
mkdir -p "$LOG_DIR"

echo "[1/4] Stopping running Dusker services..."
pkill -f "daemon/bin/duskerd" >/dev/null 2>&1 || true
pkill -f "dusker.*dashboard" >/dev/null 2>&1 || true
sleep 0.6

if [[ "$STOP_ONLY" -eq 1 ]]; then
  echo "Dusker daemon and dashboard stopped."
  exit 0
fi

if [[ "$NO_BUILD" -eq 0 ]]; then
  echo "[2/4] Recompiling Go daemon & syncing Python environment..."
  (cd "$REPO_ROOT/daemon" && go build -o bin/duskerd ./cmd/duskerd)
  (cd "$REPO_ROOT/agent" && uv sync --python 3.12 --extra dev)
else
  echo "[2/4] Skipping build (--no-build)."
fi

echo "[3/4] Starting Go daemon (duskerd) & Web Dashboard (http://${HOST}:${PORT})..."
nohup "$REPO_ROOT/daemon/bin/duskerd" \
  -config "$REPO_ROOT/config.yaml" \
  -agent-dir "$REPO_ROOT/agent" \
  >"$LOG_DIR/duskerd.log" 2>&1 &
DAEMON_PID=$!

nohup "$REPO_ROOT/agent/.venv/bin/python" -m dusker.cli \
  --config "$REPO_ROOT/config.yaml" dashboard --host "$HOST" --port "$PORT" \
  >"$LOG_DIR/dashboard.log" 2>&1 &
DASH_PID=$!

echo "[4/4] Verifying live health..."
for _ in $(seq 1 15); do
  sleep 0.4
  if curl -fsS "http://${HOST}:${PORT}/api/health" >/dev/null 2>&1; then
    echo "READY: duskerd (PID $DAEMON_PID) & dashboard (PID $DASH_PID) running at http://${HOST}:${PORT}"
    exit 0
  fi
done

echo "Started (daemon PID $DAEMON_PID, dashboard PID $DASH_PID), check logs in $LOG_DIR"
