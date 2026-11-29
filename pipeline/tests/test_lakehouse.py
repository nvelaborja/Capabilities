"""The lakehouse (ADR 0054), against PyIceberg's SQL catalog on SQLite and local files: the same Iceberg tables Polaris
holds, with no server. The Compose stack itself is checked by `capabilities lakehouse check`, not here."""

import json
import shutil
import socket

import duckdb
import pyarrow as pa
import pytest
from dagster import AssetKey
from pyiceberg.catalog.sql import SqlCatalog

from capabilities.built import MANIFEST_FILE, graph_dir
from capabilities_pipeline.lakehouse import (CONTENT, DERIVED, FINGERPRINT, LakehouseError, Principal, publish_raw,
                                             purge_tables, read_env, spark_session)
from capabilities_pipeline.lakehouse_manifest import read_snapshots, record_in_manifest, write_snapshots

LAKEHOUSE_RAW = AssetKey(["lakehouse", "raw"])


@pytest.fixture
def catalog(tmp_path):
    return SqlCatalog("test", uri=f"sqlite:///{tmp_path / 'catalog.db'}", warehouse=f"file://{tmp_path / 'warehouse'}")


@pytest.fixture
def warehouse():
    """A DuckDB raw schema like the build's: text, a JSON document, a timestamp with a zone, WKB bytes, an empty table."""
    connection = duckdb.connect()
    connection.execute("create schema raw")
    connection.execute("create table raw.deposits as select * from (values ('1', 'Copper'), ('2', 'Tin')) t(id, name)")
    connection.execute("create table raw.documents (id varchar, document json)")
    connection.execute("""insert into raw.documents values ('steel', '{"id": "steel", "inputs": ["iron"]}')""")
    connection.execute("create table raw.loads (fingerprint varchar, loaded_at timestamptz)")
    connection.execute("insert into raw.loads values ('abc', '2026-11-28 09:00:00-08')")
    connection.execute("create table raw.polities (name varchar, geometry blob)")
    connection.execute("insert into raw.polities values ('Egypt', '\\x01\\x03'::blob)")
    connection.execute("create table raw.reports (number varchar)")
    return connection


def rows(catalog, identifier, snapshot_id=None):
    return catalog.load_table(identifier).scan(snapshot_id=snapshot_id).to_arrow().to_pylist()


class TestPublishingRawTables:
    def test_every_raw_table_becomes_an_iceberg_table_with_its_rows(self, warehouse, catalog):
        published = publish_raw(warehouse, catalog, "fingerprint-1")
        tables = sorted(name for (name,) in warehouse.execute(
            "select table_name from duckdb_tables() where schema_name = 'raw'").fetchall())
        assert sorted(published) == tables
        assert sorted(name for _, name in catalog.list_tables("raw")) == tables
        for name in tables:
            count = warehouse.execute(f"select count(*) from raw.{name}").fetchall()[0][0]
            assert published[name]["rows"] == count == len(rows(catalog, f"raw.{name}"))

    def test_json_becomes_text_timestamps_utc_and_geometry_its_wkb_bytes(self, warehouse, catalog):
        publish_raw(warehouse, catalog, "fingerprint-1")
        # Iceberg has no JSON type; the document is kept whole, as text.
        assert json.loads(rows(catalog, "raw.documents")[0]["document"]) == {"id": "steel", "inputs": ["iron"]}
        assert rows(catalog, "raw.loads")[0]["loaded_at"].isoformat() == "2026-11-28T17:00:00+00:00"
        assert rows(catalog, "raw.polities")[0]["geometry"] == b"\x01\x03"

    def test_each_snapshot_carries_the_builds_fingerprint(self, warehouse, catalog):
        published = publish_raw(warehouse, catalog, "fingerprint-1")
        snapshot = catalog.load_table("raw.deposits").current_snapshot()
        assert snapshot.snapshot_id == published["deposits"]["snapshot_id"]
        assert snapshot.summary.additional_properties[FINGERPRINT] == "fingerprint-1"
        assert snapshot.summary.additional_properties[CONTENT]

    def test_an_unchanged_table_gets_no_new_snapshot(self, warehouse, catalog):
        first = publish_raw(warehouse, catalog, "fingerprint-1")
        second = publish_raw(warehouse, catalog, "fingerprint-2")
        assert not any(table["written"] for table in second.values())
        assert {name: t["snapshot_id"] for name, t in second.items()} == {
            name: t["snapshot_id"] for name, t in first.items()}
        assert len(catalog.load_table("raw.deposits").snapshots()) == 1

    def test_a_changed_table_gets_a_snapshot_and_the_old_one_can_still_be_read(self, warehouse, catalog):
        first = publish_raw(warehouse, catalog, "fingerprint-1")
        warehouse.execute("insert into raw.deposits values ('3', 'Iron')")
        second = publish_raw(warehouse, catalog, "fingerprint-2")
        written = sorted(name for name, table in second.items() if table["written"])
        assert written == ["deposits"]
        assert len(rows(catalog, "raw.deposits")) == 3
        # Time travel: the first build's rows, by the snapshot it recorded.
        assert len(rows(catalog, "raw.deposits", first["deposits"]["snapshot_id"])) == 2

    def test_a_new_upstream_column_is_added_to_the_schema_not_rewritten(self, warehouse, catalog):
        first = publish_raw(warehouse, catalog, "fingerprint-1")
        warehouse.execute("alter table raw.deposits add column country varchar default 'Peru'")
        publish_raw(warehouse, catalog, "fingerprint-2")
        table = catalog.load_table("raw.deposits")
        assert [field.name for field in table.schema().fields] == ["id", "name", "country"]
        assert {row["country"] for row in rows(catalog, "raw.deposits")} == {"Peru"}
        # The old snapshot reads with the column empty: its files were never rewritten.
        old = rows(catalog, "raw.deposits", first["deposits"]["snapshot_id"])
        assert len(old) == 2 and {row.get("country") for row in old} == {None}

    def test_an_empty_table_has_no_snapshot_until_it_has_rows(self, warehouse, catalog):
        # PyIceberg would write an empty manifest list, which DuckDB's Iceberg reader can't read.
        published = publish_raw(warehouse, catalog, "fingerprint-1")
        assert published["reports"] == {"snapshot_id": None, "rows": 0, "written": False}
        assert catalog.load_table("raw.reports").current_snapshot() is None
        warehouse.execute("insert into raw.reports values ('12')")
        assert publish_raw(warehouse, catalog, "fingerprint-2")["reports"]["written"]
        assert len(rows(catalog, "raw.reports")) == 1


class TestRecordingSnapshots:
    def test_the_snapshots_are_read_back_only_for_the_same_inputs(self, tmp_path):
        record = write_snapshots(tmp_path, "fingerprint-1", {"deposits": {"snapshot_id": 7, "rows": 2, "written": True}})
        assert record["tables"] == {"raw.deposits": 7}
        assert read_snapshots(tmp_path, "fingerprint-1") == record
        assert read_snapshots(tmp_path, "fingerprint-2") is None

    def test_the_manifest_takes_the_snapshots_only_when_it_is_the_same_builds(self, tmp_path):
        graph_dir(tmp_path).mkdir(parents=True)
        manifest = graph_dir(tmp_path) / MANIFEST_FILE
        manifest.write_text(json.dumps({"fingerprint": "fingerprint-1"}))
        other = write_snapshots(tmp_path, "fingerprint-2", {"deposits": {"snapshot_id": 7}})
        assert not record_in_manifest(tmp_path, other)
        assert "lakehouse" not in json.loads(manifest.read_text())
        same = write_snapshots(tmp_path, "fingerprint-1", {"deposits": {"snapshot_id": 8}})
        assert record_in_manifest(tmp_path, same)
        assert json.loads(manifest.read_text())["lakehouse"] == {"catalog": "capabilities",
                                                                 "tables": {"raw.deposits": 8}}

    def test_a_build_records_the_snapshots_published_from_its_inputs(self, repo_root, built_dir, tmp_path):
        from capabilities_pipeline.build import WAREHOUSE_FILE, write_manifest

        # given: a copy of the shared build, so that rewriting its manifest leaves the other tests' alone
        build_dir = tmp_path / "build"
        shutil.copytree(graph_dir(built_dir), graph_dir(build_dir))
        shutil.copy(built_dir / WAREHOUSE_FILE, build_dir / WAREHOUSE_FILE)
        fingerprint = json.loads((graph_dir(build_dir) / MANIFEST_FILE).read_text())["fingerprint"]
        # when/then: snapshots published from the same inputs join the manifest, and others don't
        write_snapshots(build_dir, fingerprint, {"deposits": {"snapshot_id": 9}})
        assert write_manifest(repo_root, build_dir)["lakehouse"]["tables"] == {"raw.deposits": 9}
        write_snapshots(build_dir, "another build", {"deposits": {"snapshot_id": 9}})
        assert "lakehouse" not in write_manifest(repo_root, build_dir)


class TestTheStacksKeys:
    def test_without_the_stacks_keys_it_says_how_to_start_it(self, tmp_path):
        with pytest.raises(LakehouseError, match="lakehouse.sh up"):
            read_env(tmp_path)

    def test_a_principal_takes_its_polaris_secret_and_s3_key_from_the_env_file(self, tmp_path):
        (tmp_path / "deploy" / "compose").mkdir(parents=True)
        (tmp_path / "deploy" / "compose" / ".env").write_text(
            "# keys\nPOLARIS_READER_SECRET=a\nS3_READER_SECRET=b\n")
        env = read_env(tmp_path)
        assert Principal.from_env(env, "reader") == Principal("reader", "a", "reader", "b")
        with pytest.raises(LakehouseError, match="POLARIS_PIPELINE_SECRET"):
            Principal.from_env(env, "pipeline")


class TestDagster:
    def test_the_lakehouse_asset_comes_after_the_graph_and_only_when_asked(self, repo_root, tmp_path, monkeypatch):
        for name in ("CAPABILITIES_BUILD_DIR", "DBT_LOG_PATH", "DBT_TARGET_PATH", "DO_NOT_TRACK"):
            monkeypatch.delenv(name, raising=False)
        from capabilities_pipeline.assets import definitions

        with_lakehouse_defs = definitions(repo_root, tmp_path / "build", lakehouse=True)
        assert "lakehouse_maintenance" in [job.name for job in with_lakehouse_defs.jobs]
        with_lakehouse = with_lakehouse_defs.resolve_asset_graph()
        assert with_lakehouse.get(LAKEHOUSE_RAW).parent_keys == {AssetKey("graph_manifest")}
        assert AssetKey(["lakehouse", "audit"]) in with_lakehouse.get_all_asset_keys()
        without = definitions(repo_root, tmp_path / "build", lakehouse=False)
        assert LAKEHOUSE_RAW not in without.resolve_asset_graph().get_all_asset_keys()
        assert AssetKey(["lakehouse", "audit"]) not in without.resolve_asset_graph().get_all_asset_keys()
        assert [job.name for job in without.jobs] == ["agent_curation", "agent_recheck"]

    def test_on_the_lakehouse_target_dbt_builds_there_and_the_raw_step_publishes(self, repo_root, tmp_path,
                                                                                 monkeypatch):
        # given: the lakehouse target, with keys in the environment as deploy/compose/.env would give them
        for name in ("CAPABILITIES_BUILD_DIR", "DBT_LOG_PATH", "DBT_TARGET_PATH", "DO_NOT_TRACK"):
            monkeypatch.delenv(name, raising=False)
        from capabilities_pipeline import assets

        def keys(root):
            monkeypatch.setenv("POLARIS_PIPELINE_SECRET", "a")
            monkeypatch.setenv("S3_PIPELINE_SECRET", "b")
        monkeypatch.setattr(assets, "lakehouse_environment", keys)
        # when: Dagster loads the definitions
        defs = assets.definitions(repo_root, tmp_path / "build", lakehouse=True, target="lakehouse")
        # then: dbt runs on that target, and no separate asset publishes the raw tables after the graph
        assert defs.resources["dbt"].target == "lakehouse"
        assert LAKEHOUSE_RAW not in defs.resolve_asset_graph().get_all_asset_keys()


class TestDerivedTables:
    def test_a_lakehouse_build_clears_staging_and_marts_but_keeps_raw(self, catalog):
        # given: a table in each namespace
        for namespace in ("raw", "staging", "marts"):
            catalog.create_namespace(namespace)
            catalog.create_table(f"{namespace}.example", schema=pa.schema([("id", pa.string())]))
        # when: the derived namespaces are purged before dbt builds them again
        purged = purge_tables(catalog, DERIVED)
        # then: only raw is left, with its history
        assert purged == ["marts.example", "staging.example"]
        assert [catalog.list_tables(namespace) for namespace in ("raw", "staging", "marts")] == [
            [("raw", "example")], [], []]


class TestCommandLine:
    def test_building_on_the_lakehouse_without_it_says_how_to_start_it(self, tmp_path, capsys):
        from capabilities.cli import main

        # given: a root where the lakehouse was never started (no deploy/compose/.env)
        # when/then: the build stops before loading anything, with how to start it
        assert main(["--root", str(tmp_path), "--build-dir", str(tmp_path / "build"), "build", "--lakehouse"]) == 2
        assert "lakehouse.sh up" in capsys.readouterr().err

    @pytest.mark.parametrize("action", ["setup", "status", "publish", "check"])
    def test_without_the_lakehouse_each_command_says_how_to_start_it(self, tmp_path, capsys, action):
        from capabilities.cli import main

        # given: a repository where the lakehouse was never started (no deploy/compose/.env)
        (tmp_path / "build").mkdir()
        (tmp_path / "build" / "warehouse.duckdb").touch()
        # when: any lakehouse command runs
        code = main(["--root", str(tmp_path), "--build-dir", str(tmp_path / "build"), "lakehouse", action])
        # then: it stops with how to start the lakehouse, not a traceback
        assert code == 2
        assert "lakehouse.sh up" in capsys.readouterr().err

    def test_a_refusal_while_building_on_the_lakehouse_is_one_line_not_a_traceback(self, tmp_path, capsys,
                                                                                     monkeypatch):
        from pyiceberg.exceptions import UnauthorizedError

        from capabilities import cli

        # given: a catalog that refuses the pipeline's key, as after the keys changed without a reset
        def refuse(root, build_dir, target):
            raise UnauthorizedError("NotAuthorizedException: Unable to authenticate\nmore")
        monkeypatch.setattr(cli, "run_build", refuse)
        # when/then: the build stops with the step and the catalog's first line
        assert cli.main(["--root", str(tmp_path), "build", "--lakehouse"]) == 2
        error = capsys.readouterr().err
        assert "build --lakehouse failed: UnauthorizedError" in error and "Unable to authenticate" in error
        assert "more" not in error and "Traceback" not in error

    def test_a_refusal_from_the_catalog_is_one_line_not_a_traceback(self, tmp_path, capsys, monkeypatch):
        from pyiceberg.exceptions import ForbiddenError

        from capabilities.cli import main
        from capabilities_pipeline import lakehouse

        # given: a catalog that refuses, as Polaris does after the keys changed without a reset
        def refuse(root):
            raise ForbiddenError("ForbiddenException: Principal 'reader' is not authorized for op LIST_TABLES\nmore")
        monkeypatch.setattr(lakehouse, "status", refuse)
        # when/then: the command stops with the step and the catalog's first line
        assert main(["--root", str(tmp_path), "lakehouse", "status"]) == 2
        error = capsys.readouterr().err
        assert "lakehouse status failed: ForbiddenError" in error and "LIST_TABLES" in error
        assert "more" not in error and "Traceback" not in error


class TestSpark:
    def test_a_stopped_spark_connect_fails_at_once_with_how_to_start_it(self):
        # given: a port nothing listens on
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        # when/then: no minutes of retries, but how to start Spark
        with pytest.raises(LakehouseError, match="lakehouse.sh spark"):
            spark_session(f"sc://127.0.0.1:{port}")
