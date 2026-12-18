#!/usr/bin/env bash
# Stop all autostreamer processes tracked in state/pids safely (no self-killing pkill -f).
set -euo pipefail
cd "$(dirname "$0")"

if [[ -d state/pids ]]; then
  for pidfile in state/pids/*.pid; do
    [[ -f "$pidfile" ]] || continue
    pid="$(cat "$pidfile" 2>/dev/null || true)"
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
    fi
    rm -f "$pidfile"
  done
fi
