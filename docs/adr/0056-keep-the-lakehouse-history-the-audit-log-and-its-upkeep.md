# 0056. Keep the lakehouse's history, the audit log in it, and its upkeep

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

[0054](0054-run-a-local-lakehouse-on-seaweedfs-polaris-and-postgres-in-docker-compose.md) put the raw tables in the lakehouse, a snapshot per build that changed them. [0055](0055-run-dbt-on-duckdb-against-iceberg-with-a-materialization-of-our-own.md) added staging and marts, recreated each build. The platform plan's M5 is done when the M1–M4 marts and the agents' audit log build on Iceberg, and Spark and DuckDB both query the same tables. Its "learn on purpose" list also names time travel, schema evolution and compaction.

What was left:

- **The audit log** ([0048](0048-run-agents-through-claude-code-on-a-claude-subscription.md)) is an append-only DuckDB file, `audit/agents.duckdb`. It has five tables, written row by row as agents work. On 2026-11-28 it held 23 runs, with 109 calls, 870 checks and 273 outcomes.
- **Snapshots pile up.** `raw.loads` changes every build, and PyIceberg's overwrite commits two snapshots, a delete and an append. Nothing removes old files.
- **Tooling, checked on 2026-11-28:**
  - PyIceberg 0.12 can expire snapshots, but it deletes no files, and it has no compaction or orphan-file removal.
  - Spark's Iceberg procedures do all of it: `expire_snapshots`, `rewrite_data_files`, `rewrite_manifests` and `remove_orphan_files`.
  - With `prefix_listing => true`, `remove_orphan_files` lists files through the table's own S3 client, so Spark's Hadoop needs no S3 file system.
  - Spark refuses to remove orphans younger than 24 hours, which might belong to a write still going on. Procedure arguments must be literals, not expressions.
- **A build couldn't be named in the lakehouse.** Snapshots carried a build's fingerprint, but the same inputs built twice share one.
- **The download path already guards schema changes.** Each CSV dataset checks that the published columns are exactly those it expects, and a download fails if they change ([0044](0044-require-every-upstream-dataset-with-cold-backups-in-git.md)). Publishing adds a new column to the Iceberg table ([0054](0054-run-a-local-lakehouse-on-seaweedfs-polaris-and-postgres-in-docker-compose.md)).

## Decision

**The audit log gets an append-only copy in the lakehouse**, in a namespace `audit`, one Iceberg table per audit table. This happens through `capabilities lakehouse audit`, the Dagster asset `lakehouse/audit`, and `lakehouse verify`.

- Each copy appends the rows of every run that has ended and isn't in the lakehouse yet, as one snapshot per table. A run still going waits for the next copy.
- Each table is filled on its own, and `run_ends` last. So a copy cut short is finished by the next one, without doubling any table.
- JSON is kept as text, and timestamps in UTC. Nothing is rewritten, and the DuckDB file stays the record.

**Every raw snapshot names its build:** its fingerprint, and the build's load time (`capabilities.build`), which is unique.

- `raw.loads` changes every build, so its snapshots list the builds in order: `capabilities lakehouse builds`.
- A table's state at a build is its latest snapshot from that build or an earlier one.
- `capabilities lakehouse diff <before> <after>` (a fingerprint, its start, `previous` or `latest`) compares each raw table at two builds. It gives the rows added and removed (whole rows, compared as text on the columns both had), and the columns added and removed.
- Snapshots from before builds were named count as the state before history began.

**Upkeep runs through Spark, and only when asked:** `capabilities lakehouse maintain [--keep N]`, or the Dagster job `lakehouse_maintenance`.

- **Raw and audit tables:**
  - Expire snapshots by id. A raw table keeps, for each of the last N builds (default 10), the snapshot it was in at that build, so `diff` still works between them. It always keeps its current snapshot, which the manifest names. An audit table keeps its last N snapshots; it only appends, so this loses no rows.
  - Compact data files, then manifests.
- **Every table**, including staging and marts, which each build recreates: remove files older than 24 hours that no snapshot uses.

**Schema evolution follows one path**, documented in the data pipeline reference:

1. A new upstream column fails the download.
2. Taking it means adding it to the dataset's `columns` and to staging, then making a new cold backup.
3. The next publish adds it to the raw table; older snapshots read it as empty.
4. A copy taken before the column, such as an older cold backup, loads with it empty: the loader gives each raw table its dataset's current columns, so staging reads it either way, and the Iceberg table keeps it.
5. A column is dropped from the table only on purpose.

**M5's done-when check is a command:** `capabilities lakehouse verify [--spark]`. It does four things:

1. builds locally and keeps the graph;
2. builds on the lakehouse into the same build directory, so from the same upstream copies;
3. compares every mart's columns, types and rows;
4. copies the audit log, and counts every table in the catalog, in DuckDB and, with `--spark`, in Spark.

`deploy/compose/lakehouse.sh rebuild` runs it from an empty lakehouse.

## Consequences

- On 2026-11-28, `lakehouse.sh rebuild` took 108 s from nothing to M5's check passing:
  - all nine marts were the same as the local build's;
  - the whole audit log was copied;
  - the catalog, DuckDB and Spark agreed on all 50 tables (18 raw, 18 staging, 9 marts, 5 audit).
- `maintain` took about a minute over 50 tables. With three builds kept, `raw.loads` went from 8 snapshots to 3, and 11 files were deleted.
- `diff` reported a crosswalk column added for a trial: the same 7 rows, plus `trial`. When the column was taken out again, it reported the rows as changed, since the table keeps the column, now empty.
- Builds older than the ones kept are forgotten by `builds` and `diff`. They can still be rebuilt from the cold backups in git.
- Iceberg's `expire_snapshots` also expires, by default, every snapshot older than the table's maximum age (5 days) except the newest, besides the ones named. Tried on a table with that age set to 1 ms: expiring one snapshot by id removed three of four. So `maintain` passes `older_than` as the epoch, and only the named snapshots go.
- A lakehouse from before snapshots named their builds has no builds to keep, so `maintain` keeps only each raw table's current snapshot.
- Orphans younger than a day stay until a later run. Locally there is no concurrent writer, but the guard is Iceberg's and we keep it.
- Maintenance needs Spark's 1.5 GB, so it isn't part of a build.
- The audit copy holds prompts and answers, as the DuckDB file does. It stays on this machine. The reader principal can read it, like every table.
- A table dropped without purging and never recreated (a model removed, then built by a bare `dbt run`) leaves a folder no table owns. A lakehouse build purges every table in staging and marts first, so this only happens outside it.
- Seshat's `comment` took this path on 2026-11-28, with a fresh download and a new cold backup. 31 of 1,820 codings have one, and 5 of those are Seshat's placeholder `EMPTY_COMMENT`, which staging reads as none. So 26 codings carry a note. `lakehouse diff` showed the same 1,820 rows, with `comment` added. Building from the older backup, before the new one, needed the loader to add missing columns: dbt's staging asked for a column the old copy didn't have.

## Alternatives considered

- **Expire snapshots with PyIceberg.** No Spark is needed, but PyIceberg deletes no files, so the bucket wouldn't shrink until an orphan sweep, at least a day later.
- **Our own orphan sweep over the whole bucket.** It would catch folders no table owns, but deleting files by reimplementing Iceberg's own reachability is the riskiest code a lakehouse can have. Iceberg's procedure does it per table, and lakehouse builds purge what they drop.
- **Keep the last N snapshots** (`retain_last`). An overwrite commits two snapshots, and an unchanged table may hold one for many builds. Counting snapshots keeps neither a number of builds nor the snapshots those builds were in.
- **Name builds by fingerprint alone.** The same inputs built twice would be one build, and a table's state at the first would be ambiguous.
- **Copy the audit log row by row, by time.** Rows recorded in the same instant could be missed or doubled. Copying whole ended runs can't do either.
- **Move the audit log into Iceberg and drop the DuckDB file.** Agents would then need the lakehouse to run, which [0048](0048-run-agents-through-claude-code-on-a-claude-subscription.md) doesn't require.
- **Run maintenance after every build.** That needs Spark running for every build, on a machine with room for one engine at a time.
