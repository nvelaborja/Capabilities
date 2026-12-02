# SeaweedFS

## What it is

SeaweedFS is a distributed file and object store with an S3-compatible API. Locally it plays the part that Amazon S3 plays in the cloud: a bucket of objects that [Iceberg](apache-iceberg.md) tables are written to, which any engine can read with an S3 client.

## How it works

**Object storage.** An object store keeps *objects* (bytes with a key, like `capabilities/raw/mrds_deposits/data/00000-0.parquet`) in *buckets*. There are no real directories, only keys with slashes in them, and no in-place edits: an object is written whole and read whole, or in ranges. That is why table formats like Iceberg never change a file once written.

**The S3 API.** Clients speak HTTP: `PUT` an object, `GET` it (or a byte range), `LIST` keys with a prefix. Each request is signed with an access key and secret. A *path-style* URL names the bucket in the path (`http://host:8333/lakehouse/key`); AWS's default *virtual-host* style puts it in the host name, which needs DNS that local setups don't have.

**SeaweedFS's parts.** A *master* tracks volumes, *volume servers* hold the data in large files, a *filer* gives it names and directories, and an *S3 gateway* serves the S3 API on top of the filer. `weed mini` runs all of them in one process, for a single machine.

**Identities.** The S3 gateway reads identities from a JSON file (`-s3.config`): each has access keys and the actions it may do (`Read`, `Write`, `List`, `Admin`...), on every bucket or on named ones.

**What it doesn't have: STS.** AWS's Security Token Service issues short-lived keys scoped to some objects. SeaweedFS has none, so a catalog can't hand engines per-table credentials.

## How we use it

SeaweedFS is the lakehouse's storage ([ADR 0033](../../adr/0033-build-a-python-data-platform-around-the-graph.md), [ADR 0054](../../adr/0054-run-a-local-lakehouse-on-seaweedfs-polaris-and-postgres-in-docker-compose.md)). It runs in [Docker Compose](docker-compose.md) as `chrislusf/seaweedfs:4.55`, with `weed mini`; its own Iceberg catalog and WebDAV server are turned off, since [Polaris](apache-polaris.md) is the catalog.

- **One bucket, `lakehouse`**, created by `capabilities lakehouse setup`. The catalog's tables are under `capabilities/`.
- **Three identities**, written into `compose.yaml` from `deploy/compose/.env`:
  - `polaris` reads and writes: Polaris writes tables' metadata files itself.
  - `pipeline` reads, writes and administers (it creates the bucket): it writes the data files, from PyIceberg and Spark.
  - `reader` only reads and lists: DuckDB uses it. A write with it is refused (access denied).
- **Path-style addressing** everywhere, and the region `us-east-1`, which SeaweedFS ignores but S3 clients need.
- **Bound to 127.0.0.1:8333**: the keys are for this machine.
- **On Kubernetes** ([ADR 0057](../../adr/0057-run-the-platform-locally-on-kind-with-helm.md)), its official [Helm](helm.md) chart (4.56.0) runs the master, a volume server and the filer as separate StatefulSets, each with its own volume, and the filer serves S3. The identities are the same, from the Secret `seaweedfs-s3-config`, and a Service named `seaweedfs` keeps the address `seaweedfs:8333` that Polaris and Spark use.

## Where it lives

| What | Where |
|---|---|
| The service and its identities | `deploy/compose/compose.yaml` (`seaweedfs`, and the `s3-identities` config) |
| Its keys | `deploy/compose/.env` (`S3_POLARIS_SECRET`, `S3_PIPELINE_SECRET`, `S3_READER_SECRET`) |
| Creating the bucket; an S3 filesystem for a principal | `pipeline/src/capabilities_pipeline/lakehouse.py` (`create_bucket`, `s3_filesystem`) |
| Its data | the Docker volume `capabilities-lakehouse_seaweedfs-data` |

```python
from pathlib import Path
from pyarrow import fs
from capabilities_pipeline.lakehouse import Principal, S3_URL, read_env, s3_filesystem

s3 = s3_filesystem(Principal.from_env(read_env(Path(".")), "reader"), S3_URL)
for info in s3.get_file_info(fs.FileSelector("lakehouse/capabilities/raw", recursive=False)):
    print(info.path)
```

## Things to know

- **The identities are read at start.** Changing a key in `.env` takes `docker compose up -d` to recreate the container; and Polaris and Postgres keep theirs, so changing keys means `lakehouse.sh reset`.
- **A bucket isn't made on demand.** PyArrow's S3 filesystem needs `allow_bucket_creation=True` to create one.
- **Its own health check is `/healthz`** on the S3 port.
- **It also offers an Iceberg REST catalog** (on by default in `weed mini`). We turn it off with `-s3.port.iceberg=0`.

## Further reading

1. [SeaweedFS on GitHub](https://github.com/seaweedfs/seaweedfs): what it is and how its parts fit.
2. [Its wiki](https://github.com/seaweedfs/seaweedfs/wiki), and the [S3 API page](https://github.com/seaweedfs/seaweedfs/wiki/Amazon-S3-API), with the identity file's format.
