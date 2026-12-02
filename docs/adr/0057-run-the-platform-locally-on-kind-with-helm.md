# 0057. Run the platform locally on Kubernetes, in kind, with official Helm charts

- **Status:** Proposed
- **Date:** 2026-12-02

## Context

The platform plan's M6 moves the platform onto a local Kubernetes cluster. It is done when one script brings the whole platform up from nothing, and a Dagster run completes in the cluster. [0033](0033-build-a-python-data-platform-around-the-graph.md) put Kubernetes after Compose, under the same logic: the dbt models and Dagster assets should move mostly unchanged. M6 comes in slices. The first, 6a, is the cluster and the lakehouse on it; 6b adds Dagster and the app.

Constraints:

- The Compose stack stays the light path ([0054](0054-run-a-local-lakehouse-on-seaweedfs-polaris-and-postgres-in-docker-compose.md)). The build, the tests and the app never need either stack, and tests never touch a cluster.
- Keys never leave this machine, are never committed, and never appear on a command line or in a log. Every port binds to 127.0.0.1.
- Agents run through the user's own Claude Code login, which is in this Mac's keychain ([0048](0048-run-agents-through-claude-code-on-a-claude-subscription.md)), so they can't run in a pod.
- The machine is now a Mac Studio with 96 GB of memory. Docker Desktop 4.101 has 24 CPUs and 31 GiB, and its own Kubernetes is off.

What was available (checked 2026-12-02):

- **Local clusters:**
  - **kind 0.33.0** (Apache-2.0), Kubernetes' own project, runs each node as a Docker container. It reads a cluster config file, supports several nodes, and its default node image is Kubernetes 1.37.0.
  - **k3d 5.9.0** (MIT) runs k3s in Docker, with a registry and a load balancer built in.
  - **Docker Desktop's Kubernetes** can use kind underneath, but it is created from Docker Desktop's settings, not by a script.
  - **OrbStack** would replace Docker Desktop. It is free for personal use only, and its built-in Kubernetes is single-node.
- **Official Helm charts, all Apache-2.0:**
  - Polaris 1.9.1, from `downloads.apache.org`. It is in memory by default, and runs on Postgres through a Secret holding `username`, `password` and `jdbcUrl`. It has no bootstrap step.
  - SeaweedFS 4.56.0: master, volume and filer as separate StatefulSets, with S3 served by the filer.
  - CloudNativePG 0.29.2, whose operator is 1.30.2.
  - Dagster 1.13.31, the version the pipeline uses.
- **Bitnami's versioned images** stopped being free and updated in August 2025. Dagster's chart still bundles a Bitnami Postgres subchart.
- **ingress-nginx** was retired in March 2026, with no more releases or security fixes. Gateway API is its successor.

## Decision

**The local cluster is kind** (`deploy/k8s/kind.yaml`), running on Docker Desktop's engine.

- It has one control plane and two workers, so pods are really scheduled across nodes.
- Kubernetes 1.37.0 is pinned by the node image's digest.
- Volumes use kind's `standard` StorageClass (local-path). A volume stays on the node its pod first ran on, which is fine on one machine.
- A local image registry (`registry:3.0.0`, at `localhost:5001`) is set up as kind's docs describe, for the images 6b builds.

**Services come from their official charts, with our values in git** (`deploy/k8s/values/`), every chart and image pinned:

- **Postgres runs through the CloudNativePG operator**: its chart, then a `Cluster` resource (`manifests/postgres.yaml`).
  - It has one instance, of Postgres 17.10, the same as Compose's.
  - It creates the database `polaris`, owned by `polaris`, and `polaris_schema`.
- **SeaweedFS's chart** runs the master, a volume server and the filer with S3, with the three S3 identities from a Secret. A Service named `seaweedfs` (`manifests/seaweedfs-s3.yaml`) gives S3 the address every client already uses, `seaweedfs:8333`.
- **Polaris's chart** runs on that Postgres. Polaris's own S3 key reaches it as `AWS_*` variables, as in Compose. Its realm is bootstrapped by a Job of the admin tool, run before the chart is installed, which does nothing if the realm exists.
- **Spark Connect** is the same image, packages and settings as Compose's, as a Deployment with a volume for Iceberg's jars (`manifests/spark.yaml`). It starts with no replicas, and `cluster.sh spark` scales it up.

**The same ports as Compose, bound to 127.0.0.1**, through NodePorts mapped by kind: Polaris 8181, S3 8333, Spark Connect 15002 and Spark's UI 4040.

- So `capabilities lakehouse …`, PyIceberg, DuckDB and Spark's client work against either stack unchanged.
- The two stacks can't run at once, and each script refuses to start while the other is running.
- The mappings that later slices use are reserved now, since kind sets them only when it creates the cluster: Trino 8080, Dagster 3300 and the app 8800. Dagster and the app don't use 3000 and 8000, where `dg dev` and `capabilities serve` run on this machine.

**One set of keys for the local lakehouse**, in `deploy/compose/.env`, whichever stack runs it.

- `deploy/lib.sh`, which both scripts source, writes them once with `openssl rand`.
- `cluster.sh` stores them as Secrets. It passes values to kubectl through files, never arguments, and renders SeaweedFS's identities and Spark's settings from templates in `deploy/k8s/config/`.

**`deploy/k8s/cluster.sh`** (gum) has six commands:

- `up` creates or restarts the cluster, starts the registry, stores the keys, installs each release and waits for it, then runs `capabilities lakehouse setup`;
- `spark`;
- `status`;
- `down` stops the nodes and keeps the data;
- `reset` deletes the cluster;
- `rebuild [--yes]` goes from no cluster to `capabilities lakehouse verify --spark`.

Releases are installed with `helm upgrade --install`. A later slice may hand that to Argo CD.

## Consequences

- **Rebuilt from nothing on 2026-12-02:** no cluster, then `cluster.sh rebuild --yes`, in 240 s.
  - That is the cluster, three charts, the bootstrap, the catalog and Spark, with the local and lakehouse builds compared.
  - The nine marts were the same as the local build's, and the catalog, DuckDB and Spark agreed on all 50 tables.
  - The Compose stack's rebuild takes 101 s on the same machine. The difference is kind creating nodes and each node pulling its images.
- **Memory after the check:** about 3.8 GB across the three nodes, Spark included.
- **No key appeared** in any pod's log, any pod's or Secret's description, the operator's log or the cluster's events (1.8 MB checked).
- **`down` and `up` keep the data**, and switching between the stacks keeps each one's data. Compose's is in its Docker volumes, and the cluster's is in its nodes' volumes.
- **Two Polaris catalogs can't share files:** the two stacks hold separate data under the same keys, so a build on one isn't on the other.
- **Things found while building it:**
  - Polaris's chart has a `storage.secret` for its S3 key, which sets `polaris.storage.aws.*`. Polaris's metadata writes to SeaweedFS didn't use it: the AWS SDK's default chain found no credentials. `AWS_*` variables, as in Compose, work.
  - Polaris's chart adds a LoadBalancer Service by default, which kind can't give an address to. Our values remove it.
  - A cluster started again needs a few seconds before its API server answers, so `up` waits for `/readyz`.
  - Polaris chart 1.9.1 still runs Polaris 1.9.0 by default.
- **Agents stay on the Mac.** The cluster's Dagster (6b) won't load the agent jobs.
- **Observability is off**, since there is no Prometheus operator yet: Polaris's ServiceMonitor and CloudNativePG's PodMonitor.
- **No routes by name.** NodePorts serve; Gateway API is a later choice.
- **Revisit:** a second Postgres instance for failover, Argo CD for the releases, and Prometheus and Grafana, each a 6c stretch goal.

## Alternatives considered

- **k3d.** It is lighter and has a registry built in. kind is closer to upstream Kubernetes (kubeadm), it is the usual local cluster in Kubernetes' own CI and in projects' docs, and it keeps the cluster in one config file.
- **Docker Desktop's Kubernetes.** It is one switch in the settings, but a script can't create or delete it, and "from nothing" is the point of M6.
- **OrbStack.** It would replace Docker Desktop, its terms allow only personal use, and its Kubernetes is single-node.
- **Postgres as a plain StatefulSet of the official image.** It is simpler, but the operator is how Postgres runs on Kubernetes now, and an operator with its own resources is worth learning. Bitnami's chart is no longer free to run.
- **`weed mini` in one pod, as in Compose.** That is less to run, but the chart's separate master, volume and filer are how SeaweedFS is deployed, and they show StatefulSets and volumes per component.
- **Separate keys for the cluster.** The command line would then need to know which stack is running to pick its keys. One set, with one stack at a time, keeps it unchanged.
- **Port-forwarding instead of NodePorts.** It needs a process running for each service, which dies with the terminal.
- **Helmfile.** It declares releases in one file and diffs them before applying. Three releases don't need it, and Argo CD is the plan's next step for releases.
