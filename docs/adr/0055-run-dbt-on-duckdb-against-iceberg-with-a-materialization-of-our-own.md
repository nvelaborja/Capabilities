# 0055. Run dbt on DuckDB against Iceberg, with a materialization of our own

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

[0033](0033-build-a-python-data-platform-around-the-graph.md) said the build would move to Iceberg without rewriting the models, and that the dbt adapter for Iceberg would be chosen after a short trial. [0054](0054-run-a-local-lakehouse-on-seaweedfs-polaris-and-postgres-in-docker-compose.md) runs the lakehouse locally, with the raw tables in it. This slice moves staging and marts there too. The app still reads the exported artifact ([0038](0038-serve-the-app-from-a-built-graph-artifact.md)), so a build on the lakehouse must write the same files.

The models are written in DuckDB's SQL. They use list lambdas, `qualify`, `select * replace`, `union all by name`, struct literals, `json_object`, and the spatial extension: `ST_Point`, `ST_Contains`, `ST_Union_Agg`, `ST_GeomFromWKB` and `ST_AsGeoJSON` ([0052](0052-give-profiles-a-cliopatria-place-and-years-and-find-their-sources-on-the-map.md)).

**The trial (2026-11-28)** ran three models on each engine, against the lakehouse's Polaris catalog:

- `stg_mrds__deposits`: lists from text;
- `stg_cliopatria__polities`: geometry;
- `source_occurrences`: the largest mart, spatial, with four staging models behind it.

| | dbt-duckdb 1.11.1 | dbt-spark 1.11.1 | dbt-trino 1.12.0 |
|---|---|---|---|
| Engine | DuckDB 2.0.1, Iceberg extension | Spark 4.1.4 through Spark Connect (`method: session` with `SPARK_REMOTE`), Iceberg 1.12.0 | Trino 484, Iceberg connector |
| License | Apache-2.0 | Apache-2.0 | Apache-2.0 |
| The models | Unchanged | Rewritten: lambdas as `x -> ...`, `split` | Rewritten: lambdas as `x -> ...`, `split`, `try(cast(...))` |
| Spatial | All of it | Five functions only (`st_asbinary`, `st_geomfromwkb`, `st_geogfromwkb`, `st_setsrid`, `st_srid`); no `ST_Point`, `ST_Contains` or `ST_Union_Agg` without Apache Sedona | `ST_Point`, `ST_Contains`, `geometry_union`, `json_object` |
| Other gaps found | | No `qualify`, `select * replace`, `union all by name` or `json_object` | No `qualify` |
| dbt's materializations | Fail: see below | Work (`create or replace table` on Iceberg) | Work |
| Time, the two staging models (first run, second) | about 2 s | 18 s, 10 s | 16 s, 11 s |
| Memory beside the core services | none (in-process) | the container: 420 MB at start, 740 MB after use | the container: 1.07 GB |
| Same rows as the local build | yes | yes | yes |

**dbt v2** (the Fusion engine) has a built-in DuckDB adapter and `catalogs.yml` for Iceberg REST catalogs. But v2 is proprietary to dbt Labs, under its Product Licensing Agreement, and this project uses only software whose license it can check and follow ([0037](0037-license-the-project-for-non-commercial-use-only.md)). It wasn't tried.

**What DuckDB's Iceberg support does and doesn't do**, found in the trial:

- It creates, drops and renames tables, and creates views, in a REST catalog. Lists, structs and timestamps with a zone round-trip.
- It doesn't support `CREATE OR REPLACE` or `ALTER VIEW`.
- It can't commit a transaction that mixes a table's data with a rename or drop ("cannot commit this transaction atomically"). dbt's table materialization does exactly that: it builds `<model>__dbt_tmp`, then renames.
- Iceberg has no JSON type.
- A geometry needs Iceberg's format 3, which DuckDB writes (`with ('format-version' = '3')`). Trino 484 reads it as a geometry. Spark 4.1 refuses DuckDB's coordinate reference system, even with its geospatial feature enabled. PyIceberg 0.12 can't load the table at all ("Could not parse geometry(OGC:CRS84)").
- `DELETE` and `TRUNCATE` write position-delete files and keep every old data file live. Replacing a model's rows each build would add a full copy of the table each time.
- `DROP TABLE` doesn't ask the catalog to purge, so the dropped table's files stay in the bucket.
- dbt-duckdb prefixes custom schema names with the target's (`main_staging`), as in dbt-duckdb #754.

## Decision

**dbt runs on DuckDB against Iceberg**, through dbt-duckdb, with the models unchanged. A second target in `profiles.yml`, `lakehouse`, attaches the Polaris catalog as `lake`, as the pipeline principal ([0054](0054-run-a-local-lakehouse-on-seaweedfs-polaris-and-postgres-in-docker-compose.md)). Its keys come from `deploy/compose/.env` into the build's environment. `local`, the DuckDB warehouse, stays the default.

**A materialization of our own, `iceberg_table`** (`pipeline/dbt/macros/iceberg.sql`), puts each staging model and mart in the catalog as `lake.<layer>.<model>`:

- **The Iceberg table holds types every engine reads.** JSON is kept as text, and geometries as WKB bytes, in a format 2 table.
- **A DuckDB view of the model's name gives the types back** (`::json`, `::geometry`). So `ref()` gives the next model exactly what the local build's views give it, and dbt's tests run on the same types.
- **The table is dropped and created again each build**, each step in its own commit. Before dbt runs, the build purges staging and marts through the catalog, since DuckDB's drop leaves files behind. A model's history is its inputs' history: the raw tables keep their snapshots, and the manifest names them ([0054](0054-run-a-local-lakehouse-on-seaweedfs-polaris-and-postgres-in-docker-compose.md)).
- **Each mart is also written to `graph/<mart>.parquet`** (`artifact: true`), as the local target's external materialization writes it: geometries as geometries, JSON as JSON, and an empty table as one row of nulls.
- **Each layer is its own namespace on the lakehouse**, named after the model's folder (`staging`, `marts`) by `generate_schema_name`, not set as a custom schema: dbt-duckdb would prefix it (`main_staging`), and dagster-dbt would put it in every asset's key, locally too.

**How to build on the lakehouse:**

- From the command line: `capabilities build --lakehouse`. It loads the raw tables into DuckDB, publishes them to Iceberg, clears staging and marts, runs `dbt build --target lakehouse`, and writes the manifest with `"target": "lakehouse"`.
- In Dagster: `CAPABILITIES_DBT_TARGET=lakehouse`. The raw step then does the publishing and clearing, and the dbt resource uses the lakehouse target.

**Two models changed, for determinism, not for Iceberg.** The lakehouse reads rows in a different order from the warehouse, and that exposed two results in `profile_areas` that depended on row order:

- `st_union_agg` puts the union's vertices in the order its parts arrive. It now takes them in a fixed order.
- `arg_max(wikidata, row_to_year)` had ties when two of a polity's rows end in the same year. They are now broken by name and then by item.

**Trino stays as a third engine**, in the Compose profile `trino` (`lakehouse.sh trino`, `lakehouse.sh sql '<query>'`). It only queries, so it connects as the read-only `reader`, with the reader's S3 key: Polaris refuses its writes and drops. Since Trino lists views with the tables, the reader may list views too ([0054](0054-run-a-local-lakehouse-on-seaweedfs-polaris-and-postgres-in-docker-compose.md)).

## Consequences

- On 2026-11-28 the whole project (190 models and tests) built on the lakehouse in about 35 s, against 23 s locally, using 560 MB of memory. As a Dagster run it took 82 s. All nine marts, read back from `graph/`, had the same column types and the same rows as the local build's. So did the build through Dagster.
- `capabilities lakehouse check --spark` read all 45 tables (18 raw, 18 staging, 9 marts) with the same row counts in the catalog, DuckDB and Spark. Spark reads the geometries with `st_geomfromwkb`, and Trino with `ST_GeomFromBinary`.
- Staging and marts in the lakehouse have one snapshot each: a build replaces them. To see what a past build made, rebuild it from the raw snapshots its manifest names. That is reproducible, since the models are deterministic, now more so.
- From an empty stack, `lakehouse.sh up` and `build --lakehouse` took 60 s. Between builds, the bucket keeps one copy of each model: staging in 63 files (10 MB), marts in 36 (4 MB). The raw tables add a snapshot when they change, and `raw.loads` changes every build. Expiring old snapshots and removing orphaned files is slice 5c.
- Reading geometries outside DuckDB needs a WKB function. When Spark and PyIceberg read DuckDB's format 3 geometry, a later ADR can move the tables to format 3 and drop the casts.
- dbt's views in DuckDB live in `build/lakehouse.duckdb`. They point at the catalog, so that file means nothing without the lakehouse.
- The local target is unchanged: CI, the tests and `capabilities build` still need no Docker. Tests can't reach a catalog, so they check the lakehouse target's wiring, the purge (on PyIceberg's SQL catalog), and its failure without a lakehouse. The materialization itself is checked by building on the lakehouse and comparing the artifact.
- Trino's memory (about 1.07 GB) means one engine at a time on 8 GB: `lakehouse.sh spark` stops Trino, and `lakehouse.sh trino` stops Spark.

## Alternatives considered

- **dbt-spark through Spark Connect.** Its materializations work on Iceberg as they are, but every model would be rewritten in Spark's SQL. Spark 4.1 also lacks the spatial functions the marts need, without adding Apache Sedona. It would take two dialects or one rewrite, for a slower build.
- **dbt-trino.** It is the most complete Iceberg engine of the three, it has spatial functions, and its materializations work as they are. But every model would be rewritten. Trino has no `qualify`, and its Iceberg connector can't store a geometry. It also needs a 1 GB service running for every build.
- **dbt v2 with `catalogs.yml`.** Its license is proprietary.
- **Format 3 geometry in Iceberg.** No casts are needed, and Trino reads it. But Spark 4.1 and PyIceberg 0.12 can't, and the lakehouse is meant to be read by every engine ([0033](0033-build-a-python-data-platform-around-the-graph.md)).
- **Replace each model's rows instead of the table** (delete and insert, one snapshot each). This keeps the model's own history. But DuckDB's deletes keep every old data file live, so each build adds a full copy of every model until something compacts them.
- **Casting JSON and geometry columns where they are used**, instead of a typed view. Nineteen JSON columns flow through the models, so many models would change for the lakehouse alone.
- **Staging as DuckDB views over the raw Iceberg tables, and only marts in Iceberg.** It's simpler, but staging is what 0033 and the platform plan put in the lakehouse, and other engines couldn't read it.
