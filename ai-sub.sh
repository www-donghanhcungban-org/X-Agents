#!/usr/bin/env bash
# Use a distinct rootless Podman home for each official CLI.
set -euo pipefail
provider=${1:-}
action=${2:-}
case "$provider" in
  codex|agy|grok) ;;
  *) echo 'Choose codex, agy or grok' >&2; exit 2 ;;
esac
if [[ $EUID == 0 ]]; then echo 'Run as a non-root user' >&2; exit 2; fi
image=docker.io/library/node:22-bookworm
volume="xagents-$provider"
opts=(--rm -i --user node --cap-drop=all --security-opt=no-new-privileges
      --workdir /tmp --http-proxy=false -v "$volume:/home/node:U"
      -e HOME=/home/node -e PATH=/home/node/.local/bin:/home/node/.grok/bin:/usr/local/bin:/usr/bin:/bin)
case "$action" in
  setup)
    podman pull "$image"
    podman run "${opts[@]}" "$image" bash -euo pipefail -c '
      case "$1" in
        codex) npm install --prefix "$HOME/.local" -g @openai/codex ;;
        agy) curl -fsSL https://antigravity.google/cli/install.sh | bash ;;
        grok) curl -fsSL https://x.ai/cli/unified/install.sh | bash ;;
      esac
      command -v "$1"
    ' setup "$provider"
    ;;
  login)
    case "$provider" in
      codex) args=(codex login --device-auth) ;;
      agy) args=(agy login --no-browser) ;;
      grok) args=(grok login --device-auth) ;;
    esac
    exec podman run "${opts[@]}" --pull=never -t "$image" "${args[@]}"
    ;;
  ask)
    podman volume exists "$volume"
    exec podman run "${opts[@]}" --pull=never --timeout=110 --memory=1g --pids-limit=128 \
      --read-only --tmpfs /tmp:rw,size=96m "$image" bash -eu -c '
      case "$1" in
        codex) exec codex exec --ephemeral --skip-git-repo-check --sandbox read-only \
                 --ignore-user-config --ignore-rules -c forced_login_method=chatgpt - ;;
        agy) exec agy --disable-slash-commands --settings "{\"toolPermission\":\"strict\"}" \
                --print-timeout 95s -p "$(cat)" ;;
        grok) exec grok --no-auto-update -p "$(cat)" ;;
      esac
    ' ask "$provider"
    ;;
  *) echo 'Choose setup, login or ask' >&2; exit 2 ;;
esac
