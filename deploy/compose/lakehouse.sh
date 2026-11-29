#!/usr/bin/env bash
# The local lakehouse (ADR 0054): SeaweedFS, Postgres and Apache Polaris in Docker Compose.
#
#   deploy/compose/lakehouse.sh up       # write .env with fresh keys (first time only), start, set the catalog up
#   deploy/compose/lakehouse.sh status   # the services, their memory, and the catalog's tables
#   deploy/compose/lakehouse.sh spark    # also start Spark Connect (stops Trino first: on 8 GB, one engine at a time)
#   deploy/compose/lakehouse.sh trino    # also start Trino, a third engine (stops Spark first)
#   deploy/compose/lakehouse.sh sql 'select count(*) from marts.graph_nodes'   # a query in Trino
#   deploy/compose/lakehouse.sh down     # stop everything, keeping the data
#   deploy/compose/lakehouse.sh reset    # stop and delete the data (the build writes it again)
#   deploy/compose/lakehouse.sh rebuild  # M5's done-when check from nothing: reset, up, Spark, then lakehouse verify
#                                        (asks first; --yes doesn't)
#
# Needs Docker (Docker Desktop or Colima), gum, and uv.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
ENV_FILE="$HERE/.env"
SECRETS=(POSTGRES_PASSWORD POLARIS_ROOT_SECRET POLARIS_PIPELINE_SECRET POLARIS_READER_SECRET
         S3_POLARIS_SECRET S3_PIPELINE_SECRET S3_READER_SECRET)

# An array, not a function: gum spin runs a program, and a shell function isn't one.
COMPOSE=(docker compose --project-directory "$HERE" -f "$HERE/compose.yaml")

title() { gum style --foreground 212 --bold "$1"; }
ok() { gum style --foreground 42 "✓ $1"; }
fail() { gum style --foreground 196 "✗ $1" >&2; exit 1; }

require_tools() {
  for tool in docker gum uv openssl; do
    command -v "$tool" >/dev/null || fail "$tool isn't installed."
  done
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

up() {
  title "Starting the lakehouse"
  write_env
  gum spin --spinner dot --show-error --title "SeaweedFS, Postgres and Polaris…" -- "${COMPOSE[@]}" up -d --wait
  ok "Services are healthy."
  gum spin --spinner dot --title "Setting up the catalog…" --show-output -- \
    uv run --project "$ROOT" capabilities lakehouse setup
  ok "Polaris at http://127.0.0.1:8181, S3 at http://127.0.0.1:8333."
}

spark() {
  title "Starting Spark Connect"
  # On 8 GB, one engine at a time.
  "${COMPOSE[@]}" --profile trino stop trino >/dev/null 2>&1 || true
  gum spin --spinner dot --show-error --title "Spark (downloads Iceberg's jars the first time)…" -- \
    "${COMPOSE[@]}" --profile spark up -d --wait spark
  ok "Spark Connect at sc://127.0.0.1:15002."
}

trino() {
  title "Starting Trino"
  # On 8 GB, one engine at a time.
  "${COMPOSE[@]}" --profile spark stop spark >/dev/null 2>&1 || true
  gum spin --spinner dot --show-error --title "Trino…" -- "${COMPOSE[@]}" --profile trino up -d --wait trino
  ok "Trino at http://127.0.0.1:8080, catalog lake: deploy/compose/lakehouse.sh sql 'select ...'"
}

# A query in Trino's command line, inside its container.
sql() {
  "${COMPOSE[@]}" --profile trino exec -T trino trino --catalog lake --execute "$1"
}

status() {
  # Without ids, docker stats would list every container on the machine, not only the lakehouse's.
  local running
  running="$("${COMPOSE[@]}" ps -q)"
  if [ -z "$running" ]; then
    gum style "Not running: deploy/compose/lakehouse.sh up starts it."
    return 0
  fi
  title "Services"
  "${COMPOSE[@]}" ps --format 'table {{.Service}}\t{{.Status}}'
  title "Memory"
  # shellcheck disable=SC2086  # one id per word
  docker stats --no-stream --format 'table {{.Name}}\t{{.MemUsage}}' $running
  title "Catalog"
  uv run --project "$ROOT" capabilities lakehouse status
}

down() {
  title "Stopping the lakehouse"
  "${COMPOSE[@]}" --profile spark --profile trino down
  ok "Stopped. The data is kept; lakehouse.sh reset deletes it."
}

reset() {
  gum confirm "Delete the lakehouse's data (its tables, snapshots and catalog)?" || exit 0
  "${COMPOSE[@]}" --profile spark --profile trino down -v
  ok "Deleted. The next build on the lakehouse writes every table again."
}

# From an empty lakehouse to the graph built on it, checked against a local build and by both engines (ADR 0056).
rebuild() {
  # --yes skips the question, for running it from a script.
  [ "${1:-}" = "--yes" ] || gum confirm "Delete the lakehouse's data and rebuild everything from nothing?" || exit 0
  local started=$SECONDS
  "${COMPOSE[@]}" --profile spark --profile trino down -v
  up
  spark
  title "Building locally and on the lakehouse, and comparing"
  uv run --project "$ROOT" capabilities lakehouse verify --spark
  ok "Rebuilt from nothing in $((SECONDS - started)) s."
}

main() {
  require_tools
  case "${1:-}" in
    up) up ;;
    spark) spark ;;
    trino) trino ;;
    sql) sql "${2:?a query, in quotes}" ;;
    status) status ;;
    down) down ;;
    reset) reset ;;
    rebuild) rebuild "${2:-}" ;;
    *) gum style "Usage: lakehouse.sh up | spark | trino | sql '<query>' | status | down | reset | rebuild"; exit 2 ;;
  esac
}

main "$@"
