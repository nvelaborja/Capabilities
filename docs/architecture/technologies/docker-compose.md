# Docker and Docker Compose

## What it is

Docker runs programs in *containers*: isolated processes with their own file system, built from an *image* that holds the program and everything it needs. Docker Compose describes several containers that work together in one YAML file, and starts, checks and stops them as one. On a Mac, containers run inside a small Linux virtual machine, provided by Docker Desktop or by Colima.

## How it works

**Images and containers.** An image (`apache/polaris:1.9.0`) is a read-only file system plus a command to run. A container is a running instance of it, with a thin writable layer on top that disappears with the container. A tag names a version; pinning one (never `latest`) makes the setup repeatable.

**Volumes.** Data that must outlive a container goes in a *volume*: Postgres's database, SeaweedFS's objects. `docker compose down` keeps volumes; `down -v` deletes them.

**Networks.** Compose puts a project's containers on one network, where each reaches the others by service name (`http://polaris:8181`). A port is reachable from the host only if it is *published* (`127.0.0.1:8181:8181`), and binding to `127.0.0.1` keeps it off the local network.

**Dependencies and health.** `depends_on` with `condition: service_healthy` waits for another service's *healthcheck* to pass; `service_completed_successfully` waits for a one-off job to exit cleanly. `up --wait` returns only when everything is healthy.

**Variables, configs and profiles.**

- `${NAME}` in the file is filled in from the environment or a `.env` file beside it (*interpolation*); `${NAME:?message}` stops with the message if it is unset.
- A *config* is a file mounted into a container. Its `content` can be written inline, with variables filled in, so a file that holds secrets never exists on disk outside Docker.
- A *profile* marks a service as optional: it starts only with `--profile <name>`.

**Memory.** `mem_limit` caps a container's memory. Java services size their heap from the limit they see.

## How we use it

Compose runs the local lakehouse ([ADR 0054](../../adr/0054-run-a-local-lakehouse-on-seaweedfs-polaris-and-postgres-in-docker-compose.md)): `deploy/compose/compose.yaml`, project name `capabilities-lakehouse`. Nothing else in Capabilities needs Docker: the build, the tests, CI and the app run without it.

| Service | Image | Memory limit | Role |
|---|---|---|---|
| `seaweedfs` | `chrislusf/seaweedfs:4.55` | 512 MB | [S3 storage](seaweedfs.md) |
| `postgres` | `postgres:17.10-alpine` | 256 MB | [Polaris](apache-polaris.md)'s entities |
| `polaris-bootstrap` | `apache/polaris-admin-tool:1.9.0` | 384 MB | creates the realm, once, then exits |
| `polaris` | `apache/polaris:1.9.0` | 768 MB | the Iceberg catalog |
| `spark` (profile `spark`) | `apache/spark:4.1.4` | 1.5 GB | [Spark Connect](apache-spark.md), on demand |
| `trino` (profile `trino`) | `trinodb/trino:484` | 1.5 GB | [Trino](trino.md), on demand |

- **Secrets come from `deploy/compose/.env`**, which `lakehouse.sh up` writes the first time with random keys (`openssl rand`), and which git ignores. SeaweedFS's identity file and Spark's `spark-defaults.conf` are inline configs, filled in from it.
- **Small enough for an 8 GB laptop.** Measured on 2026-11-28 with the raw tables written: Polaris about 320 MB, SeaweedFS about 330 MB, Postgres about 30 MB; Spark about 420 MB when started and 740 MB after the engine check. Spark and Trino are profiles, started one at a time.
- **`lakehouse.sh`** wraps it with [gum](https://github.com/charmbracelet/gum): `up`, `spark`, `trino`, `sql`, `status`, `down`, `reset` and `rebuild`. What it shares with the Kubernetes stack's script (messages, writing the keys) is in `deploy/lib.sh`.
- **Or on Kubernetes.** The same lakehouse runs on a local kind cluster ([Kubernetes and kind](kubernetes-and-kind.md), [ADR 0057](../../adr/0057-run-the-platform-locally-on-kind-with-helm.md)), on the same ports and with the same keys. Only one can run at a time, and each script refuses to start while the other is running.

## Where it lives

| What | Where |
|---|---|
| The services | `deploy/compose/compose.yaml` |
| Starting, checking and stopping them | `deploy/compose/lakehouse.sh` |
| Keys | `deploy/compose/.env` (never committed) |

```bash
deploy/compose/lakehouse.sh up       # keys (first time), services, catalog setup
deploy/compose/lakehouse.sh status   # services, memory, tables
deploy/compose/lakehouse.sh spark    # Spark Connect too (stops Trino)
deploy/compose/lakehouse.sh trino    # Trino instead (stops Spark); lakehouse.sh sql '<query>' runs one
deploy/compose/lakehouse.sh down     # stop, keeping the data
deploy/compose/lakehouse.sh reset    # stop and delete the data (asks first)
docker compose -f deploy/compose/compose.yaml logs polaris   # one service's log
```

## Things to know

- **Docker Desktop or Colima.** Either provides the `docker` command and the Linux VM. Docker Desktop is free for personal use under Docker's subscription terms; Colima (MIT) is a command-line alternative. `docker context ls` shows which one `docker` talks to.
- **Keep one VM running.** Two (Docker Desktop and Colima both started) take twice the memory.
- **`gum spin` runs a program, not a shell function**, so the script keeps the Compose command in an array.
- **A changed config isn't picked up by `up`.** Compose recreates a container when its own settings change, not when an inline config it mounts does: `docker compose -f deploy/compose/compose.yaml --profile spark up -d --force-recreate spark`.
- **Changing keys needs a reset.** Postgres and Polaris keep the first keys in their volumes.

## Further reading

1. [Docker Compose](https://docs.docker.com/compose/): the overview.
2. [Startup order](https://docs.docker.com/compose/how-tos/startup-order/): `depends_on` and health checks.
3. The Compose file's [configs](https://docs.docker.com/reference/compose-file/configs/), [profiles](https://docs.docker.com/reference/compose-file/profiles/) and [interpolation](https://docs.docker.com/reference/compose-file/interpolation/).
4. [Docker Desktop](https://docs.docker.com/desktop/) and [Colima](https://github.com/abiosoft/colima).
