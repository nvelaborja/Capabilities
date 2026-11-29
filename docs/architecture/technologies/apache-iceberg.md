# Apache Iceberg

## What it is

Apache Iceberg is an open *table format*: a way of laying out a table's files on object storage, plus metadata files that say which data files make up the table, so that many engines can read and write the same table safely. A table is Parquet files plus Iceberg's metadata. There is no Iceberg server: the format is the contract, and a *catalog* records where each table's current metadata is.

## How it works

**Files, then metadata about files.** The rows live in ordinary [Parquet](parquet.md) files. Above them sits a tree of metadata:

- A *manifest* (Avro) lists data files, with each file's row count and each column's lower and upper bounds, so an engine can skip files that can't match a filter.
- A *manifest list* (Avro) lists the manifests that make up one version of the table.
- A *metadata file* (`*.metadata.json`) holds the table's schema, its partition spec, and every *snapshot*. Each snapshot points to one manifest list.

**Snapshots.** Every write (append, overwrite, delete) makes a new snapshot and a new metadata file; nothing already written is changed. The table's current state is whichever metadata file the catalog points to, and committing a write is one atomic swap of that pointer. Two writers can't both win: the second one's swap fails and it retries on top of the first.

**Time travel.** Old snapshots stay until they are expired, so you can read the table as it was: `scan(snapshot_id=...)` in PyIceberg, `select ... version as of <id>` in Spark. A snapshot also carries a *summary*: what the operation was, how many rows and files it added, and any properties the writer put there.

**Schema evolution.** Columns are tracked by id, not by name or position. Adding, renaming, dropping or widening a column changes only the metadata. Old data files are never rewritten: a file written before a column existed reads as null in that column.

**Partitioning, hidden.** A table can be partitioned by a transform of a column (`day(ts)`, `bucket(16, id)`, the value itself), and the partition values are kept in metadata. Queries filter on the column as usual, and the engine prunes partitions itself. You never write a partition column into your SQL.

**Catalogs.** A catalog maps `namespace.table` to the current metadata file, and is where the atomic swap happens. Iceberg defines a REST protocol for catalogs, so any engine that speaks it can use any catalog that serves it ([Apache Polaris](apache-polaris.md) is one).

**Maintenance.** Snapshots and small files pile up. Iceberg has routines to *expire* old snapshots (then their files can go), *compact* small files into bigger ones, and remove *orphan* files that no snapshot references.

## How we use it

The build's raw tables are copied into Iceberg after each build, when the local lakehouse is running ([ADR 0054](../../adr/0054-run-a-local-lakehouse-on-seaweedfs-polaris-and-postgres-in-docker-compose.md)). The DuckDB file stays the build's default ([ADR 0033](../../adr/0033-build-a-python-data-platform-around-the-graph.md)); the lakehouse is a second home for the same data, that any engine can read.

- **One table per raw table**, in the `raw` namespace: `raw.mrds_deposits`, `raw.cliopatria_polities` and so on. JSON documents are kept as text, timestamps in UTC, and Cliopatria's polygons as their WKB bytes.
- **A snapshot per build that changed the table.** Each snapshot's summary carries the build's input fingerprint and a hash of the table's content. A table that didn't change gets no new snapshot.
- **The manifest records the snapshots.** `build/graph/manifest.json` gets a `lakehouse` entry with each raw table's snapshot id, so you can tell which data a build used, and read it again.
- **Schema evolution happens on its own.** If an upstream dataset grows a column, the next publish adds it to the table's schema (PyIceberg's `union_by_name`) before writing. Old snapshots still read.
- **Written with PyIceberg**, the Python implementation: no JVM, and the tests run it against its SQL catalog (SQLite and local files) with no server.
- **Staging and marts too**, with `capabilities build --lakehouse` ([ADR 0055](../../adr/0055-run-dbt-on-duckdb-against-iceberg-with-a-materialization-of-our-own.md)): dbt on DuckDB writes each model as an Iceberg table, JSON as text and geometries as WKB, and recreates it each build. Unlike the raw tables, they keep no history of their own: their history is the raw snapshots the manifest names.
- **The agents' audit log** has an append-only copy in the `audit` namespace: each copy appends the runs that ended since the last ([ADR 0056](../../adr/0056-keep-the-lakehouse-history-the-audit-log-and-its-upkeep.md)).
- **Time travel by build.** Each raw snapshot names the build that wrote it (`capabilities.build`). `capabilities lakehouse builds` lists them and `lakehouse diff previous latest` compares the raw tables at two builds: rows added and removed, columns added and removed.
- **Maintenance** by hand, through Spark: `capabilities lakehouse maintain` expires snapshots (keeping those of the last 10 builds), compacts small files, and removes orphans older than a day.
- **Read by three engines.** DuckDB's Iceberg extension, Spark and Trino read the same tables through Polaris (`capabilities lakehouse check --spark`, `lakehouse.sh sql`).

## Where it lives

| What | Where |
|---|---|
| Writing raw tables, the catalog connection, the engine check | `pipeline/src/capabilities_pipeline/lakehouse.py` |
| Snapshot ids beside the graph and in the manifest | `pipeline/src/capabilities_pipeline/lakehouse_manifest.py`, `build/lakehouse.json` |
| The Dagster asset | `lakehouse/raw` in `pipeline/src/capabilities_pipeline/assets.py` |
| Tests | `pipeline/tests/test_lakehouse.py` |

```bash
deploy/compose/lakehouse.sh up            # the stack, with the catalog set up
uv run capabilities build
uv run capabilities lakehouse publish     # a snapshot for each raw table that changed
uv run capabilities lakehouse status      # rows, snapshots, last written
```

```python
from pathlib import Path
from capabilities_pipeline.lakehouse import Principal, connect, read_env

catalog = connect(Principal.from_env(read_env(Path(".")), "reader"))
table = catalog.load_table("raw.mrds_deposits")
for snapshot in table.snapshots():
    print(snapshot.snapshot_id, snapshot.summary.additional_properties.get("capabilities.fingerprint"))
old = table.scan(snapshot_id=table.snapshots()[0].snapshot_id).to_arrow()   # time travel
```

## Things to know

- **An empty table gets no snapshot.** PyIceberg writes an empty append as a manifest list with no entries, and DuckDB's reader rejects that file ("Invalid Avro file block count"). So a table that has always been empty stays without a snapshot; every engine reads that as empty.
- **Iceberg has no JSON type.** JSON columns are cast to text when published.
- **Timestamps with a zone are UTC.** The publisher sets DuckDB's `TimeZone` to UTC before handing rows to Arrow; otherwise PyIceberg refuses the machine's zone.
- **Overwrite, not append.** A raw table holds one build's input, so a changed table is overwritten; its history is in its snapshots.
- **Format 3 geometry doesn't travel yet.** DuckDB writes it and Trino reads it, but Spark 4.1 rejects DuckDB's coordinate reference system and PyIceberg 0.12 can't load the table (November 2026). So geometries are stored as WKB in format 2 tables.
- **DuckDB deletes with position-delete files**, keeping old data files live; and its `DROP TABLE` doesn't purge. So the build recreates models rather than replacing their rows, and purges them through the catalog first.
- **PyIceberg's `expire_snapshots` forgets snapshots but deletes no files**, and PyIceberg 0.12 has no compaction or orphan removal; Spark's procedures do all of it.
- **An overwrite is two snapshots** in PyIceberg (a delete, then an append), so counting snapshots doesn't count builds: maintenance keeps snapshots by build instead.
- **A column a dataset stops publishing stays in the table**, empty from then on, so older snapshots still read; dropping it is a deliberate change.
- **Partitioning is left for later.** The largest raw table, MRDS, is 304,632 rows: small enough that partitioning wouldn't pay yet.

## Further reading

1. [Iceberg's terms](https://iceberg.apache.org/terms/): snapshots, manifests and the rest, in one page.
2. [Schema evolution](https://iceberg.apache.org/docs/latest/evolution/) and [maintenance](https://iceberg.apache.org/docs/latest/maintenance/) in the Iceberg docs.
3. [PyIceberg](https://py.iceberg.apache.org/), its [API](https://py.iceberg.apache.org/api/) and [configuration](https://py.iceberg.apache.org/configuration/).
4. [The REST catalog spec](https://iceberg.apache.org/rest-catalog-spec/): what every engine says to a catalog.
5. [DuckDB's Iceberg extension](https://duckdb.org/docs/stable/core_extensions/iceberg/overview) and [its REST catalogs](https://duckdb.org/docs/stable/core_extensions/iceberg/iceberg_rest_catalogs).
6. [The table spec](https://iceberg.apache.org/spec/), when you want the details.
