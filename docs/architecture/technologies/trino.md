# Trino

## What it is

Trino is a distributed SQL query engine. It stores nothing itself: *connectors* let it query data where it lives (Iceberg tables, Postgres, files on S3) with one dialect of standard SQL, and join across them. It runs on the JVM, as a server that clients send queries to.

## How it works

**Coordinator and workers.** A *coordinator* parses and plans each query and hands the work to *workers*, which read data in parallel and pass results between them in memory. A single-node install is a coordinator that is also its own worker.

**Catalogs and connectors.** Each file in `etc/catalog/` is a *catalog*: a name, a connector (`connector.name=iceberg`) and that connector's settings. Tables are addressed as `catalog.schema.table`. The Iceberg connector can use a REST catalog such as [Polaris](apache-polaris.md) (`iceberg.catalog.type=rest`) and reads and writes the tables' files through a file system, here S3 (`fs.native-s3.enabled=true`).

**Standard SQL.** Trino follows ANSI SQL closely: lambdas are `x -> ...` (`transform`, `filter`), casts that may fail are `try(cast(...))`, and there is no `qualify`. Its geospatial functions (`ST_Point`, `ST_Contains`, `ST_GeomFromBinary`, `geometry_union`) cover most of what PostGIS users expect.

**Memory.** Queries run in memory, within limits set from the JVM's heap. The JVM takes 80% of the container's memory by default.

**Secrets.** Catalog properties can name environment variables (`${ENV:NAME}`), and properties marked sensitive (a password, a secret key, an OAuth credential) are left out of its log.

## How we use it

Trino is the lakehouse's third engine, in the Compose profile `trino` ([ADR 0055](../../adr/0055-run-dbt-on-duckdb-against-iceberg-with-a-materialization-of-our-own.md)):

- **`trinodb/trino:484`**, single node, with one catalog, `lake`: Polaris's `capabilities` catalog as the read-only `reader` principal (OAuth2), with the reader's S3 key: Trino only queries, and Polaris refuses its writes and drops, with SeaweedFS at `http://seaweedfs:8333` and no vended credentials, since SeaweedFS has no STS ([ADR 0054](../../adr/0054-run-a-local-lakehouse-on-seaweedfs-polaris-and-postgres-in-docker-compose.md)).
- **It reads every table**: raw, staging and marts. Geometries, stored as WKB, read with `ST_GeomFromBinary`. It was also the one engine besides DuckDB that read Iceberg's format 3 geometry as written by DuckDB.
- **It was tried for dbt** (dbt-trino 1.12.0) and not chosen: its materializations work on Iceberg as they are, but every model would be rewritten in its dialect ([ADR 0055](../../adr/0055-run-dbt-on-duckdb-against-iceberg-with-a-materialization-of-our-own.md)).
- **One engine at a time** on an 8 GB machine: it uses about 1.07 GB, so `lakehouse.sh trino` stops Spark first.

## Where it lives

| What | Where |
|---|---|
| The service and its catalog | `deploy/compose/compose.yaml` (`trino`, and the `trino-lake` config) |
| Starting it, querying it | `deploy/compose/lakehouse.sh trino`, `lakehouse.sh sql '<query>'` |
| Its web UI | http://127.0.0.1:8080 (while it runs) |

```bash
deploy/compose/lakehouse.sh trino
deploy/compose/lakehouse.sh sql "select count(*) from marts.source_occurrences"
deploy/compose/lakehouse.sh sql "select ST_AsText(ST_GeomFromBinary(geometry)) from marts.source_occurrences limit 3"
deploy/compose/lakehouse.sh sql "select snapshot_id, committed_at from raw.\"mrds_deposits\$snapshots\""
```

## Things to know

- **Its Iceberg connector can't store a geometry**, so a model with one keeps it as WKB (`varbinary`).
- **The catalog's secrets are filled in by Compose** from `deploy/compose/.env`; Trino marks them sensitive, and none appeared in its log.
- **Metadata tables** are addressed with a `$`: `"table$snapshots"`, `"table$files"`, `"table$history"`.
- **No `qualify`**: filter a window function in a subquery instead.
- **`show tables` lists views too**, so the reader may list views (`VIEW_LIST`, `VIEW_READ_PROPERTIES`) as well as tables.

## Further reading

1. [Trino's concepts](https://trino.io/docs/current/overview/concepts.html): coordinators, workers, catalogs and connectors.
2. [The Iceberg connector](https://trino.io/docs/current/connector/iceberg.html), [metastores, including REST catalogs](https://trino.io/docs/current/object-storage/metastores.html), and [the S3 file system](https://trino.io/docs/current/object-storage/file-system-s3.html).
3. [Geospatial functions](https://trino.io/docs/current/functions/geospatial.html).
4. [Polaris's guide to Trino](https://polaris.apache.org/guides/trino/).
5. [dbt-trino](https://github.com/starburstdata/dbt-trino), the adapter tried in ADR 0055.
6. [The `trinodb/trino` image](https://hub.docker.com/r/trinodb/trino) and [Trino's documentation](https://trino.io/docs/current/).
