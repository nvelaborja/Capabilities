#!/usr/bin/env bash
# The platform on a local Kubernetes cluster (ADR 0057): kind, with the lakehouse from official Helm charts.
#
#   deploy/k8s/cluster.sh up       # the cluster, the keys (first time only), every release, then the catalog set up
#   deploy/k8s/cluster.sh status   # nodes, pods, memory, and the catalog's tables
#   deploy/k8s/cluster.sh spark    # also run Spark Connect (it starts with no replicas)
#   deploy/k8s/cluster.sh down     # stop the cluster's nodes, keeping the data
#   deploy/k8s/cluster.sh reset    # delete the cluster and its data (asks first)
#   deploy/k8s/cluster.sh rebuild  # from no cluster to M6a's check: reset, up, Spark, then lakehouse verify
#                                  (asks first; --yes doesn't)
#
# Needs Docker (Docker Desktop), kind, kubectl, helm, gum, uv and envsubst. Its ports are the Compose stack's, so the
# two can't run at once: deploy/compose/lakehouse.sh down first.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../lib.sh
source "$HERE/../lib.sh"

CLUSTER=capabilities
CONTEXT=kind-$CLUSTER
NAMESPACE=lakehouse
REGISTRY=kind-registry
REGISTRY_PORT=5001

# Each release: Helm repository name, its URL, chart, pinned version, namespace, release (and values/<release>.yaml).
CHARTS=(
  "cnpg|https://cloudnative-pg.github.io/charts|cloudnative-pg|0.29.2|cnpg-system|cloudnative-pg"
  "seaweedfs|https://seaweedfs.github.io/seaweedfs/helm|seaweedfs|4.56.0|$NAMESPACE|seaweedfs"
  "polaris|https://downloads.apache.org/polaris/helm-chart|polaris|1.9.1|$NAMESPACE|polaris"
)

KUBECTL=(kubectl --context "$CONTEXT")
HELM=(helm --kube-context "$CONTEXT")

require_tools() {
  require docker kind kubectl helm gum uv openssl envsubst
  require_docker
}

cluster_exists() {
  kind get clusters 2>/dev/null | grep -qx "$CLUSTER"
}

# ------------------------------------------------------------------------------------------------ the cluster

create_cluster() {
  if compose_running; then
    fail "The Compose lakehouse is running on the same ports: deploy/compose/lakehouse.sh down first."
  fi
  if cluster_running; then
    ok "Cluster $CLUSTER is running."
  elif cluster_exists; then
    # Stopped by `down`: its nodes are containers, started again with their data.
    docker start $(kind get nodes --name "$CLUSTER") >/dev/null
    ok "Cluster $CLUSTER started again."
  else
    gum spin --spinner dot --show-error --title "Creating the cluster (one control plane, two workers)…" -- \
      kind create cluster --quiet --config "$HERE/kind.yaml" --wait 120s
    ok "Cluster $CLUSTER created."
  fi
  wait_for_api
  start_registry
  wait_for_nodes
}

# A cluster started again takes a few seconds before its API server answers.
wait_for_api() {
  local tries=0
  until "${KUBECTL[@]}" get --raw /readyz >/dev/null 2>&1; do
    tries=$((tries + 1))
    [ "$tries" -lt 90 ] || fail "The cluster's API server didn't answer within three minutes."
    sleep 2
  done
}

# A registry for the images we build (6b), as kind's docs describe: the nodes reach it as kind-registry:5000, and
# this machine as localhost:5001.
start_registry() {
  if [ "$(docker inspect -f '{{.State.Running}}' "$REGISTRY" 2>/dev/null || true)" != true ]; then
    docker rm -f "$REGISTRY" >/dev/null 2>&1 || true
    docker run -d --restart=always -p "127.0.0.1:$REGISTRY_PORT:5000" --network bridge --name "$REGISTRY" \
      registry:3.0.0 >/dev/null 2>&1
  fi
  if [ "$(docker inspect -f '{{json .NetworkSettings.Networks.kind}}' "$REGISTRY")" = null ]; then
    docker network connect kind "$REGISTRY"
  fi
  local node dir="/etc/containerd/certs.d/localhost:$REGISTRY_PORT"
  for node in $(kind get nodes --name "$CLUSTER"); do
    docker exec "$node" mkdir -p "$dir"
    printf '[host."http://%s:5000"]\n' "$REGISTRY" | docker exec -i "$node" cp /dev/stdin "$dir/hosts.toml"
  done
  "${KUBECTL[@]}" apply -f - >/dev/null <<EOF
apiVersion: v1
kind: ConfigMap
metadata:
  name: local-registry-hosting
  namespace: kube-public
data:
  localRegistryHosting.v1: |
    host: "localhost:$REGISTRY_PORT"
    help: "https://kind.sigs.k8s.io/docs/user/local-registry/"
EOF
  ok "Image registry at localhost:$REGISTRY_PORT."
}

wait_for_nodes() {
  gum spin --spinner dot --show-error --title "Waiting for the nodes…" -- \
    "${KUBECTL[@]}" wait --for=condition=Ready nodes --all --timeout=180s
}

# ------------------------------------------------------------------------------------------------ keys

# One Secret from files given as key=path pairs. The values go through files, never the command line (where `ps`
# would show them), and kubectl prints only the Secret's name.
apply_secret() {
  local name=$1
  shift
  local args=()
  for pair in "$@"; do args+=(--from-file="$pair"); done
  "${KUBECTL[@]}" -n "$NAMESPACE" create secret generic "$name" "${args[@]}" --dry-run=client -o yaml |
    "${KUBECTL[@]}" apply -f - >/dev/null
}

apply_secrets() {
  write_env
  load_env
  "${KUBECTL[@]}" create namespace "$NAMESPACE" --dry-run=client -o yaml | "${KUBECTL[@]}" apply -f - >/dev/null
  local jdbc="jdbc:postgresql://postgres-rw:5432/polaris"
  # CloudNativePG's owner secret is of type basic-auth: username and password.
  apply_secret postgres-polaris username=<(printf polaris) password=<(printf '%s' "$POSTGRES_PASSWORD")
  apply_secret polaris-db username=<(printf polaris) password=<(printf '%s' "$POSTGRES_PASSWORD") \
    jdbcUrl=<(printf '%s' "$jdbc")
  apply_secret polaris-root secret=<(printf '%s' "$POLARIS_ROOT_SECRET")
  apply_secret polaris-s3 accessKeyId=<(printf polaris) secretAccessKey=<(printf '%s' "$S3_POLARIS_SECRET")
  apply_secret seaweedfs-s3-config seaweedfs_s3_config=<(
    envsubst '$S3_POLARIS_SECRET $S3_PIPELINE_SECRET $S3_READER_SECRET' <"$HERE/config/s3-identities.json")
  apply_secret spark-s3 secretAccessKey=<(printf '%s' "$S3_PIPELINE_SECRET")
  apply_secret spark-defaults spark-defaults.conf=<(
    envsubst '$POLARIS_PIPELINE_SECRET' <"$HERE/config/spark-defaults.conf")
  ok "Keys stored as Secrets in namespace $NAMESPACE."
}

# ------------------------------------------------------------------------------------------------ releases

# helm upgrade --install for one entry of CHARTS, waiting until its pods are ready.
install_chart() {
  local repo url chart version namespace release
  IFS='|' read -r repo url chart version namespace release <<<"$1"
  helm repo add "$repo" "$url" --force-update >/dev/null
  gum spin --spinner dot --show-error --title "$release ${version}…" -- \
    "${HELM[@]}" upgrade --install "$release" "$repo/$chart" --version "$version" --namespace "$namespace" \
    --create-namespace --values "$HERE/values/$release.yaml" --wait --timeout 10m
  ok "$release $version."
}

install_postgres() {
  install_chart "${CHARTS[0]}"
  # The operator's webhook must answer before it accepts a Cluster.
  "${KUBECTL[@]}" -n cnpg-system rollout status deployment/cloudnative-pg --timeout=180s >/dev/null
  "${KUBECTL[@]}" apply -f "$HERE/manifests/postgres.yaml" >/dev/null
  gum spin --spinner dot --show-error --title "Postgres (CloudNativePG)…" -- \
    "${KUBECTL[@]}" -n "$NAMESPACE" wait --for=condition=Ready cluster/postgres --timeout=600s
  ok "Postgres."
}

install_seaweedfs() {
  install_chart "${CHARTS[1]}"
  "${KUBECTL[@]}" apply -f "$HERE/manifests/seaweedfs-s3.yaml" >/dev/null
}

install_polaris() {
  # The bootstrap is a Job, and a finished Job can't be changed: run a new one each time.
  "${KUBECTL[@]}" -n "$NAMESPACE" delete job polaris-bootstrap --ignore-not-found >/dev/null
  "${KUBECTL[@]}" apply -f "$HERE/manifests/polaris-bootstrap.yaml" >/dev/null
  gum spin --spinner dot --show-error --title "Bootstrapping Polaris's realm…" -- \
    "${KUBECTL[@]}" -n "$NAMESPACE" wait --for=condition=Complete job/polaris-bootstrap --timeout=300s
  install_chart "${CHARTS[2]}"
}

install_spark() {
  # Applied with no replicas; `spark` scales it up. Applying again keeps the replicas Kubernetes has.
  if ! "${KUBECTL[@]}" -n "$NAMESPACE" get deployment spark >/dev/null 2>&1; then
    "${KUBECTL[@]}" apply -f "$HERE/manifests/spark.yaml" >/dev/null
  else
    local replicas
    replicas="$("${KUBECTL[@]}" -n "$NAMESPACE" get deployment spark -o jsonpath='{.spec.replicas}')"
    "${KUBECTL[@]}" apply -f "$HERE/manifests/spark.yaml" >/dev/null
    "${KUBECTL[@]}" -n "$NAMESPACE" scale deployment spark --replicas="$replicas" >/dev/null
  fi
}

# ------------------------------------------------------------------------------------------------ commands

up() {
  title "Starting the platform on Kubernetes"
  create_cluster
  apply_secrets
  install_postgres
  install_seaweedfs
  install_polaris
  install_spark
  gum spin --spinner dot --title "Setting up the catalog…" --show-output -- \
    uv run --project "$ROOT" capabilities lakehouse setup
  ok "Polaris at http://127.0.0.1:8181, S3 at http://127.0.0.1:8333 (kubectl context $CONTEXT)."
}

spark() {
  title "Starting Spark Connect"
  "${KUBECTL[@]}" -n "$NAMESPACE" scale deployment spark --replicas=1 >/dev/null
  gum spin --spinner dot --show-error --title "Spark (downloads Iceberg's jars the first time)…" -- \
    "${KUBECTL[@]}" -n "$NAMESPACE" rollout status deployment/spark --timeout=600s
  ok "Spark Connect at sc://127.0.0.1:15002."
}

status() {
  if ! cluster_running; then
    gum style "Not running: deploy/k8s/cluster.sh up starts it."
    return 0
  fi
  title "Nodes"
  "${KUBECTL[@]}" get nodes
  title "Pods"
  "${KUBECTL[@]}" get pods -n "$NAMESPACE" -o wide
  title "Memory"
  # shellcheck disable=SC2046  # one name per word
  docker stats --no-stream --format 'table {{.Name}}\t{{.MemUsage}}' $(kind get nodes --name "$CLUSTER")
  title "Catalog"
  uv run --project "$ROOT" capabilities lakehouse status
}

down() {
  title "Stopping the cluster"
  # shellcheck disable=SC2046  # one name per word
  docker stop $(kind get nodes --name "$CLUSTER") >/dev/null
  ok "Stopped. The data is kept; cluster.sh up starts it again, and reset deletes it."
}

delete_cluster() {
  kind delete cluster --name "$CLUSTER" >/dev/null 2>&1 || true
}

reset() {
  gum confirm "Delete the cluster and the lakehouse's data in it?" || exit 0
  delete_cluster
  ok "Deleted. cluster.sh up creates it again."
}

# From no cluster to the lakehouse on it, checked against a local build and by both engines (M6a's done-when).
rebuild() {
  # --yes skips the question, for running it from a script.
  [ "${1:-}" = "--yes" ] || gum confirm "Delete the cluster and rebuild everything from nothing?" || exit 0
  local started=$SECONDS
  delete_cluster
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
    status) status ;;
    down) down ;;
    reset) reset ;;
    rebuild) rebuild "${2:-}" ;;
    *) gum style "Usage: cluster.sh up | spark | status | down | reset | rebuild [--yes]"; exit 2 ;;
  esac
}

main "$@"
