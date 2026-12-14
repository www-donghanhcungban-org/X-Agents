#!/usr/bin/env bash
# Start inside tmux on a dedicated single-user Linux VPS.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
export OCI_DATA_DIR="${OCI_DATA_DIR:-$PWD/data}"
export DASHBOARD_BIND=127.0.0.1 DASHBOARD_PORT=8080
export LOCAL_AI="${LOCAL_AI:-loopback}"
mkdir -p "$OCI_DATA_DIR"
if [[ ! -s "$HOME/.vnc/passwd" ]]; then
  mkdir -p "$HOME/.vnc"
  x11vnc -storepasswd
fi
exec xvfb-run -a -s "-screen 0 1366x900x24 -nolisten tcp" bash -ec '
  openbox &
  x11vnc -display "$DISPLAY" -localhost -listen 127.0.0.1 -rfbport 5900 -no6 -rfbauth "$HOME/.vnc/passwd" -forever -noshm &
  viewer=$!
  trap "kill $viewer 2>/dev/null || true" EXIT
  sleep 1
  kill -0 "$viewer"
  python -u dashboard.py
'
