# Kubernetes and kind

## What it is

Kubernetes runs containers across a group of machines, called *nodes*, and keeps them running. You declare what should exist, such as "one Polaris pod, reachable on port 8181", and Kubernetes works continuously to make the cluster match. kind ("Kubernetes in Docker") runs a whole Kubernetes cluster on one computer, with each node as a Docker container. It is Kubernetes' own project for testing Kubernetes, and the usual way to run a real multi-node cluster on a laptop.

## How it works

**The API and its objects.** Everything in a cluster is an *object* stored by the API server: Pods, Deployments, Services, Secrets. You write one in YAML and `kubectl apply` it. Controllers then do the work: they watch the objects, compare them with what is running, and act on the difference. This *reconcile loop* is the core idea of Kubernetes. Nothing happens because a command ran; it happens because the declared state differs from the actual state.

**Pods.** A pod is one or more containers that share a network address and volumes. Pods are disposable: when one dies, its controller makes a new one, with a new address.

**Controllers for pods:**

- A **Deployment** keeps N identical pods running, and replaces them one by one when you change the template.
- A **StatefulSet** gives each pod a stable name (`seaweedfs-master-0`) and its own volume, which follows the pod when it is replaced. Databases and storage use it.
- A **Job** runs pods until one finishes successfully, then stops. Use it for one-off work, such as a bootstrap step.

**Services.** A Service gives a set of pods, chosen by their *labels*, one stable name and address. Inside the cluster, `http://polaris:8181` reaches whichever Polaris pod is running, through the cluster's DNS. A service in another namespace is `polaris.<namespace>`. Its *type* sets how far it is reachable:

- `ClusterIP` (the default): only inside the cluster.
- `NodePort`: also on a fixed port (30000–32767) of every node.
- `LoadBalancer`: through a cloud load balancer, which a local cluster doesn't have.

**Config and Secrets.** A ConfigMap holds settings, and a Secret holds keys. A pod reads either as environment variables or as files mounted into its containers. A Secret is base64-encoded, not encrypted. What protects it is who may read it, and that it never enters git or a log.

**Volumes.** A pod asks for storage with a *PersistentVolumeClaim*, such as "2 GiB, read-write by one node". A *StorageClass* decides how the claim is met: in a cloud, a network disk; in kind, a directory on the node (`local-path`, class `standard`). Such a volume stays on its node, so the pod that uses it runs there again.

**Scheduling, requests and limits.** The scheduler places each pod on a node with room for it.

- A container's **requests** (CPU and memory) are what it reserves; the scheduler adds them up.
- Its **limits** cap it: a container over its memory limit is killed (`OOMKilled`) and restarted.

**Probes.** These are how Kubernetes knows a container is healthy.

- A **readiness probe** decides whether a Service sends it traffic.
- A **liveness probe** decides whether to restart it.
- A **startup probe** gives a slow starter time before the other two begin.

`kubectl rollout status` and `kubectl wait` wait for these.

**Namespaces.** They group objects (`lakehouse`, `cnpg-system`) for names, permissions and clean-up.

**Operators and CRDs.** A *CustomResourceDefinition* adds a new kind of object to the API, such as CloudNativePG's `Cluster`. An *operator* is a controller that reconciles it: it turns "a Postgres cluster with one instance" into pods, volumes, Services and Secrets, and keeps them that way. See [CloudNativePG](cloudnative-pg.md).

**kind.** Each node is a container running the kubelet and containerd, made from a pinned `kindest/node` image.

- The cluster is described in one file: its name, the nodes and their roles, and the *port mappings* from this machine to a node.
- Mappings, like other node settings, are fixed when the cluster is created.
- Nodes pull images from the internet, or from a local registry that they and this machine can both reach.

**kubectl and contexts.** `kubectl` talks to the cluster named by the current *context* in `~/.kube/config`. kind adds one called `kind-<name>`. Our script always passes `--context kind-capabilities`, so it never acts on another cluster.

## How we use it

The platform runs on a local kind cluster ([ADR 0057](../../adr/0057-run-the-platform-locally-on-kind-with-helm.md)). It is an alternative to the [Docker Compose](docker-compose.md) stack, never needed by the build, the tests or the app.

- **Three nodes:** one control plane and two workers, so pods really are scheduled across nodes. Kubernetes 1.37.0 is pinned by the node image's digest.
- **Namespace `lakehouse`:**
  - Postgres, through [CloudNativePG](cloudnative-pg.md), whose operator is in `cnpg-system`;
  - SeaweedFS's master, volume and filer;
  - Polaris and its bootstrap Job;
  - Spark Connect.
- **The same ports as Compose** (Polaris 8181, S3 8333, Spark Connect 15002, Spark's UI 4040). They are NodePorts, mapped by kind to 127.0.0.1, so the command line works against either stack. Dagster (3300) and the app (8800) are reserved for the next slice.
- **Every key is a Secret**, made from `deploy/compose/.env` by `cluster.sh`, and passed to kubectl through files rather than arguments.
- **Services come from [Helm](helm.md) charts**, except four small manifests of our own: the Postgres `Cluster`, SeaweedFS's S3 Service, Polaris's bootstrap Job, and Spark.
- **Spark starts with no replicas.** It is a Deployment scaled to zero, and `cluster.sh spark` scales it to one.

Measured on 2026-12-02, on the Mac Studio:

- From no cluster to `lakehouse verify --spark` passing, in 240 s.
- About 3.8 GB across the three nodes afterwards.

## Where it lives

| What | Where |
|---|---|
| The cluster | `deploy/k8s/kind.yaml` |
| Bringing it up, checking and stopping it | `deploy/k8s/cluster.sh` |
| Our manifests | `deploy/k8s/manifests/` |
| Templates for Secrets (SeaweedFS's identities, Spark's settings) | `deploy/k8s/config/` |
| What both stacks share (messages, keys) | `deploy/lib.sh` |

```bash
deploy/k8s/cluster.sh up        # cluster, keys, releases, catalog
deploy/k8s/cluster.sh spark     # Spark Connect too
deploy/k8s/cluster.sh status    # nodes, pods, memory, tables
deploy/k8s/cluster.sh rebuild   # from no cluster to lakehouse verify --spark (asks first)
kubectl --context kind-capabilities -n lakehouse get pods -o wide        # which pod is on which node
kubectl --context kind-capabilities -n lakehouse logs deploy/polaris     # a pod's log
kubectl --context kind-capabilities -n lakehouse describe pod <pod>      # why a pod isn't starting
```

## Things to know

- **One stack at a time.** The cluster and the Compose stack serve the same ports. Each script refuses to start while the other is running: `lakehouse.sh down` or `cluster.sh down` first. Each keeps its own data.
- **`down` stops the node containers; `up` starts them again** with their data. A restarted cluster's API server takes a few seconds to answer, and `up` waits for it.
- **Port mappings are fixed when the cluster is created.** Adding one means recreating the cluster (`cluster.sh rebuild`).
- **A finished Job can't be changed.** `cluster.sh up` deletes Polaris's bootstrap Job before running it again.
- **`kubectl describe` and events first.** A pod stuck in `Pending` usually lacks room or a volume; `ImagePullBackOff` means a wrong image name or tag; `CrashLoopBackOff` means read its log, with `--previous` for the last crash.
- **Secrets are only base64-encoded.** Never `kubectl get secret -o yaml` where it could be shared.

## Further reading

1. [Kubernetes concepts](https://kubernetes.io/docs/concepts/): start with "Overview", then "Workloads" and "Services, Load Balancing, and Networking".
2. [kubectl quick reference](https://kubernetes.io/docs/reference/kubectl/quick-reference/).
3. [kind's quick start](https://kind.sigs.k8s.io/docs/user/quick-start/) and [its configuration](https://kind.sigs.k8s.io/docs/user/configuration/).
4. [kind with a local registry](https://kind.sigs.k8s.io/docs/user/local-registry/).
5. [Operator pattern](https://kubernetes.io/docs/concepts/extend-kubernetes/operator/).
