# 0054. Run a local lakehouse on SeaweedFS, Polaris and Postgres in Docker Compose

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

[0033](0033-build-a-python-data-platform-around-the-graph.md) chose Apache Iceberg tables in an Apache Polaris catalog on SeaweedFS. It said to start on DuckDB with local files and move to Iceberg without rewriting the models. The platform plan's M5 says the raw and staging tables move to Iceberg, and at least two engines read and write them through Polaris. Its first slice (5a) is the stack itself, with the raw tables on it.

Constraints:

- The app reads an exported artifact, and must keep working when the lakehouse is down ([0038](0038-serve-the-app-from-a-built-graph-artifact.md)).
- Tests never touch the network, and `uv sync` is enough to build and test ([0033](0033-build-a-python-data-platform-around-the-graph.md)).
- Dagster orchestrates; `capabilities build` stays the quick path ([0040](0040-orchestrate-the-build-with-dagster.md)).
- The machine, for now, is an Apple M1 laptop with 8 GB of memory. It had no container runtime and no Java runtime.

What the parts offered (checked 2026-11-27 and 28):

- **Polaris 1.9.0** (`apache/polaris`, Apache-2.0) keeps its entities in memory or, through JDBC, in Postgres. Its admin tool (`apache/polaris-admin-tool`) bootstraps a realm and its root principal and creates its tables, but not the Postgres schema they go in.
- **SeaweedFS 4.55** (`chrislusf/seaweedfs`, Apache-2.0) serves S3 and reads identities with per-identity actions from a file. It has no STS. So Polaris can't vend scoped credentials, and clients must bring their own S3 keys. Polaris's own blog runs Polaris, Iceberg and Spark on SeaweedFS this way.
- **PyIceberg 0.12** (Apache-2.0) writes Iceberg tables from Python, and has a SQL catalog (SQLite and local files) that needs no server.
- **DuckDB 2.0's Iceberg extension** attaches a REST catalog and reads its tables.
- **Spark 4.1.4** ships a Spark Connect server, and `apache/spark:4.1.4` (Apache-2.0) runs it. A Python client, `pyspark-client` (Apache-2.0), needs no JVM. Iceberg 1.12.0's runtime supports Spark 4.1.

## Decision

**The lakehouse runs locally in Docker Compose** (`deploy/compose/compose.yaml`), with every image pinned:

- SeaweedFS (`weed mini`, its own Iceberg catalog and WebDAV off);
- Postgres 17.10 for Polaris's entities, with `polaris_schema` created on its first start;
- a one-off job that bootstraps Polaris's realm `capabilities` and its root principal;
- Polaris 1.9.0;
- Spark Connect, in a profile that starts only when asked.

Every port is bound to 127.0.0.1, and every service has a memory limit. `deploy/compose/lakehouse.sh` (gum) brings it up, reports on it, and stops or deletes it.

**Keys live in `deploy/compose/.env`**, never committed. `lakehouse.sh up` writes it once with random keys. Compose fills them into inline configs: SeaweedFS's identities and Spark's `spark-defaults.conf`. No secret is passed on a command line, since the images' start scripts log their command lines.

**The catalog is set up by code**, `capabilities lakehouse setup`, and running it again only creates what is missing:

- the bucket `lakehouse`;
- the catalog `capabilities` on `s3://lakehouse/capabilities`, with namespaces `raw`, `staging` and `marts`;
- two principals, each with a principal role and a catalog role of its own name:
  - `pipeline` has `CATALOG_MANAGE_CONTENT`;
  - `reader` may list namespaces, tables and views, and read their properties and the tables' data. Views are listed because Trino lists them with the tables ([0055](0055-run-dbt-on-duckdb-against-iceberg-with-a-materialization-of-our-own.md)).

  Each principal's credentials are reset to its secret in `.env`, so they are never lost.

**Without STS, storage keys guard the files.** The catalog is created with `stsUnavailable: true`. SeaweedFS has three identities:

- `polaris` reads and writes metadata;
- `pipeline` writes data;
- `reader` only reads and lists.

Each engine connects as a principal with the matching key. The catalog's storage configuration has no client `endpoint`, only `endpointInternal`, since Polaris would hand an `endpoint` to every client ahead of its own setting, and one address can't serve both this machine and a container. Each client says where SeaweedFS is. Dropping a table purges its files (`polaris.config.drop-with-purge.enabled`).

**The raw tables are published after each build**, by `capabilities lakehouse publish` or the Dagster asset `lakehouse/raw`, which runs after the manifest:

- Each table in DuckDB's `raw` schema becomes `raw.<table>` in Iceberg, written with PyIceberg as the pipeline principal: JSON as text, timestamps in UTC, geometry as WKB bytes.
- A table whose content changed is overwritten as a new snapshot. The snapshot's properties carry the build's input fingerprint and a hash of the content.
- An unchanged table gets no snapshot. A new upstream column is added to the table's schema first.
- The snapshot ids are written to `build/lakehouse.json` and into the graph's manifest, under `lakehouse`, when the manifest is the same build's.

**The DuckDB file stays the build's default.** Building, testing, CI and the app need neither Docker nor the lakehouse. The Dagster asset is defined only once `deploy/compose/.env` exists. It comes after the manifest, so a stopped lakehouse fails that one asset and never holds the graph up.

**Two engines read the same tables.** DuckDB attaches the catalog as the reader. Spark, through Spark Connect, uses it as the pipeline. `capabilities lakehouse check --spark` compares every table's rows as the catalog records them, as DuckDB reads them and as Spark reads them. Then Spark writes a table, DuckDB reads it, and Spark drops it.

**Tests use PyIceberg's SQL catalog**, on SQLite and local files: the same table format, without a server. The Compose stack is checked by `capabilities lakehouse check`, not by pytest.

## Consequences

- On 2026-11-28 the 18 raw tables were published from nothing in about 6 seconds (304,632 MRDS rows the largest), and a second publish wrote nothing. From an empty stack to every table checked in both engines took 69 seconds. With the tables written, Polaris used about 320 MB, SeaweedFS about 330 MB and Postgres about 30 MB, and Spark about 420 MB when started and 740 MB after the engine check, within its 1.5 GB limit. The core services fit beside an engine on 8 GB.
- Every build that changes a raw table adds a snapshot. Until 5c adds snapshot expiry and compaction, the bucket only grows.
- PyIceberg writes an empty append as a manifest list with no entries, which DuckDB's reader rejects. So a table that has always been empty gets no snapshot (two raw tables today, `github_reports` and `suppressed_records`), and its snapshot id in the manifest is null.
- Polaris's grants guard metadata, but anyone holding the pipeline's S3 key can change files directly. That is acceptable for one machine, and a reason to use real STS (or S3 with vended credentials) if the lakehouse is ever shared.
- Seshat's codings (CC BY-SA, [0053](0053-compare-the-graph-with-seshats-codings-of-polities-in-the-build-only.md)) are in `raw.seshat_codings`. They stay on this machine, as `build/` does. A shared or remote lakehouse would need 0053's rule restated for it.
- Spark's first start downloads Iceberg's jars from Maven Central, into a cached volume.
- Changing keys needs `lakehouse.sh reset`, since Postgres and Polaris keep the first ones in their volumes. A reset deletes the tables, and the next publish writes them again.
- Partitioning isn't used yet: the largest raw table is small. It is a later choice, measured.
- 5b chooses the engine dbt runs on against Iceberg, in its own ADR. Staging and marts then move to the `staging` and `marts` namespaces.

## Alternatives considered

- **Polaris's in-memory metastore.** Simpler, but a restart loses every table, and the milestone's rebuild-from-nothing would prove nothing about persistence.
- **SeaweedFS's own Iceberg REST catalog.** One service fewer, but [0033](0033-build-a-python-data-platform-around-the-graph.md) chose Polaris for its principals and roles, which SeaweedFS's catalog doesn't have.
- **MinIO.** Its community edition stopped publishing binaries and images in 2025 ([0033](0033-build-a-python-data-platform-around-the-graph.md)).
- **One S3 key for everyone.** Simpler, but the reader could then write files directly, whatever Polaris allows.
- **A client `endpoint` in the catalog, with Spark sharing SeaweedFS's network namespace** so that 127.0.0.1 reaches it from both sides. That works, but ties Spark's ports to another service, for no gain over leaving the endpoint to each client.
- **Spark on this machine, with a JDK from Homebrew.** It works without a container, but adds a JVM to the laptop. Spark Connect keeps Java inside the container, and the Python client is enough here.
- **Write the raw tables to Iceberg during the build.** The manifest would wait on the lakehouse, and a stopped lakehouse would stop the build, against [0038](0038-serve-the-app-from-a-built-graph-artifact.md).
- **Append each build's rows instead of overwriting.** Raw tables would then hold every build's input at once, and every reader would have to filter by build. Snapshots already keep each build's version.
- **Polaris's `POLARIS_BOOTSTRAP_CREDENTIALS`.** It is for the in-memory metastore. With Postgres, the admin tool bootstraps the realm.
