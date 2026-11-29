# Apache Polaris

## What it is

Apache Polaris is an [Iceberg](apache-iceberg.md) catalog that speaks Iceberg's REST protocol. Engines ask it where a table's current metadata is, and commit their writes through it. It also decides *who* may do what: it has principals, roles and grants, like a database's users and permissions, but for tables that live as files on object storage.

## How it works

**Realms, catalogs, namespaces, tables.** A Polaris server holds one or more *realms* (separate tenants). A realm holds *catalogs*; each catalog has a storage configuration (an S3 bucket and prefix, say) and holds *namespaces*, which hold tables. An engine names a catalog as its *warehouse*.

**Two APIs.** The *catalog API* (`/api/catalog`) is the Iceberg REST protocol: list namespaces, load a table, commit a snapshot. The *management API* (`/api/management/v1`) creates catalogs, principals and roles and grants privileges.

**Principals and roles.** A *principal* is a client with an id and a secret; it swaps them for an OAuth2 token at `/api/catalog/v1/oauth/tokens`. Privileges aren't granted to principals directly:

- A *catalog role* holds privileges on a catalog or on something in it (`TABLE_READ_DATA`, `NAMESPACE_LIST`, `CATALOG_MANAGE_CONTENT`...).
- A *principal role* is granted catalog roles, in one or more catalogs.
- A *principal* is granted principal roles.

So "what may the pipeline do in this catalog" is: the pipeline's principal roles, their catalog roles there, and those roles' privileges. The realm's first principal, `root`, has the `service_admin` role, which may manage everything.

**Credentials for storage.** On AWS, Polaris can *vend* credentials: when an engine loads a table, Polaris hands it short-lived S3 keys scoped to that table's files, made with AWS's STS. Then a principal's grants guard the files too. Storage without STS can't do this: Polaris reads and writes metadata with its own key, and each engine brings its own.

**Persistence.** Polaris keeps its entities (catalogs, namespaces, tables' metadata locations, principals, grants) in a *metastore*: in memory for quick tries, or a relational database through JDBC. The *admin tool* creates the realm and its root principal (`bootstrap`), and the tables it needs.

## How we use it

Polaris is the catalog of the local lakehouse ([ADR 0033](../../adr/0033-build-a-python-data-platform-around-the-graph.md), [ADR 0054](../../adr/0054-run-a-local-lakehouse-on-seaweedfs-polaris-and-postgres-in-docker-compose.md)). It runs in [Docker Compose](docker-compose.md) as `apache/polaris:1.9.0`, with its entities in Postgres and its tables' files on [SeaweedFS](seaweedfs.md).

- **One realm and one catalog**, both `capabilities`, with namespaces `raw`, `staging` and `marts`. Its storage is `s3://lakehouse/capabilities`.
- **Two principals besides root**, each with a principal role and a catalog role of its own name:
  - `pipeline` has `CATALOG_MANAGE_CONTENT`: it creates tables and commits snapshots.
  - `reader` may list and read tables and views, and nothing else. Polaris refuses its writes (403). DuckDB and Trino use it.
- **Credentials are known, not generated.** After creating a principal, setup resets its credentials to the secret in `deploy/compose/.env` (`POST /principals/{name}/reset` with `clientId` and `clientSecret`). Running setup again changes nothing, and a secret is never lost.
- **No vended credentials.** SeaweedFS has no STS, so the catalog is created with `stsUnavailable: true`, and each engine has its own S3 key: `pipeline` may write, `reader` only read. Without STS, those keys, not Polaris's grants, are what guard the files.
- **No `endpoint` in the catalog's storage configuration.** Polaris passes it to every client, ahead of the client's own setting, and one address can't serve both this machine (`127.0.0.1:8333`) and a container (`seaweedfs:8333`). The catalog has only `endpointInternal`, what Polaris itself uses, and each client says where SeaweedFS is.

## Where it lives

| What | Where |
|---|---|
| The service, the bootstrap job | `deploy/compose/compose.yaml` (`polaris`, `polaris-bootstrap`) |
| Setting the catalog up | `pipeline/src/capabilities_pipeline/lakehouse.py` (`set_up`, `Polaris`, `ROLES`) |
| Connecting as a principal | `lakehouse.py` (`connect` for PyIceberg, `attach_duckdb` for DuckDB) |
| Its keys | `deploy/compose/.env` (written by `lakehouse.sh up`; never committed) |

```bash
deploy/compose/lakehouse.sh up            # starts Polaris and runs `capabilities lakehouse setup`
uv run capabilities lakehouse setup       # again: creates only what is missing
curl -s http://127.0.0.1:8182/q/health    # Polaris's health, on its management port
```

## Things to know

- **The admin tool doesn't create Postgres's schema**, only the tables in it. Postgres's first start creates `polaris_schema` (an init script in `compose.yaml`).
- **The image's start script logs its command line.** The bootstrap job calls `java -jar` directly, so the root secret never reaches the log.
- **Clients ask for vended credentials by default.** PyIceberg sends `X-Iceberg-Access-Delegation: vended-credentials` unless the header is set (we set it empty), and Polaris refuses with "no credentials are available". DuckDB's equivalent is `access_delegation_mode 'none'`.
- **Dropping with purge is off by default.** The catalog sets `polaris.config.drop-with-purge.enabled`, so that dropping a table deletes its files too.
- **The default realm is the first in `polaris.realm-context.realms`**, so the `Polaris-Realm` header is optional with one realm. We send it anyway.

## Further reading

1. [Polaris's home page](https://polaris.apache.org/) and the [1.9.0 documentation](https://polaris.apache.org/releases/1.9.0/).
2. [Access control](https://polaris.apache.org/releases/1.9.0/managing-security/access-control/): principals, roles and privileges.
3. [The management API](https://polaris.apache.org/releases/1.9.0/polaris-api-specs/polaris-management-api/).
4. [The relational JDBC metastore](https://polaris.apache.org/releases/1.9.0/metastores/relational-jdbc/) and [the admin tool](https://polaris.apache.org/releases/1.9.0/admin-tool/).
5. [S3 storage, including S3-compatible storage without STS](https://polaris.apache.org/releases/1.9.0/configuration/configuring-polaris-for-production/configuring-aws-s3-cloud-storage-specific/).
6. [A lakehouse with Polaris, Iceberg, Spark and SeaweedFS](https://polaris.apache.org/blog/2026/11/20/an-incremental-order-book-lakehouse-with-apache-polaris-apache-iceberg-spark-and-seaweedfs-as-s3-storage/), from Polaris's blog: the closest setup to ours.
