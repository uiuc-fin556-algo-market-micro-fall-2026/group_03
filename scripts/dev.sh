#!/usr/bin/env bash
# Run the dev container from a terminal, without VS Code. Same settings as .devcontainer/devcontainer.json.
#
#   scripts/dev.sh up        build (first time) and start the container; firewall turns on automatically
#   scripts/dev.sh shell     open a shell inside it (start it first if needed)
#   scripts/dev.sh status    is it running, and is the firewall on?
#   scripts/dev.sh stop      stop it (your files, Claude login and installed packages are kept)
#   scripts/dev.sh rebuild   rebuild the image and recreate the container (Claude login is kept)
#
# Security: the container's own start command runs the firewall, so it is firewalled on EVERY start
# (including after a reboot), before anything else runs. If the firewall fails, it fails closed (no network).
# The Claude login lives in a Docker volume on this machine (fin556-claude-config), never in the repo.
# Never add ANTHROPIC_API_KEY or other secrets here; they go in .env (see SETUP.md).
set -euo pipefail

NAME=fin556-dev
IMAGE=fin556-dev
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Same build args as devcontainer.json.
build() {
  echo "Building image $IMAGE (first time takes several minutes)..."
  docker build \
    --build-arg TZ=UTC \
    --build-arg CLAUDE_CODE_VERSION=latest \
    --build-arg GIT_DELTA_VERSION=0.18.2 \
    --build-arg ZSH_IN_DOCKER_VERSION=1.2.0 \
    --build-arg GITLEAKS_VERSION=8.30.1 \
    -t "$IMAGE" "$REPO_ROOT/.devcontainer"
}

exists()  { docker container inspect "$NAME" >/dev/null 2>&1; }
running() { [ "$(docker container inspect -f '{{.State.Running}}' "$NAME" 2>/dev/null)" = "true" ]; }

# Wait until this start's firewall run has finished. /run/harness is a tmpfs, emptied on every start,
# so an old result can never be mistaken for the current one.
wait_for_firewall() {
  echo -n "Waiting for the firewall"
  for _ in $(seq 1 120); do
    if docker exec "$NAME" test -f /run/harness/firewall.done 2>/dev/null; then
      echo
      if [ "$(docker exec "$NAME" cat /run/harness/firewall.done)" = "0" ]; then
        docker exec "$NAME" grep "verification passed" /run/harness/firewall.log
        echo "Firewall ON."
        return 0
      fi
      docker exec "$NAME" tail -5 /run/harness/firewall.log >&2
      echo "Firewall setup FAILED. The container has NO outbound network (it fails closed)." >&2
      echo "Check your internet connection, then run: scripts/dev.sh stop && scripts/dev.sh up" >&2
      return 1
    fi
    echo -n "."
    sleep 2
  done
  echo; echo "Timed out waiting for the firewall. Run: scripts/dev.sh status" >&2
  return 1
}

create() {
  docker image inspect "$IMAGE" >/dev/null 2>&1 || build
  echo "Creating container $NAME..."
  # Capabilities, volumes and env match devcontainer.json. /run/harness (tmpfs) holds this start's firewall result.
  # Port 8000 (the phase 5 web app) is published on 127.0.0.1 only: reachable from this computer, never the network.
  docker run -d --name "$NAME" --hostname "$NAME" \
    --cap-add=NET_ADMIN --cap-add=NET_RAW \
    -p 127.0.0.1:8000:8000 \
    --tmpfs /run/harness:uid=1000,gid=1000 \
    -v "$REPO_ROOT":/workspace \
    -v fin556-claude-config:/home/node/.claude \
    -v fin556-bashhistory:/commandhistory \
    -v fin556-uv-cache:/home/node/.cache/uv \
    -e CLAUDE_CONFIG_DIR=/home/node/.claude \
    -e NODE_OPTIONS=--max-old-space-size=4096 \
    -e POWERLEVEL9K_DISABLE_GITSTATUS=true \
    -w /workspace "$IMAGE" \
    bash -c 'sudo /usr/local/bin/init-firewall.sh > /run/harness/firewall.log 2>&1; echo $? > /run/harness/firewall.done; exec sleep infinity' \
    >/dev/null
  wait_for_firewall
  # postCreateCommand equivalent. Your git name/email are copied from this machine so commits made inside
  # the container are yours.
  local gname gemail
  gname="$(git -C "$REPO_ROOT" config user.name || true)"
  gemail="$(git -C "$REPO_ROOT" config user.email || true)"
  docker exec -e GNAME="$gname" -e GEMAIL="$gemail" "$NAME" bash -lc '
    git config --global --add safe.directory /workspace
    [ -n "$GNAME" ] && git config --global user.name "$GNAME"
    [ -n "$GEMAIL" ] && git config --global user.email "$GEMAIL"
    echo "Installing Python dependencies (make install)..."
    if out=$(make install 2>&1); then echo "make install ok"; else echo "$out"; echo "make install FAILED" >&2; exit 1; fi'
}

up() {
  if running; then
    echo "$NAME is already running."
  elif exists; then
    echo "Starting $NAME..."
    docker start "$NAME" >/dev/null
    wait_for_firewall
  else
    create
  fi
  echo "Open a shell with: scripts/dev.sh shell"
}

case "${1:-}" in
  up)      up ;;
  shell)   running || up; docker exec -it "$NAME" zsh ;;
  status)
    if ! exists; then echo "$NAME does not exist. Run: scripts/dev.sh up"; exit 0; fi
    if ! running; then echo "$NAME is stopped. Run: scripts/dev.sh up"; exit 0; fi
    echo "$NAME is running."
    docker exec "$NAME" bash -c 'grep -E "ERROR|verification" /run/harness/firewall.log 2>/dev/null || echo "firewall: no result yet"'
    ;;
  stop)    docker stop -t 2 "$NAME" >/dev/null && echo "$NAME stopped." ;;
  rebuild)
    build
    docker rm -f "$NAME" >/dev/null 2>&1 || true
    create
    ;;
  *)
    sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'
    exit 1
    ;;
esac
