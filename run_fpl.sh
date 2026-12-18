#!/usr/bin/env bash
# Launch the Devin FPL autostreamer on Linux.
# Local-only by default; pass --go-live to prepare Restream/Twitch and push RTMP.
set -euo pipefail
cd "$(dirname "$0")"

GO_LIVE=0
TITLE="${STREAM_TITLE:-AI manages my FPL team LIVE | Team news, transfers & picks}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --go-live) GO_LIVE=1; shift ;;
    --title) TITLE="$2"; shift 2 ;;
    *) echo "Usage: $0 [--go-live] [--title \"...\"]" >&2; exit 2 ;;
  esac
done

export STREAM_TITLE="$TITLE"
export AUTO_NARRATE="${AUTO_NARRATE:-0}"
export PORT="${PORT:-8080}"
export RTMP_URL="${RTMP_URL:-}"

mkdir -p state/pids

if [[ "$GO_LIVE" == "1" ]]; then
  RTMP_URL="$(python3 restream.py prepare --title "$TITLE")"
  export RTMP_URL
  if [[ -n "${TWITCH_ACCESS_TOKEN:-}" && -n "${TWITCH_CLIENT_ID:-}" ]]; then
    python3 twitch.py "$TITLE" || echo "[warn] Twitch category update failed; continuing" >&2
  fi
fi

python3 stream.py > state/stream.log 2>&1 &
echo $! > state/pids/stream.pid

if [[ -n "${TWITCH_CHANNEL:-}" ]]; then
  python3 twitch_chat.py "$TWITCH_CHANNEL" > state/chat.log 2>&1 &
  echo $! > state/pids/chat.pid
fi

cleanup() {
  ./stop.sh || true
}
trap cleanup EXIT INT TERM

sleep 3
python3 fpl_engine.py
