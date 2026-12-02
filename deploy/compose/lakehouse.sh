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
# shellcheck source=../lib.sh
source "$HERE/../lib.sh"

# An array, not a function: gum spin runs a program, and a shell function isn't one.
COMPOSE=(docker compose --project-directory "$HERE" -f "$HERE/compose.yaml")

require_tools() {
  require docker gum uv openssl
  require_docker
}

up() {
  title "Starting the lakehouse"
  if cluster_running; then
    fail "The Kubernetes cluster is running on the same ports: deploy/k8s/cluster.sh down first."
  fi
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
