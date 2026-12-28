# Sourced by the launch scripts; works with set -euo pipefail.
#
# replace_container NAME IMAGE [docker run options...]
# Replaces container NAME, and puts the old one back if the new one does not become healthy.

_wait_healthy() {
  local name="$1" deadline=$((SECONDS + ${STARTUP_TIMEOUT:-300})) state
  while ((SECONDS < deadline)); do
    # "unhealthy" is not final: a slow first start can outlast Docker's health retries.
    state=$(docker inspect -f '{{.RestartCount}} {{.State.Status}} {{.State.Health.Status}}' "$name") || return 1
    case "$state" in
      "0 running healthy") return 0 ;;
      "0 running "*) sleep 2 ;;
      *) echo "❌ $name crashed during startup ($state)" >&2; return 1 ;;
    esac
  done
  echo "❌ $name was not healthy after ${STARTUP_TIMEOUT:-300}s (set STARTUP_TIMEOUT to wait longer)" >&2
  return 1
}

_restore_container() {
  local name="$1" old="$2" was_running="$3"
  if docker container inspect "$old" >/dev/null 2>&1; then
    docker rm -f "$name" >/dev/null 2>&1
    docker rename "$old" "$name" || { echo "❌ Restore failed. Old container is kept as $old" >&2; return 1; }
  fi
  if [ "$was_running" = true ]; then
    docker start "$name" >/dev/null || { echo "❌ Could not restart the old $name" >&2; return 1; }
  fi
  echo "↩️  Restored the previous $name container" >&2
}

replace_container() {
  local name="$1" image="$2" old="$1-previous" was_running
  shift 2

  if ! docker pull "$image"; then
    docker image inspect "$image" >/dev/null 2>&1 || { echo "❌ Image $image is unavailable" >&2; return 1; }
    echo "⚠️  Pull failed, using the local copy of $image" >&2
  fi

  # A leftover backup means an earlier run was killed before it could finish.
  if docker container inspect "$old" >/dev/null 2>&1; then
    if docker container inspect "$name" >/dev/null 2>&1; then
      echo "❌ Both $name and $old exist. Remove the one you do not want, then re-run." >&2
      return 1
    fi
    docker rename "$old" "$name" || return 1
  fi

  if ! docker container inspect "$name" >/dev/null 2>&1; then
    docker run -d --name "$name" "$@" "$image" || return 1
    _wait_healthy "$name" || { docker logs --tail 50 "$name" >&2; return 1; }
    return 0
  fi

  was_running=$(docker inspect -f '{{.State.Running}}' "$name") || return 1
  trap '_restore_container "$name" "$old" "$was_running" || true; exit 130' INT TERM HUP
  if docker stop "$name" >/dev/null && docker rename "$name" "$old" &&
    docker run -d --name "$name" "$@" "$image" && _wait_healthy "$name"; then
    trap - INT TERM HUP
    docker rm "$old" >/dev/null
    return
  fi
  docker logs --tail 50 "$name" >&2 || true
  _restore_container "$name" "$old" "$was_running" || true
  trap - INT TERM HUP
  return 1
}
