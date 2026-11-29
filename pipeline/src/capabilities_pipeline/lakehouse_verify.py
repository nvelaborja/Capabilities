"""M5's done-when check (ADR 0056): the graph built on the lakehouse is the graph built locally, and the engines read
the same tables. `capabilities lakehouse verify`, and `deploy/compose/lakehouse.sh rebuild` from an empty lakehouse."""

from __future__ import annotations

import shutil
from pathlib import Path

import duckdb
from capabilities.built import graph_dir

LOCAL_COPY = "verify-local-graph"
# Written by the comparison with history, after a build, not by it.
AFTER_THE_BUILD = ("backtest_results.parquet", "graph_gaps.parquet")


def verify(root: Path, build_dir: Path, spark: bool = False) -> dict:
    """Build locally and keep the graph, build on the lakehouse into the same build directory (so with the same
    upstream copies), compare every mart, copy the audit log, and check the engines."""
    from capabilities.built import run_build

    from .lakehouse import check_engines, publish_audit_log

    run_build(root, build_dir, "local")
    local = build_dir / LOCAL_COPY
    shutil.rmtree(local, ignore_errors=True)
    shutil.copytree(graph_dir(build_dir), local)
    manifest = run_build(root, build_dir, "lakehouse")
    return {
        "fingerprint": manifest["fingerprint"],
        "marts": compare_graphs(local, graph_dir(build_dir)),
        "audit": publish_audit_log(root),
        "engines": check_engines(root, spark=spark),
    }


def compare_graphs(expected: Path, actual: Path) -> list[dict]:
    """Each mart's Parquet file in both: the same columns with the same types, and the same rows (compared as text,
    geometries as WKT)."""
    results = []
    with duckdb.connect() as connection:
        connection.execute("load spatial")
        for path in sorted(expected.glob("*.parquet")):
            if path.name in AFTER_THE_BUILD:
                continue
            other = actual / path.name
            if not other.exists():
                results.append({"file": path.name, "same": False, "problem": "missing"})
                continue
            columns = connection.execute("describe select * from read_parquet(?)", [str(path)]).fetchall()
            other_columns = connection.execute("describe select * from read_parquet(?)", [str(other)]).fetchall()
            same_columns = [column[:2] for column in columns] == [column[:2] for column in other_columns]
            text = ", ".join(f'st_astext("{name}")' if kind.startswith("GEOMETRY") else f'"{name}"::varchar'
                             for name, kind, *_ in columns)
            only = {}
            if same_columns:
                for name, (a, b) in {"only_expected": (path, other), "only_actual": (other, path)}.items():
                    only[name] = connection.execute(
                        f"select count(*) from (select {text} from read_parquet(?) except all "
                        f"select {text} from read_parquet(?))", [str(a), str(b)]).fetchall()[0][0]
            rows = connection.execute("select count(*) from read_parquet(?)", [str(path)]).fetchall()[0][0]
            results.append({
                "file": path.name, "rows": rows, "same_columns": same_columns, **only,
                "same": same_columns and not any(only.values()),
            })
    return results
