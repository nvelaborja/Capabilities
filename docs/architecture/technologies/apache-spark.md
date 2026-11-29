# Apache Spark and Spark Connect

## What it is

Apache Spark is a distributed engine for processing data with SQL or DataFrames, across one machine or many. It runs on the JVM. Spark Connect splits it in two: the Spark *server* runs the work, and a thin *client* (in Python, say) sends it plans over gRPC, so the client needs no JVM and no Spark installation.

## How it works

**Driver and executors.** A Spark application has a *driver*, which plans the work, and *executors*, which do it in parallel on partitions of the data. On one machine (`local[*]`) they share a process, with a thread per core.

**Lazy DataFrames.** `spark.sql(...)` or `spark.table(...)` returns a DataFrame: a plan, not a result. Nothing runs until an *action* asks for rows (`collect()`, `count()`, a write). Then Spark optimizes the whole plan and runs it.

**Catalogs.** Spark finds tables through catalogs configured with `spark.sql.catalog.<name>.*` properties. Iceberg's `SparkCatalog` with `type=rest` makes an [Iceberg REST catalog](apache-polaris.md) appear in Spark as `<name>.<namespace>.<table>`, and Iceberg's SQL extensions add statements such as `call <catalog>.system.expire_snapshots(...)`.

**Spark Connect.** The server (`start-connect-server.sh`) listens on port 15002. A client builds a session with `SparkSession.builder.remote("sc://host:15002")` and uses the usual DataFrame API; plans go to the server, and results come back as Arrow batches. Everything the server needs (Iceberg's jars, catalog settings, S3 keys) is configured on the server.

**Packages.** `--packages group:artifact:version` downloads jars and their dependencies from Maven Central when Spark starts. Iceberg needs its Spark runtime (`iceberg-spark-runtime-4.1_2.13`, for Spark 4.1 and Scala 2.13) and, for S3, `iceberg-aws-bundle`.

## How we use it

Spark is the second engine of the lakehouse: it proves that the tables are shared, not DuckDB's alone ([ADR 0033](../../adr/0033-build-a-python-data-platform-around-the-graph.md), [ADR 0054](../../adr/0054-run-a-local-lakehouse-on-seaweedfs-polaris-and-postgres-in-docker-compose.md)).

- **Spark Connect in a container**: `apache/spark:4.1.4` with Iceberg 1.12.0, in [Compose](docker-compose.md)'s `spark` profile, started with `lakehouse.sh spark`. This machine needs no JDK; Python talks to it with `pyspark-client` 4.1.4.
- **The catalog `lake`**, set as Spark's default, is Polaris's `capabilities` catalog, as the `pipeline` principal, with SeaweedFS at `http://seaweedfs:8333` inside Compose.
- **`capabilities lakehouse check --spark`** counts every table in Spark and in DuckDB and compares both with the catalog. Then Spark writes `staging.engine_check`, DuckDB reads it, and Spark drops it.
- **Iceberg's maintenance procedures** (`capabilities lakehouse maintain`, ADR 0056): `call lake.system.expire_snapshots(...)`, `rewrite_data_files`, `rewrite_manifests` and `remove_orphan_files`. The last lists files with `prefix_listing => true`, through Iceberg's S3 client, since this Spark image's Hadoop has no S3 file system.
- **dbt-spark was tried** for the staging and mart models, through Spark Connect (its `session` method with `SPARK_REMOTE` set), and not chosen: its materializations work on Iceberg, but every model would be rewritten, and Spark 4.1 has five spatial functions, not the ones the marts use ([ADR 0055](../../adr/0055-run-dbt-on-duckdb-against-iceberg-with-a-materialization-of-our-own.md)). Spark reads the marts' geometries with `st_geomfromwkb` once `spark.sql.geospatial.enabled` is set.

## Where it lives

| What | Where |
|---|---|
| The service and its settings (`spark-defaults.conf`) | `deploy/compose/compose.yaml` (`spark`, and the `spark-defaults` config) |
| Starting it | `deploy/compose/lakehouse.sh spark` |
| The engine check | `pipeline/src/capabilities_pipeline/lakehouse.py` (`spark_session`, `check_engines`) |
| Iceberg's jars, cached | the Docker volume `capabilities-lakehouse_spark-work` |

```python
from pyspark.sql import SparkSession

spark = SparkSession.builder.remote("sc://127.0.0.1:15002").getOrCreate()
spark.sql("select count(*) from raw.mrds_deposits").show()
spark.sql("select snapshot_id, committed_at, operation from raw.mrds_deposits.snapshots").show()
```

## Things to know

- **The client's version must match the server's** (4.1.x here). `pyspark-client` is pinned below 4.2.
- **A stopped server makes the client retry for many minutes.** So `spark_session` first checks that port 15002 answers, and stops at once if it doesn't.
- **The catalog's settings are in `spark-defaults.conf`, not on the command line.** The start script logs its command line, and the catalog's credential is a secret.
- **The healthcheck opens the port without sending anything.** Writing a byte to it makes Spark log a malformed gRPC request.
- **Procedure arguments are literals**: `older_than => TIMESTAMP '2026-11-27 12:00:00'`, not `current_timestamp() - interval 1 day`. And `remove_orphan_files` refuses anything younger than 24 hours, since a write still going on may own it.
- **The first start downloads Iceberg's jars** (from Maven Central); later starts use the volume's cache.
- **Memory**: the driver gets 1 GB and the container 1.5 GB. On 8 GB, run Spark or Trino, not both.

## Further reading

1. [Spark Connect overview](https://spark.apache.org/docs/latest/spark-connect-overview.html) and the [Python quickstart for Spark Connect](https://spark.apache.org/docs/latest/api/python/getting_started/quickstart_connect.html).
2. [Iceberg with Spark: getting started](https://iceberg.apache.org/docs/latest/spark-getting-started/), [configuration](https://iceberg.apache.org/docs/latest/spark-configuration/) and [queries](https://iceberg.apache.org/docs/latest/spark-queries/), including time travel and metadata tables.
3. [The Spark documentation](https://spark.apache.org/docs/latest/).
4. [The `apache/spark` image](https://hub.docker.com/r/apache/spark).
