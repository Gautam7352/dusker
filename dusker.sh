#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
CMD="${1:-help}"

case "$CMD" in
  setup)
    (cd "$ROOT/agent" && uv sync --python 3.12 --extra dev)
    ;;
  build-daemon)
    (cd "$ROOT/daemon" && go build -o bin/duskerd ./cmd/duskerd)
    ;;
  test)
    (cd "$ROOT/agent" && uv run pytest ../tests -v)
    ;;
  init-vault)
    (cd "$ROOT/agent" && uv run dusker --config ../config.yaml init-vault)
    ;;
  collect)
    (cd "$ROOT/agent" && uv run dusker --config ../config.yaml collect)
    ;;
  status)
    (cd "$ROOT/agent" && uv run dusker --config ../config.yaml status)
    ;;
  dashboard)
    (cd "$ROOT/agent" && uv run dusker --config ../config.yaml dashboard --host 127.0.0.1 --port 7860)
    ;;
  restart)
    bash "$ROOT/scripts/restart.sh"
    ;;
  stop)
    bash "$ROOT/scripts/restart.sh" --stop
    ;;
  *)
    echo "Usage: ./dusker.sh <setup|build-daemon|init-vault|test|collect|status|dashboard|restart|stop>"
    exit 1
    ;;
esac
