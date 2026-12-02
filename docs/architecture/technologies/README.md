# Technologies

One page per technology the project uses. Each page teaches the technology, enough to read and change our code with confidence, and then says exactly how we use it. Every page has the same sections:

- **What it is**: the one-paragraph version.
- **How it works**: the ideas you need, explained from the ground up.
- **How we use it**: what it does in Capabilities, and why we chose it.
- **Where it lives**: the files and commands.
- **Things to know**: gotchas and conventions.
- **Further reading**: official docs and good introductions, in a sensible reading order.

## In use

| Technology | Role | Page |
|---|---|---|
| Python and uv | The language of everything except the browser; uv manages Python, dependencies and the workspace | [python-and-uv.md](python-and-uv.md) |
| YAML and JSON Schema | How the curated data is written and checked | [yaml-and-json-schema.md](yaml-and-json-schema.md) |
| DuckDB | The analytical database the build runs in, and how the app reads the built graph | [duckdb.md](duckdb.md) |
| Apache Parquet | The file format of the built graph | [parquet.md](parquet.md) |
| DuckDB spatial and GeoParquet | Points for where sources are found, profile areas from Cliopatria's borders, and which places are inside them | [duckdb-spatial-and-geoparquet.md](duckdb-spatial-and-geoparquet.md) |
| dbt | Transforms and tests the data inside DuckDB, locally or on the lakehouse's Iceberg tables | [dbt.md](dbt.md) |
| Wikidata and SPARQL | Quantity values for our things, from one query to Wikidata | [wikidata-and-sparql.md](wikidata-and-sparql.md) |
| OpenAlex and Crossref | Checking that cited works exist, and finding free copies to read | [openalex-and-crossref.md](openalex-and-crossref.md) |
| Claude Code agents | Agents that propose ore crosswalk rows, on a Claude subscription, checked by code and by each other | [claude-code-agents.md](claude-code-agents.md) |
| GitHub issue forms and the issues API | Readers' reports of wrong facts, and reading them into the curation queue | [github-issues.md](github-issues.md) |
| Dagster | Orchestration: the build as assets, with lineage, checks and run history | [dagster.md](dagster.md) |
| FastAPI | The API server | [fastapi.md](fastapi.md) |
| React, Vite and Cytoscape.js | The web app and the graph drawing | [react-vite-and-cytoscape.md](react-vite-and-cytoscape.md) |
| MapLibre GL JS and OpenFreeMap | The map of where things are found, over OpenStreetMap tiles | [maplibre.md](maplibre.md) |
| Apache Iceberg | The table format of the lakehouse: the raw tables as snapshots, time travel, schema evolution | [apache-iceberg.md](apache-iceberg.md) |
| Apache Polaris | The lakehouse's Iceberg REST catalog, with principals and roles | [apache-polaris.md](apache-polaris.md) |
| SeaweedFS | S3-compatible storage for the lakehouse, locally | [seaweedfs.md](seaweedfs.md) |
| Apache Spark and Spark Connect | The lakehouse's second engine, reading and writing the same tables | [apache-spark.md](apache-spark.md) |
| Trino | A third engine on the lakehouse's tables, tried for dbt | [trino.md](trino.md) |
| Docker and Docker Compose | Running the lakehouse's services locally | [docker-compose.md](docker-compose.md) |
| Kubernetes and kind | Running the platform on a local cluster of three nodes | [kubernetes-and-kind.md](kubernetes-and-kind.md) |
| Helm | Installing the cluster's services from their official charts, with our values | [helm.md](helm.md) |
| CloudNativePG | The operator that runs Postgres on the cluster | [cloudnative-pg.md](cloudnative-pg.md) |
| LikeC4 | Architecture diagrams as code | [likec4.md](likec4.md) |
| GitHub Actions | Continuous integration | [github-actions.md](github-actions.md) |

## Coming with the data platform

These get a page in the pull request that introduces them ([ADR 0039](../../adr/0039-keep-architecture-docs-and-diagrams-current.md)).

| Technology | Milestone | Role |
|---|---|---|
| Apache Kafka (Strimzi) | M7 | Usage events from the web app |
| Databricks | M9 (optional) | Running the same dbt project in a managed platform |
