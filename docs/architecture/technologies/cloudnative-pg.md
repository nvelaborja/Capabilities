# CloudNativePG

## What it is

CloudNativePG is a Kubernetes operator for PostgreSQL. You describe a Postgres cluster in one object (how many instances, which Postgres image, how much storage, which database to create), and the operator creates and runs it. It handles the pods, volumes, Services, users, failover to a standby, and backups. It is a CNCF project, under Apache-2.0, and runs the official Postgres images that the project publishes.

## How it works

**An operator.** A [Kubernetes](kubernetes-and-kind.md) operator adds its own kinds of objects (*custom resources*) to the cluster's API, and runs a controller that reconciles them. CloudNativePG's main one is `Cluster` (`postgresql.cnpg.io/v1`). The operator runs in its own namespace and watches every namespace for `Cluster` objects.

**What a `Cluster` becomes:**

- **Pods** named `<cluster>-1`, `<cluster>-2`…: one primary and the rest standbys, each with its own volume. The operator manages the pods directly, without a StatefulSet, so it can choose which pod to promote.
- **Services:**
  - `<cluster>-rw` always points to the primary, for writes;
  - `<cluster>-ro` points to the standbys;
  - `<cluster>-r` points to any instance.
- **Secrets** for the application's user and the superuser, unless you bring your own.

**Bootstrap.** `spec.bootstrap.initdb` creates a new cluster:

- a database and its owner, whose password comes from a Secret of type basic-auth (`username`, `password`);
- optionally SQL to run in that database once (`postInitApplicationSQL`).

**Status and conditions.** The operator writes the cluster's state back to the object: its phase, which instance is the primary, and a `Ready` condition. So `kubectl wait --for=condition=Ready cluster/<name>` waits for Postgres to accept connections.

**Failover.** With two or more instances, if the primary fails, the operator promotes the most up-to-date standby and moves the `-rw` Service to it. Clients reconnect to the same name.

**Images.** The project publishes Postgres images to `ghcr.io/cloudnative-pg/postgresql`, tagged by Postgres version and variant (`17.10-standard-trixie`). `spec.imageName` pins one.

## How we use it

Polaris's Postgres in the local cluster runs through CloudNativePG ([ADR 0057](../../adr/0057-run-the-platform-locally-on-kind-with-helm.md)):

- The operator (chart 0.29.2, operator 1.30.2) runs in `cnpg-system`.
- The `Cluster` named `postgres`, in `lakehouse`, has these settings:
  - one instance, Postgres 17.10, the same as Compose's;
  - a 2 GiB volume;
  - the database `polaris`, owned by `polaris`, with the password from the Secret `postgres-polaris`;
  - `polaris_schema` created once, since Polaris's tables go there and it doesn't create it.
- Polaris and its bootstrap Job connect to `jdbc:postgresql://postgres-rw:5432/polaris`, from the Secret `polaris-db`.

The next slice adds a `dagster` database for Dagster's run storage. Dagster's chart bundles its own Postgres, from Bitnami, whose images are no longer free.

## Where it lives

| What | Where |
|---|---|
| The operator's values | `deploy/k8s/values/cloudnative-pg.yaml` |
| The Postgres cluster | `deploy/k8s/manifests/postgres.yaml` |
| The owner's password | `POSTGRES_PASSWORD` in `deploy/compose/.env`, stored as the Secret `postgres-polaris` |

```bash
kubectl --context kind-capabilities -n lakehouse get clusters.postgresql.cnpg.io     # the cluster and its state
kubectl --context kind-capabilities -n lakehouse describe cluster postgres          # conditions and events
kubectl --context kind-capabilities -n lakehouse exec -it postgres-1 -- psql -U postgres polaris -c '\dn'   # schemas
```

## Things to know

- **The operator's webhook must be up** before it accepts a `Cluster`. `cluster.sh` waits for its Deployment first.
- **`initdb` runs once.** Changing the database, the owner or `postInitApplicationSQL` later does nothing to an existing cluster. Delete the cluster, and its volume, to start again.
- **The password is read at bootstrap.** Changing `POSTGRES_PASSWORD` afterwards needs the cluster recreated (`cluster.sh rebuild`), as Compose needs `lakehouse.sh reset`.
- **One instance means no failover.** A second (`instances: 2`) is a stretch goal, to try failover on purpose.

## Further reading

1. [CloudNativePG's documentation](https://cloudnative-pg.io/documentation/current/): start with "Architecture" and "Quickstart".
2. [Bootstrap](https://cloudnative-pg.io/documentation/current/bootstrap/): `initdb` and its options.
3. [Its Helm charts](https://github.com/cloudnative-pg/charts).
4. [The Postgres images](https://github.com/cloudnative-pg/postgres-containers).
