"""Keeping the lakehouse's tables small (ADR 0056): Iceberg's maintenance procedures, run through Spark Connect.

Every write adds files and a snapshot, and nothing is deleted until a snapshot is expired. So, table by table:

  expire_snapshots     forget old snapshots, and delete the files only they used. A raw table keeps, for each of the
                       last builds, the snapshot it was in at that build (so `lakehouse diff` still works between
                       them), and its current one, which the manifest names. An audit table keeps its last snapshots:
                       it only appends, so expiring loses no rows.
  rewrite_data_files   compact small data files into bigger ones (the audit log appends a few rows a run).
  rewrite_manifests    the same for the manifests that list them.
  remove_orphan_files  delete files in the table's folder that no snapshot uses: left by a write cut short, or by a
                       table dropped without purging (DuckDB's drop, a bare `dbt run` on the lakehouse target).

Raw and audit tables get all four. Staging and marts are recreated by every build, so they have one snapshot; they
get only the orphan sweep. PyIceberg 0.12 can expire snapshots but deletes no files, and has none of the others: Spark
is what does it. Started by hand only (`capabilities lakehouse maintain`, the `lakehouse_maintenance` job).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from pyiceberg.catalog import Catalog

from .lakehouse_history import builds, snapshot_at
from .lakehouse_manifest import RAW

KEEP_BUILDS = 10
# Iceberg refuses less: a file younger than this may belong to a write still going on.
ORPHAN_AGE = timedelta(hours=24)
HISTORY = (RAW, "audit")
REBUILT = ("staging", "marts")
SPARK_CATALOG = "lake"


def maintain(catalog: Catalog, session, keep: int = KEEP_BUILDS, now: datetime | None = None) -> list[dict]:
    """Run the procedures on every table, keeping `keep` builds of history, and return what each did: snapshots
    before and after, files rewritten and removed."""
    now = now or datetime.now(timezone.utc)
    kept_builds = builds(catalog)[-keep:]
    done = []
    for namespace in HISTORY + REBUILT:
        if (namespace,) not in catalog.list_namespaces():
            continue
        for identifier in sorted(catalog.list_tables(namespace)):
            name = ".".join(identifier)
            before = len(catalog.load_table(identifier).snapshots())
            result = {"table": name, "snapshots_before": before}
            if namespace in HISTORY:
                table = catalog.load_table(identifier)
                result |= expire(session, name, expired_snapshots(table, namespace, kept_builds, keep))
                result |= compact(session, name)
            result["orphans_removed"] = remove_orphans(session, name, now - ORPHAN_AGE)
            result["snapshots_after"] = len(catalog.load_table(identifier).snapshots())
            done.append(result)
    return done


def expired_snapshots(table, namespace: str, kept_builds: list, keep: int) -> list[int]:
    """The snapshots to forget: a raw table's that no kept build was in, an audit table's older than its last `keep`."""
    current = table.current_snapshot()
    snapshots = table.snapshots()
    if namespace == RAW:
        kept = {snapshot_at(table, build) for build in kept_builds}
    else:
        kept = {snapshot.snapshot_id for snapshot in snapshots[-keep:]}
    kept.add(current.snapshot_id if current else None)
    return [snapshot.snapshot_id for snapshot in snapshots if snapshot.snapshot_id not in kept]


# Iceberg also expires, by default, every snapshot older than the table's maximum age (5 days) but the newest, besides
# the ones named: that would forget the snapshots kept for older builds. Nothing is older than the epoch.
NO_AGE_LIMIT = datetime(1970, 1, 1, tzinfo=timezone.utc)


def expire(session, table: str, snapshot_ids: list[int]) -> dict:
    if not snapshot_ids:
        return {"files_deleted": 0}
    expired = run(session, expire_sql(table, snapshot_ids))[0]
    return {"files_deleted": sum(value for key, value in expired.asDict().items() if key.startswith("deleted_"))}


def compact(session, table: str) -> dict:
    compacted = call(session, "rewrite_data_files", table)[0]
    manifests = call(session, "rewrite_manifests", table)[0]
    return {
        "data_files_rewritten": compacted["rewritten_data_files_count"],
        "data_files_added": compacted["added_data_files_count"],
        "manifests_rewritten": manifests["rewritten_manifests_count"],
    }


def remove_orphans(session, table: str, older_than: datetime) -> int:
    # Listing through the table's own S3 client: Spark's Hadoop has no S3 file system in this image, and needs none.
    return len(call(session, "remove_orphan_files", table, older_than=older_than, prefix_listing=True))


def expire_sql(table: str, snapshot_ids: list[int]) -> str:
    """Expire exactly these snapshots, and none for their age."""
    return procedure_sql("expire_snapshots", table, older_than=NO_AGE_LIMIT, snapshot_ids=snapshot_ids)


def call(session, procedure: str, table: str, **arguments):
    return run(session, procedure_sql(procedure, table, **arguments))


def run(session, sql: str):
    return session.sql(sql).collect()


def procedure_sql(procedure: str, table: str, **arguments) -> str:
    """CALL lake.system.<procedure>(table => ..., ...). Spark takes only literals as arguments, not expressions."""
    rendered = [f"table => '{table}'"] + [f"{key} => {literal(value)}" for key, value in arguments.items()]
    return f"call {SPARK_CATALOG}.system.{procedure}({', '.join(rendered)})"


def literal(value) -> str:
    if isinstance(value, list):
        return f"array({', '.join(literal(item) for item in value)})"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return f"TIMESTAMP '{value.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')}'"
    return str(value)
