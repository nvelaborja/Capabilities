# What both local stacks share: messages, and the keys. Sourced by deploy/compose/lakehouse.sh and deploy/k8s/cluster.sh.
#
# The lakehouse has one set of keys, in deploy/compose/.env (never committed), whichever stack runs it: the command
# line reads them there, and the two stacks serve the same ports (ADR 0057).

DEPLOY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$DEPLOY_DIR/.." && pwd)"
ENV_FILE="$DEPLOY_DIR/compose/.env"
SECRETS=(POSTGRES_PASSWORD POLARIS_ROOT_SECRET POLARIS_PIPELINE_SECRET POLARIS_READER_SECRET
         S3_POLARIS_SECRET S3_PIPELINE_SECRET S3_READER_SECRET)

title() { gum style --foreground 212 --bold "$1"; }
ok() { gum style --foreground 42 "✓ $1"; }
fail() { gum style --foreground 196 "✗ $1" >&2; exit 1; }

require() {
  for tool in "$@"; do
    command -v "$tool" >/dev/null || fail "$tool isn't installed."
  done
}

require_docker() {
  docker info >/dev/null 2>&1 || fail "Docker isn't running: start Docker Desktop (or colima start)."
}

# Each key is written once and kept: Postgres and SeaweedFS keep the first ones in their volumes.
write_env() {
  umask 077
  touch "$ENV_FILE"
  local added=0
  for name in "${SECRETS[@]}"; do
    if ! grep -q "^$name=" "$ENV_FILE"; then
      echo "$name=$(openssl rand -hex 16)" >>"$ENV_FILE"
      added=$((added + 1))
    fi
  done
  [ "$added" -eq 0 ] || ok "Wrote $added new keys to deploy/compose/.env (never committed)."
}

# The keys as shell variables, for filling in configs. They are never printed.
load_env() {
  set -a
  # shellcheck disable=SC1090  # written by write_env
  source "$ENV_FILE"
  set +a
}

# The two stacks publish the same ports on 127.0.0.1, so only one can run.
compose_running() {
  [ -n "$(docker ps -q --filter label=com.docker.compose.project=capabilities-lakehouse)" ]
}

cluster_running() {
  [ -n "$(docker ps -q --filter name=^capabilities-control-plane$)" ]
}
