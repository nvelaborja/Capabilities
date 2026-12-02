"""The lakehouse (ADR 0054): the build's raw tables as Apache Iceberg tables, in an Apache Polaris catalog on SeaweedFS.

The DuckDB file stays the build's default (ADR 0033): the lakehouse is used only when its stack is running
(deploy/compose/lakehouse.sh up, or deploy/k8s/cluster.sh up on Kubernetes, ADR 0057). Each build appends a snapshot to
every raw table that changed, and records the snapshot ids beside the graph, so you can tell which data a build used and
read that data again later (time travel).

Tests use PyIceberg's SQL catalog on SQLite and local files: the same table format, without a server.
"""

from __future__ import annotations

import hashlib
import json
import socket
from dataclasses import dataclass
from urllib.parse import urlparse
from pathlib import Path

import duckdb
import pyarrow as pa
import requests
from pyiceberg.catalog import Catalog, load_catalog
from pyiceberg.exceptions import CommitFailedException, NoSuchTableError, RESTError, ValidationError

from .lakehouse_manifest import CATALOG, RAW, compose_dir, record_in_manifest, write_snapshots

REALM = "capabilities"
BUCKET = "lakehouse"
NAMESPACES = (RAW, "staging", "marts", "audit")  # audit: the agents' audit log (lakehouse_audit.py, ADR 0056)
POLARIS_URL = "http://127.0.0.1:8181"
S3_URL = "http://127.0.0.1:8333"
# What Polaris itself uses to reach SeaweedFS, inside the Compose network.
S3_URL_INTERNAL = "http://seaweedfs:8333"
REGION = "us-east-1"  # SeaweedFS ignores it; the S3 clients need one
# A snapshot property: the content of the table it wrote, so an unchanged table gets no new snapshot.
CONTENT = "capabilities.content-sha256"
FINGERPRINT = "capabilities.fingerprint"
# Which build wrote it: the build's load time (raw.loads), unique where a fingerprint isn't (the same inputs built twice).
BUILD = "capabilities.build"

# Each principal's catalog role and privileges (ADR 0054). The pipeline writes; the reader only reads. Listing a
# namespace's views too: Trino lists both when it shows tables (ADR 0055).
ROLES = {
    "pipeline": ["CATALOG_MANAGE_CONTENT"],
    "reader": ["CATALOG_READ_PROPERTIES", "NAMESPACE_LIST", "NAMESPACE_READ_PROPERTIES", "TABLE_LIST",
               "TABLE_READ_PROPERTIES", "TABLE_READ_DATA", "VIEW_LIST", "VIEW_READ_PROPERTIES"],
}


class LakehouseError(Exception):
    """The lakehouse isn't set up, isn't running, or refused a request."""


def engine_errors() -> tuple[type[Exception], ...]:
    """What the catalog, DuckDB and Spark raise when they refuse or fail, for the command line to report in a line: a
    403 after keys changed without a reset, a table DuckDB can't read, a Spark query that fails."""
    from pyspark.errors import PySparkException

    return RESTError, NoSuchTableError, CommitFailedException, duckdb.Error, PySparkException


def read_env(root: Path) -> dict[str, str]:
    """The stack's keys, which lakehouse.sh writes to deploy/compose/.env (never committed)."""
    path = compose_dir(root) / ".env"
    if not path.exists():
        raise LakehouseError(f"No {path}: start the lakehouse with deploy/compose/lakehouse.sh up "
                             "(or deploy/k8s/cluster.sh up).")
    pairs = (line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines()
             if "=" in line and not line.lstrip().startswith("#"))
    return {key.strip(): value.strip() for key, value in pairs}


@dataclass(frozen=True)
class Principal:
    """Who connects: a Polaris principal and the S3 key that goes with it. Without STS, Polaris can't hand out
    scoped storage credentials, so each client brings its own key (ADR 0054)."""

    name: str
    secret: str
    s3_key: str
    s3_secret: str

    @classmethod
    def from_env(cls, env: dict[str, str], name: str) -> Principal:
        upper = name.upper()
        try:
            return cls(name, env[f"POLARIS_{upper}_SECRET"], name, env[f"S3_{upper}_SECRET"])
        except KeyError as exc:
            raise LakehouseError(f"deploy/compose/.env has no {exc.args[0]}: run deploy/compose/lakehouse.sh up "
                                 "(or deploy/k8s/cluster.sh up).") from None


def connect(principal: Principal, polaris_url: str = POLARIS_URL, s3_url: str = S3_URL) -> Catalog:
    """The Polaris catalog, as this principal, through Iceberg's REST protocol."""
    return load_catalog(CATALOG, **{
        "type": "rest",
        "uri": f"{polaris_url}/api/catalog",
        "warehouse": CATALOG,
        "credential": f"{principal.name}:{principal.secret}",
        "scope": "PRINCIPAL_ROLE:ALL",
        "header.Polaris-Realm": REALM,
        # PyIceberg asks for vended credentials unless told otherwise, and Polaris can't vend any without STS.
        "header.X-Iceberg-Access-Delegation": "",
        "s3.endpoint": s3_url,
        "s3.access-key-id": principal.s3_key,
        "s3.secret-access-key": principal.s3_secret,
        "s3.region": REGION,
        "s3.force-virtual-addressing": "false",
    })


# ============================================================================================== setting the catalog up


class Polaris:
    """Polaris's management API, as the realm's root principal: the catalog, principals and roles."""

    def __init__(self, root_secret: str, url: str = POLARIS_URL):
        self.url = url
        self.session = requests.Session()
        self.session.headers["Polaris-Realm"] = REALM
        token = self.session.post(f"{url}/api/catalog/v1/oauth/tokens", data={
            "grant_type": "client_credentials", "client_id": "root", "client_secret": root_secret,
            "scope": "PRINCIPAL_ROLE:ALL"})
        if not token.ok:
            raise LakehouseError(f"Polaris refused the root principal ({token.status_code}): {token.text[:200]}")
        self.session.headers["Authorization"] = f"Bearer {token.json()['access_token']}"

    def create(self, path: str, body: dict) -> bool:
        """POST something new; False if it was already there, so setting up can run again."""
        response = self.session.post(f"{self.url}/api/management/v1/{path}", json=body)
        if response.status_code == 409:
            return False
        self.check(response, path)
        return True

    def put(self, path: str, body: dict) -> None:
        self.check(self.session.put(f"{self.url}/api/management/v1/{path}", json=body), path)

    def post(self, path: str, body: dict) -> dict:
        response = self.session.post(f"{self.url}/api/management/v1/{path}", json=body)
        self.check(response, path)
        return response.json()

    @staticmethod
    def check(response: requests.Response, path: str) -> None:
        if not response.ok:
            raise LakehouseError(f"Polaris refused {path} ({response.status_code}): {response.text[:300]}")


def set_up(env: dict[str, str], polaris_url: str = POLARIS_URL, s3_url: str = S3_URL) -> list[str]:
    """Create the bucket, the catalog, its namespaces, and each principal with its roles, as far as they don't exist.
    A principal's credentials are set to those in .env each time, so they are never lost. Returns what was done."""
    done = []
    pipeline = Principal.from_env(env, "pipeline")
    if create_bucket(pipeline, s3_url):
        done.append(f"bucket {BUCKET}")
    polaris = Polaris(env["POLARIS_ROOT_SECRET"], polaris_url)
    if polaris.create("catalogs", catalog_body()):
        done.append(f"catalog {CATALOG}")
    for name, privileges in ROLES.items():
        done += set_up_principal(polaris, Principal.from_env(env, name), privileges)
    catalog = connect(pipeline, polaris_url, s3_url)
    for namespace in NAMESPACES:
        if (namespace,) not in catalog.list_namespaces():
            catalog.create_namespace(namespace)
            done.append(f"namespace {namespace}")
    return done


def catalog_body() -> dict:
    return {"catalog": {
        "name": CATALOG,
        "type": "INTERNAL",
        "properties": {
            "default-base-location": f"s3://{BUCKET}/{CATALOG}",
            # Off by default. Dropping a table should delete its files too, as the engine check's table does.
            "polaris.config.drop-with-purge.enabled": "true",
        },
        "storageConfigInfo": {
            "storageType": "S3",
            "allowedLocations": [f"s3://{BUCKET}/{CATALOG}"],
            # Only Polaris's own address for SeaweedFS, inside Compose. With an `endpoint`, Polaris would hand it
            # to every client, over the client's own: one address can't serve this machine and a container both.
            # So each client says where SeaweedFS is (127.0.0.1:8333 here, seaweedfs:8333 for Spark).
            "endpointInternal": S3_URL_INTERNAL,
            "pathStyleAccess": True,
            # SeaweedFS has no STS: Polaris mustn't try to vend scoped credentials.
            "stsUnavailable": True,
            "region": REGION,
        },
    }}


def set_up_principal(polaris: Polaris, principal: Principal, privileges: list[str]) -> list[str]:
    """A principal, a principal role and a catalog role of the same name, the role's grants, and the credentials."""
    done = []
    name = principal.name
    if polaris.create("principals", {"principal": {"name": name}}):
        done.append(f"principal {name}")
    if polaris.create("principal-roles", {"principalRole": {"name": name}}):
        done.append(f"principal role {name}")
    if polaris.create(f"catalogs/{CATALOG}/catalog-roles", {"catalogRole": {"name": name}}):
        done.append(f"catalog role {name}")
    for privilege in privileges:
        polaris.put(f"catalogs/{CATALOG}/catalog-roles/{name}/grants",
                    {"grant": {"type": "catalog", "privilege": privilege}})
    polaris.put(f"principals/{name}/principal-roles", {"principalRole": {"name": name}})
    polaris.put(f"principal-roles/{name}/catalog-roles/{CATALOG}", {"catalogRole": {"name": name}})
    polaris.post(f"principals/{name}/reset", {"clientId": name, "clientSecret": principal.secret})
    return done


def create_bucket(principal: Principal, s3_url: str) -> bool:
    from pyarrow import fs

    s3 = s3_filesystem(principal, s3_url)
    if s3.get_file_info(BUCKET).type != fs.FileType.NotFound:
        return False
    s3.create_dir(BUCKET)
    return True


def s3_filesystem(principal: Principal, s3_url: str):
    from pyarrow import fs

    scheme, _, host = s3_url.partition("://")
    return fs.S3FileSystem(access_key=principal.s3_key, secret_key=principal.s3_secret, endpoint_override=host,
                           scheme=scheme, region=REGION, force_virtual_addressing=False,
                           allow_bucket_creation=True)


# ============================================================================================== the raw tables


def publish_raw(connection: duckdb.DuckDBPyConnection, catalog: Catalog, fingerprint: str) -> dict[str, dict]:
    """Every table in DuckDB's raw schema into the lakehouse's raw namespace. A table whose content changed gets a new
    snapshot, tagged with the build's input fingerprint; an unchanged one keeps its current snapshot. A column that
    appears upstream is added to the table's schema, not rewritten (schema evolution). Returns, by table, its snapshot
    and whether this build wrote it."""
    if (RAW,) not in catalog.list_namespaces():
        catalog.create_namespace(RAW)
    # Iceberg's timestamps with a zone are UTC; DuckDB would hand Arrow the machine's zone.
    connection.execute("set TimeZone = 'UTC'")
    build = build_id(connection)
    published = {}
    for name in raw_tables(connection):
        data = arrow_table(connection, name)
        published[name] = publish(catalog, f"{RAW}.{name}", data, {FINGERPRINT: fingerprint, BUILD: build})
    return published


def build_id(connection: duckdb.DuckDBPyConnection) -> str:
    """The build these raw tables were loaded by: when it loaded them."""
    rows = connection.execute("select strftime(loaded_at, '%Y-%m-%dT%H:%M:%S.%fZ') from raw.loads").fetchall()
    return rows[0][0] if rows else ""


def raw_tables(connection: duckdb.DuckDBPyConnection) -> list[str]:
    rows = connection.execute(
        "select table_name from duckdb_tables() where schema_name = 'raw' order by table_name").fetchall()
    return [name for (name,) in rows]


def arrow_table(connection: duckdb.DuckDBPyConnection, name: str) -> pa.Table:
    """The table as Arrow, with JSON as text: Iceberg has no JSON type. Geometry is already WKB bytes."""
    json_columns = [column for (column,) in connection.execute(
        "select column_name from duckdb_columns() where schema_name = 'raw' and table_name = ? and data_type = 'JSON'",
        [name]).fetchall()]
    replace = f" replace ({', '.join(f'{c}::varchar as {c}' for c in json_columns)})" if json_columns else ""
    return connection.sql(f'select *{replace} from raw."{name}"').arrow().read_all()


def publish(catalog: Catalog, identifier: str, data: pa.Table, tags: dict[str, str]) -> dict:
    content = content_hash(data)
    try:
        table = catalog.load_table(identifier)
    except NoSuchTableError:
        table = catalog.create_table(identifier, schema=data.schema)
    current = table.current_snapshot()
    if current is not None and current.summary and current.summary.additional_properties.get(CONTENT) == content:
        return {"snapshot_id": current.snapshot_id, "rows": data.num_rows, "written": False}
    if current is None and data.num_rows == 0:
        # An empty table stays without a snapshot: PyIceberg would write an empty manifest list, which DuckDB can't
        # read (ADR 0054). Engines read a table without one as empty.
        return {"snapshot_id": None, "rows": 0, "written": False}
    if not schema_matches(table, data.schema):
        with table.update_schema() as update:
            update.union_by_name(data.schema)
    properties = {CONTENT: content, **tags}
    # A new table has nothing to replace, and overwrite would warn that its delete matched nothing.
    (table.append if current is None else table.overwrite)(data, snapshot_properties=properties)
    return {"snapshot_id": table.current_snapshot().snapshot_id, "rows": data.num_rows, "written": True}


def schema_matches(table, schema: pa.Schema) -> bool:
    return [field.name for field in table.schema().fields] == schema.names


def content_hash(data: pa.Table) -> str:
    """What the table holds, so an unchanged table isn't written again. The Arrow IPC bytes of the same rows in the same
    order are the same."""
    sink = pa.BufferOutputStream()
    with pa.ipc.new_stream(sink, data.schema) as writer:
        writer.write_table(data)
    return hashlib.sha256(sink.getvalue()).hexdigest()


# ============================================================================================== for the command line


def publish_build(root: Path, build_dir: Path) -> dict:
    """The last build's raw tables into the lakehouse, as the pipeline principal, and their snapshots beside the
    graph. The build itself stays on DuckDB; this runs after it (or as the Dagster asset lakehouse/raw)."""
    from .build import WAREHOUSE_FILE

    warehouse = build_dir / WAREHOUSE_FILE
    if not warehouse.exists():
        raise LakehouseError(f"No warehouse at {warehouse}: run `capabilities build` first.")
    catalog = connect(Principal.from_env(read_env(root), "pipeline"))
    # Not read-only: dbt may still hold the file open in this process (after a local build), and DuckDB refuses a
    # second, differently configured connection to it (as in build.loaded_fingerprint).
    with duckdb.connect(str(warehouse)) as connection:
        fingerprint = connection.execute("select fingerprint from raw.loads").fetchall()[0][0]
        published = publish_raw(connection, catalog, fingerprint)
    record_in_manifest(build_dir, write_snapshots(build_dir, fingerprint, published))
    return {"fingerprint": fingerprint, "tables": published}


DERIVED = ("staging", "marts")


def prepare_build(root: Path, build_dir: Path) -> dict:
    """Before dbt builds on the lakehouse (ADR 0055): the raw tables published, and staging and marts cleared, so dbt
    builds them from nothing. dbt's own drop (DuckDB's) leaves a table's files behind, since it doesn't ask the catalog
    to purge them; purging here keeps the bucket to one copy of each model."""
    published = publish_build(root, build_dir)
    published["purged"] = purge_tables(connect(Principal.from_env(read_env(root), "pipeline")), DERIVED)
    return published


def purge_tables(catalog: Catalog, namespaces: tuple[str, ...]) -> list[str]:
    """Drop every table in these namespaces with its files (the catalog allows purging, ADR 0054)."""
    purged = []
    for namespace in namespaces:
        if (namespace,) not in catalog.list_namespaces():
            continue
        for identifier in catalog.list_tables(namespace):
            catalog.purge_table(identifier)
            purged.append(".".join(identifier))
    return sorted(purged)


def table_status(catalog: Catalog) -> list[dict]:
    """Each table in the lakehouse: its rows and snapshots now, and when it was last written."""
    rows = []
    for namespace in NAMESPACES:
        for identifier in sorted(catalog.list_tables(namespace)):
            try:
                table = catalog.load_table(identifier)
            except ValidationError as exc:
                # Another engine can write what PyIceberg can't read yet, such as Iceberg's format 3 geometry.
                rows.append({"table": ".".join(identifier), "unreadable": str(exc)})
                continue
            current = table.current_snapshot()
            summary = current.summary.additional_properties if current and current.summary else {}
            rows.append({
                "table": ".".join(identifier),
                # Rows a later delete removed are still counted in total-records, as position deletes.
                "rows": int(summary.get("total-records", 0)) - int(summary.get("total-position-deletes", 0)),
                "snapshots": len(table.snapshots()),
                "snapshot_id": current.snapshot_id if current else None,
                "written_at": current.timestamp_ms if current else None,
            })
    return rows


def status(root: Path) -> list[dict]:
    """The lakehouse's tables, read as the reader principal: what any engine may see."""
    return table_status(connect(Principal.from_env(read_env(root), "reader")))


def setup(root: Path) -> list[str]:
    return set_up(read_env(root))


def build_history(root: Path) -> list:
    """The builds the lakehouse remembers, oldest first, read as the reader."""
    from .lakehouse_history import builds

    return builds(connect(Principal.from_env(read_env(root), "reader")))


def diff_builds(root: Path, before: str, after: str, tables: list[str] | None = None, examples: int = 3) -> dict:
    """What changed in the raw tables between two builds, read as the reader."""
    from .lakehouse_history import diff

    return diff(connect(Principal.from_env(read_env(root), "reader")), before, after, tables, examples)


def run_maintenance(root: Path, keep: int) -> list[dict]:
    """Iceberg's maintenance procedures on every table, through Spark Connect (which writes as the pipeline)."""
    from .lakehouse_maintenance import maintain

    session = spark_session()
    return maintain(connect(Principal.from_env(read_env(root), "pipeline")), session, keep)


def publish_audit_log(root: Path) -> dict[str, int]:
    """The agents' audit log into the lakehouse, as the pipeline principal: the runs that ended since the last time."""
    from .lakehouse_audit import publish_audit

    return publish_audit(root, connect(Principal.from_env(read_env(root), "pipeline")))


# ============================================================================================== two engines, one catalog

SPARK_URL = "sc://127.0.0.1:15002"
ENGINE_CHECK = "staging.engine_check"


def attach_duckdb(connection: duckdb.DuckDBPyConnection, principal: Principal, alias: str = "lake",
                  polaris_url: str = POLARIS_URL, s3_url: str = S3_URL) -> None:
    """Attach the Polaris catalog to DuckDB as this principal: its tables become `<alias>.<namespace>.<table>`."""
    connection.execute("install iceberg; load iceberg; install httpfs; load httpfs")
    connection.execute(
        "create or replace secret polaris (type iceberg, client_id ?, client_secret ?, oauth2_server_uri ?, "
        "oauth2_scope 'PRINCIPAL_ROLE:ALL')",
        [principal.name, principal.secret, f"{polaris_url}/api/catalog/v1/oauth/tokens"])
    connection.execute(
        "create or replace secret seaweedfs (type s3, key_id ?, secret ?, endpoint ?, url_style 'path', "
        "use_ssl false, region ?)",
        [principal.s3_key, principal.s3_secret, s3_url.partition("://")[2], REGION])
    # No access delegation: there are no vended credentials, so DuckDB uses the S3 secret above.
    connection.execute(
        f"attach '{CATALOG}' as {alias} (type iceberg, endpoint '{polaris_url}/api/catalog', secret polaris, "
        "access_delegation_mode 'none')")


def check_engines(root: Path, spark: bool = False) -> dict:
    """Count every table as the catalog records it, as DuckDB reads it (as the reader), and, with Spark Connect up, as
    Spark reads it. With Spark, also the other direction: Spark writes a table and DuckDB reads it."""
    env = read_env(root)
    # Spark first, so that a stopped Spark Connect fails the check before any counting.
    session = spark_session() if spark else None
    reader = Principal.from_env(env, "reader")
    tables = [table for table in table_status(connect(reader)) if "unreadable" not in table]
    connection = duckdb.connect()
    attach_duckdb(connection, reader)
    for table in tables:
        table["duckdb"] = connection.execute(f"select count(*) from lake.{table['table']}").fetchall()[0][0]
    result = {"tables": tables}
    if session is not None:
        for table in tables:
            table["spark"] = session.sql(f"select count(*) from lake.{table['table']}").collect()[0][0]
        result["spark_to_duckdb"] = spark_writes_duckdb_reads(session, connection)
    return result


def spark_session(url: str = SPARK_URL):
    from pyspark.sql import SparkSession

    require_listening(url)
    return SparkSession.builder.remote(url).getOrCreate()


def require_listening(url: str, timeout_s: float = 2.0) -> None:
    """Stop at once if nothing answers at Spark Connect's address: its client would otherwise retry for many minutes."""
    address = urlparse(url)
    try:
        socket.create_connection((address.hostname, address.port), timeout=timeout_s).close()
    except OSError:
        raise LakehouseError(f"Spark Connect isn't running at {url}: start it with deploy/compose/lakehouse.sh spark.") from None


def spark_writes_duckdb_reads(session, connection: duckdb.DuckDBPyConnection) -> dict:
    """Spark writes a small table, DuckDB reads it through the same catalog, and Spark drops it again."""
    session.sql(f"create or replace table lake.{ENGINE_CHECK} using iceberg as "
                "select dataset, row_count from lake.raw.upstream_snapshots")
    try:
        written = session.sql(f"select count(*) from lake.{ENGINE_CHECK}").collect()[0][0]
        read = connection.execute(f"select count(*) from lake.{ENGINE_CHECK}").fetchall()[0][0]
    finally:
        session.sql(f"drop table if exists lake.{ENGINE_CHECK} purge")
    return {"table": ENGINE_CHECK, "spark_wrote": written, "duckdb_read": read}
