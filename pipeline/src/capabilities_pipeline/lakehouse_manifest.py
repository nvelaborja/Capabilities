"""Which Iceberg snapshot of each raw table a build used (ADR 0054), kept beside the graph and in its manifest.

Apart from lakehouse.py, so that the build, which reads these, doesn't import PyIceberg.
"""

from __future__ import annotations

import json
from pathlib import Path

from capabilities.built import MANIFEST_FILE, graph_dir

SNAPSHOTS_FILE = "lakehouse.json"
CATALOG = "capabilities"
RAW = "raw"


def write_snapshots(build_dir: Path, fingerprint: str, published: dict[str, dict]) -> dict:
    """Which snapshot of each raw table the build with this fingerprint used; the manifest takes it in."""
    record = {"catalog": CATALOG, "fingerprint": fingerprint,
              "tables": {f"{RAW}.{name}": table["snapshot_id"] for name, table in published.items()}}
    (build_dir / SNAPSHOTS_FILE).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return record


def record_in_manifest(build_dir: Path, record: dict) -> bool:
    """Add the snapshots to the graph's manifest, if it is the manifest of the build they were published from. The
    lakehouse is written after the graph, so that a stopped lakehouse never holds the graph up (ADR 0038)."""
    path = graph_dir(build_dir) / MANIFEST_FILE
    if not path.exists():
        return False
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if manifest.get("fingerprint") != record["fingerprint"]:
        return False
    manifest["lakehouse"] = manifest_entry(record)
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return True


def manifest_entry(record: dict) -> dict:
    return {"catalog": record["catalog"], "tables": record["tables"]}


def read_snapshots(build_dir: Path, fingerprint: str) -> dict | None:
    """The snapshots recorded for a build with this fingerprint, if the lakehouse was written for it."""
    path = build_dir / SNAPSHOTS_FILE
    if not path.exists():
        return None
    record = json.loads(path.read_text(encoding="utf-8"))
    return record if record.get("fingerprint") == fingerprint else None


def compose_dir(root: Path) -> Path:
    return root / "deploy" / "compose"


def lakehouse_set_up(root: Path) -> bool:
    """Whether this machine has a lakehouse: deploy/compose/lakehouse.sh up writes its keys to .env."""
    return (compose_dir(root) / ".env").exists()
