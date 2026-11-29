"""The lakehouse's history (ADR 0056): the audit log's copy, the builds it remembers, what changed between two, and
which snapshots maintenance may forget. Against PyIceberg's SQL catalog, as in test_lakehouse.py: no server."""

import duckdb
import pytest
from pyiceberg.catalog.sql import SqlCatalog

from capabilities_pipeline.agents.audit import AUDIT_FILE, AuditLog
from capabilities_pipeline.lakehouse import publish_raw
from capabilities_pipeline.lakehouse_audit import publish_audit
from capabilities_pipeline.lakehouse_history import HistoryError, builds, diff, find_build, snapshot_at
from capabilities_pipeline.lakehouse_maintenance import expire_sql, expired_snapshots, literal


@pytest.fixture
def catalog(tmp_path):
    return SqlCatalog("test", uri=f"sqlite:///{tmp_path / 'catalog.db'}", warehouse=f"file://{tmp_path / 'warehouse'}")


@pytest.fixture
def warehouse():
    """A raw schema with a table that will change and one that won't, and raw.loads, which says which build it is."""
    connection = duckdb.connect()
    connection.execute("create schema raw")
    connection.execute("create table raw.deposits as select * from (values ('1', 'Copper'), ('2', 'Tin')) t(id, name)")
    connection.execute("create table raw.rules as select * from (values ('a', 'ore')) t(id, field)")
    connection.execute("create table raw.loads (fingerprint varchar, loaded_at timestamptz)")
    return connection


def build(warehouse, catalog, fingerprint: str, when: str) -> None:
    """One build: its inputs loaded at `when`, then the raw tables published."""
    warehouse.execute("delete from raw.loads")
    warehouse.execute("insert into raw.loads values (?, ?)", [fingerprint, when])
    publish_raw(warehouse, catalog, fingerprint)


class TestBuilds:
    def test_every_build_is_remembered_once_in_the_order_it_ran(self, warehouse, catalog):
        build(warehouse, catalog, "bbbb", "2026-11-28 10:00:00+00")
        build(warehouse, catalog, "aaaa", "2026-11-28 11:00:00+00")
        # The same inputs built again: another build with the same fingerprint.
        build(warehouse, catalog, "aaaa", "2026-11-28 12:00:00+00")
        assert [(found.fingerprint, found.id[:13]) for found in builds(catalog)] == [
            ("bbbb", "2026-11-28T10"), ("aaaa", "2026-11-28T11"), ("aaaa", "2026-11-28T12")]

    def test_a_build_is_found_by_its_fingerprint_or_as_latest_or_previous(self, warehouse, catalog):
        build(warehouse, catalog, "abc1", "2026-11-28 10:00:00+00")
        build(warehouse, catalog, "abc2", "2026-11-28 11:00:00+00")
        history = builds(catalog)
        assert find_build(history, "abc1").fingerprint == "abc1"
        assert find_build(history, "previous").fingerprint == "abc1"
        assert find_build(history, "latest").fingerprint == "abc2"
        with pytest.raises(HistoryError, match="give more of it"):
            find_build(history, "abc")
        with pytest.raises(HistoryError, match="lakehouse builds"):
            find_build(history, "zzz")

    def test_a_table_that_didnt_change_is_in_its_earlier_snapshot_at_the_later_build(self, warehouse, catalog):
        build(warehouse, catalog, "one", "2026-11-28 10:00:00+00")
        warehouse.execute("insert into raw.deposits values ('3', 'Iron')")
        build(warehouse, catalog, "two", "2026-11-28 11:00:00+00")
        first, second = builds(catalog)
        rules, deposits = catalog.load_table("raw.rules"), catalog.load_table("raw.deposits")
        assert snapshot_at(rules, first) == snapshot_at(rules, second) == rules.current_snapshot().snapshot_id
        assert snapshot_at(deposits, first) != snapshot_at(deposits, second)


class TestDiff:
    def test_it_names_the_rows_and_columns_that_changed_and_leaves_out_the_tables_that_didnt(self, warehouse,
                                                                                            catalog):
        build(warehouse, catalog, "one", "2026-11-28 10:00:00+00")
        # given: a deposit added, one renamed, and a column the upstream dataset started to publish
        warehouse.execute("insert into raw.deposits values ('3', 'Iron')")
        warehouse.execute("update raw.deposits set name = 'Tin ore' where id = '2'")
        warehouse.execute("alter table raw.deposits add column country varchar default 'Peru'")
        build(warehouse, catalog, "two", "2026-11-28 11:00:00+00")
        # when
        result = diff(catalog, "one", "two")
        # then: rows compared on the columns both had; rules didn't change, so it isn't listed
        [deposits] = result["tables"]
        assert deposits["table"] == "raw.deposits"
        assert (deposits["rows_before"], deposits["rows_after"]) == (2, 3)
        assert (deposits["added"], deposits["removed"]) == (2, 1)
        assert sorted(deposits["added_examples"]) == [("2", "Tin ore"), ("3", "Iron")]
        assert deposits["removed_examples"] == [("2", "Tin")]
        assert deposits["columns_added"] == ["country"]

    def test_a_table_new_in_the_later_build_is_all_added(self, warehouse, catalog):
        build(warehouse, catalog, "one", "2026-11-28 10:00:00+00")
        warehouse.execute("create table raw.places as select * from (values ('p1', 'Laurion')) t(id, name)")
        build(warehouse, catalog, "two", "2026-11-28 11:00:00+00")
        [places] = diff(catalog, "one", "two", tables=["places"])["tables"]
        assert (places["rows_before"], places["added"], places["removed"]) == (0, 1, 0)


class TestMaintenance:
    def test_a_raw_table_keeps_the_snapshot_each_kept_build_was_in(self, warehouse, catalog):
        # given: four builds; deposits changes in the first three, rules only in the first
        for hour, fingerprint in enumerate(("one", "two", "three", "four"), start=10):
            if fingerprint in ("two", "three"):
                warehouse.execute(f"insert into raw.deposits values ('{hour}', 'Gold')")
            build(warehouse, catalog, fingerprint, f"2026-11-28 {hour}:00:00+00")
        kept = builds(catalog)[-2:]
        deposits, rules = catalog.load_table("raw.deposits"), catalog.load_table("raw.rules")
        # when: two builds of history are kept
        expired = expired_snapshots(deposits, "raw", kept, 2)
        # then: the snapshots the last two builds were in, and the current one, stay; the older ones go
        assert {snapshot_at(deposits, build) for build in kept} | {deposits.current_snapshot().snapshot_id} == {
            snapshot.snapshot_id for snapshot in deposits.snapshots() if snapshot.snapshot_id not in expired}
        assert expired
        # rules was last written by the first build, which isn't kept, but the later builds were still in it
        assert expired_snapshots(rules, "raw", kept, 2) == []

    def test_an_audit_table_keeps_its_last_snapshots(self, warehouse, catalog):
        build(warehouse, catalog, "one", "2026-11-28 10:00:00+00")
        for hour in (11, 12, 13):
            build(warehouse, catalog, "one", f"2026-11-28 {hour}:00:00+00")
        loads = catalog.load_table("raw.loads")
        expired = expired_snapshots(loads, "audit", [], 2)
        assert len(loads.snapshots()) - len(expired) == 2

    def test_expiring_names_the_snapshots_and_turns_off_expiry_by_age(self):
        # Iceberg would also expire, by default, every snapshot older than five days but the newest, kept builds' too.
        assert expire_sql("raw.deposits", [1, 2]) == (
            "call lake.system.expire_snapshots(table => 'raw.deposits', older_than => TIMESTAMP '1970-01-01 00:00:00', "
            "snapshot_ids => array(1, 2))")

    @pytest.mark.parametrize("value, written", [
        (True, "true"), (3, "3"), ([1, 2], "array(1, 2)"),
    ])
    def test_procedure_arguments_are_written_as_literals_spark_accepts(self, value, written):
        assert literal(value) == written


class TestAuditLog:
    @pytest.fixture
    def audit(self, tmp_path, monkeypatch):
        monkeypatch.setenv("CAPABILITIES_AUDIT_DIR", str(tmp_path / "audit"))
        log = AuditLog(tmp_path / "audit" / AUDIT_FILE)
        yield log
        log.close()

    def run(self, log, run_id, ended=True):
        log.run_started(run_id, "ore_candidates", "draft", {"items": 1}, {"authMethod": "claude.ai"}, "abc")
        log.check(run_id, "azurite", 1, "quote_on_page", True, "found")
        log.outcome(run_id, "azurite", "accepted", "checked", {"mineral": "Azurite"})
        if ended:
            log.run_ended(run_id, None, {"accepted": 1}, None, {"calls": 0})

    def test_ended_runs_are_copied_once_and_a_run_still_going_waits(self, audit, tmp_path, catalog):
        # given: one run that ended and one still going
        self.run(audit, "run-1")
        self.run(audit, "run-2", ended=False)
        audit.close()
        # when: the log is copied, and copied again
        first = publish_audit(tmp_path, catalog)
        second = publish_audit(tmp_path, catalog)
        # then: only the ended run, once; its JSON is text
        assert first == {"run_starts": 1, "checks": 1, "outcomes": 1, "run_ends": 1}
        assert second == {}
        outcomes = catalog.load_table("audit.outcomes").scan().to_arrow().to_pylist()
        assert [(row["run_id"], row["row"]) for row in outcomes] == [("run-1", '{"mineral": "Azurite"}')]

    def test_a_run_that_ends_later_is_copied_then(self, audit, tmp_path, catalog):
        self.run(audit, "run-1", ended=False)
        audit.close()
        assert publish_audit(tmp_path, catalog) == {}
        # The agents write from their own process; here, the log is opened again once the copy has read it.
        with AuditLog(tmp_path / "audit" / AUDIT_FILE) as later:
            later.run_ended("run-1", None, {"accepted": 1}, None, {"calls": 0})
        assert publish_audit(tmp_path, catalog)["run_ends"] == 1

    def test_a_copy_cut_short_is_finished_without_doubling_a_table(self, audit, tmp_path, catalog):
        from capabilities_pipeline.lakehouse_audit import append_runs

        self.run(audit, "run-1")
        audit.close()
        # given: a copy that wrote the checks and stopped before the rest
        catalog.create_namespace("audit")
        with duckdb.connect(str(tmp_path / "audit" / AUDIT_FILE), read_only=True) as connection:
            append_runs(connection, catalog, "checks", ["run-1"])
        # when: the next copy runs
        added = publish_audit(tmp_path, catalog)
        # then: it adds the other tables, and the checks only once
        assert "checks" not in added and added["run_ends"] == 1
        assert len(catalog.load_table("audit.checks").scan().to_arrow()) == 1

    def test_without_an_audit_log_there_is_nothing_to_copy(self, tmp_path, catalog, monkeypatch):
        monkeypatch.setenv("CAPABILITIES_AUDIT_DIR", str(tmp_path / "nowhere"))
        assert publish_audit(tmp_path, catalog) == {}
