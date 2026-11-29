"""The agents' audit log in the lakehouse (ADR 0056): an append-only copy of audit/agents.duckdb (ADR 0048).

The DuckDB file stays the record: agents write only to it, and nothing here changes it. Each publish appends the rows of
the runs that have ended since the last one, so a table's snapshots are its history of runs, and it is never rewritten.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
from pyiceberg.catalog import Catalog
from pyiceberg.exceptions import NoSuchTableError

from .agents.audit import AUDIT_FILE, TABLES, audit_dir_for

AUDIT = "audit"
# run_ends last: a run counts as copied once its end is, so a publish cut short is finished by the next.
ORDER = tuple(table for table in TABLES if table != "run_ends") + ("run_ends",)
RUNS = "capabilities.runs"


def publish_audit(root: Path, catalog: Catalog) -> dict[str, int]:
    """Append the rows of every run that has ended and isn't in the lakehouse yet. Returns the rows added, by table. A
    run still going (no end yet) waits for the next publish."""
    path = audit_dir_for(root) / AUDIT_FILE
    if not path.exists():
        return {}
    if (AUDIT,) not in catalog.list_namespaces():
        catalog.create_namespace(AUDIT)
    added = {}
    with duckdb.connect(str(path), read_only=True) as connection:
        ended = {run for (run,) in connection.execute("select distinct run_id from run_ends").fetchall()}
        for table in ORDER:
            runs = sorted(ended - copied_runs(catalog, table))
            # A run with no rows here (no calls in a run that only finds sources) is looked for again, and adds none.
            if runs and (rows := append_runs(connection, catalog, table, runs)):
                added[table] = rows
    return added


def copied_runs(catalog: Catalog, table: str) -> set[str]:
    """The runs already in a table of the copy: each table on its own, so that one cut short is completed."""
    try:
        rows = catalog.load_table(f"{AUDIT}.{table}").scan(selected_fields=("run_id",)).to_arrow()
    except NoSuchTableError:
        return set()
    return set(rows.column("run_id").to_pylist())


def append_runs(connection: duckdb.DuckDBPyConnection, catalog: Catalog, table: str, runs: list[str]) -> int:
    """One snapshot with these runs' rows, in the order they were recorded; JSON as text (Iceberg has none)."""
    # Iceberg's timestamps with a zone are UTC; DuckDB would hand Arrow the machine's zone.
    connection.execute("set TimeZone = 'UTC'")
    json_columns = [column for (column,) in connection.execute(
        "select column_name from duckdb_columns() where table_name = ? and data_type = 'JSON'", [table]).fetchall()]
    replace = f" replace ({', '.join(f'{c}::varchar as {c}' for c in json_columns)})" if json_columns else ""
    data = connection.sql(
        f"select *{replace} from {table} where run_id in (select unnest(?)) order by recorded_at", params=[runs],
    ).to_arrow_table()
    if data.num_rows == 0:
        # No rows for these runs (a run with no checks): an empty append writes a manifest list DuckDB can't read.
        return 0
    try:
        iceberg = catalog.load_table(f"{AUDIT}.{table}")
    except NoSuchTableError:
        iceberg = catalog.create_table(f"{AUDIT}.{table}", schema=data.schema)
    iceberg.append(data, snapshot_properties={RUNS: ",".join(runs)})
    return data.num_rows
