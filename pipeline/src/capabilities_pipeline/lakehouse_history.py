"""The builds the lakehouse remembers, and what changed in the raw tables between two of them (ADR 0056): time travel.

Every snapshot of a raw table says which build wrote it, and that build's fingerprint (lakehouse.py). raw.loads changes
every build, so its snapshots are the builds, in order. A table that didn't change in a build kept its earlier snapshot,
so its state at a build is its latest snapshot written by that build or an earlier one. Builds older than the snapshots
kept (lakehouse_maintenance.py) are forgotten.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

import duckdb
import pyarrow as pa
from pyiceberg.catalog import Catalog
from pyiceberg.table import Table

from .lakehouse_manifest import RAW

FINGERPRINT = "capabilities.fingerprint"
BUILD = "capabilities.build"
LOADS = f"{RAW}.loads"


class HistoryError(Exception):
    """A build the lakehouse doesn't remember, or names more than one."""


@dataclass(frozen=True)
class Build:
    id: str  # when it loaded its inputs
    fingerprint: str
    written_at: datetime


def builds(catalog: Catalog) -> list[Build]:
    """Every build whose raw tables are in the lakehouse, oldest first."""
    found = {}
    for snapshot in catalog.load_table(LOADS).snapshots():
        tags = tags_of(snapshot)
        # An overwrite commits two snapshots, a delete and an append, both tagged with the build: one build.
        if tags.get(BUILD):
            found[tags[BUILD]] = Build(tags[BUILD], tags.get(FINGERPRINT, ""),
                                       datetime.fromtimestamp(snapshot.timestamp_ms / 1000, timezone.utc))
    return sorted(found.values(), key=lambda build: build.id)


def tags_of(snapshot) -> dict[str, str]:
    return snapshot.summary.additional_properties if snapshot.summary else {}


def find_build(history: list[Build], name: str) -> Build:
    """A build by its fingerprint or the start of it, or `latest` / `previous`. The same inputs built twice are two
    builds with one fingerprint: the later one is meant."""
    if name in ("latest", "previous"):
        index = -1 if name == "latest" else -2
        if len(history) < -index:
            raise HistoryError(f"The lakehouse remembers {len(history)} build(s); there is no {name} one.")
        return history[index]
    matches = {build.fingerprint for build in history if build.fingerprint.startswith(name)}
    if not matches:
        raise HistoryError(f"No build in the lakehouse starts with {name}: see `capabilities lakehouse builds`.")
    if len(matches) > 1:
        raise HistoryError(f"{name} starts {len(matches)} builds' fingerprints: give more of it.")
    return [build for build in history if build.fingerprint in matches][-1]


def snapshot_at(table: Table, build: Build) -> int | None:
    """The table's snapshot as that build left it: the latest one written by that build or an earlier one. Builds are
    named by when they loaded their inputs, so they sort in the order they ran."""
    # A snapshot from before snapshots named their build sorts first (""): it is the table as it was before them. Within
    # a build, the last by sequence number, which only grows: an overwrite's delete and append can share a millisecond.
    written = [(tags_of(snapshot).get(BUILD, ""), snapshot.sequence_number or 0, snapshot.snapshot_id)
               for snapshot in table.snapshots()]
    earlier = [snapshot for snapshot in written if snapshot[0] <= build.id]
    return max(earlier)[2] if earlier else None


def diff(catalog: Catalog, before_name: str, after_name: str, tables: list[str] | None = None,
         examples: int = 3) -> dict:
    """What changed in each raw table between two builds: rows added and removed (whole rows, compared as text), and
    columns added or removed. Tables that didn't change are left out."""
    history = builds(catalog)
    before, after = find_build(history, before_name), find_build(history, after_name)
    changes = []
    for identifier in sorted(catalog.list_tables(RAW)):
        name = ".".join(identifier)
        if name == LOADS or (tables and identifier[-1] not in tables and name not in tables):
            continue
        table = catalog.load_table(identifier)
        old, new = snapshot_at(table, before), snapshot_at(table, after)
        if old == new:
            continue
        changes.append({"table": name, **compare(table, old, new, examples)})
    return {"before": before, "after": after, "tables": changes}


def compare(table: Table, old: int | None, new: int | None, examples: int) -> dict:
    old_rows, new_rows = rows_at(table, old), rows_at(table, new)
    old_columns, new_columns = old_rows.schema.names, new_rows.schema.names
    common = [column for column in new_columns if column in old_columns]
    with duckdb.connect() as connection:
        connection.register("old_rows", old_rows)
        connection.register("new_rows", new_rows)
        text = ", ".join(f'"{column}"::varchar as "{column}"' for column in common)
        added = connection.sql(f"select {text} from new_rows except all select {text} from old_rows")
        removed = connection.sql(f"select {text} from old_rows except all select {text} from new_rows")
        return {
            "rows_before": old_rows.num_rows,
            "rows_after": new_rows.num_rows,
            "added": added.count("*").fetchall()[0][0],
            "removed": removed.count("*").fetchall()[0][0],
            "columns_added": [column for column in new_columns if column not in old_columns],
            "columns_removed": [column for column in old_columns if column not in new_columns],
            "added_examples": added.limit(examples).fetchall(),
            "removed_examples": removed.limit(examples).fetchall(),
            "compared_columns": common,
        }


def rows_at(table: Table, snapshot_id: int | None) -> pa.Table:
    """The table's rows at a snapshot, with that snapshot's own columns; none before it was first written."""
    if snapshot_id is None:
        return table.schema().as_arrow().empty_table()
    scan = table.scan(snapshot_id=snapshot_id)
    schema = table.schemas()[table.snapshot_by_id(snapshot_id).schema_id]
    return scan.to_arrow().select([field.name for field in schema.fields])
