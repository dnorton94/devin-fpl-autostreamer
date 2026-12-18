#!/usr/bin/env bash
# Start the livestream server and (unless PUBLIC=0) a Cloudflare quick tunnel that prints a public https URL.
set -euo pipefail
cd "$(dirname "$0")"
PORT="${PORT:-8080}"
export PORT
python3 stream.py &
SERVER_PID=$!
trap 'kill $SERVER_PID ${TUNNEL_PID:-} 2>/dev/null || true' EXIT INT TERM
if [[ "${PUBLIC:-1}" == "1" ]]; then
  command -v cloudflared >/dev/null || { echo "cloudflared not installed; see README" >&2; exit 1; }
  cloudflared tunnel --no-autoupdate --url "http://localhost:${PORT}" 2>&1 \
    | tee tunnel.log | grep --line-buffered -o 'https://[a-z0-9-]*\.trycloudflare\.com' \
    | while read -r url; do echo; echo "  PUBLIC STREAM: $url"; echo; done &
  TUNNEL_PID=$!
fi
wait $SERVER_PID
