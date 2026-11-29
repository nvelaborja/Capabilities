# Data pipeline

Reference for how the graph is built: inputs, stages, tables, outputs, checks and commands. The diagrams are at `/architecture/`: `pipeline_overview` shows the build as stages in series (1a curated layer and 1b download, 2 load, 3a transform and 3b test, 4 publish, 5 serve), and `pipeline` shows every input, table and output in the same stages, with green lineage arrows for where the data goes next. For background on the tools, see [DuckDB](technologies/duckdb.md), [dbt](technologies/dbt.md), [Parquet](technologies/parquet.md) and [Dagster](technologies/dagster.md). Decisions: [ADR 0034](../adr/0034-build-the-graph-from-upstream-datasets-and-a-curated-layer.md) (a built graph from a curated layer and, later, upstream datasets) [ADR 0038](../adr/0038-serve-the-app-from-a-built-graph-artifact.md) (the artifact the app reads), [ADR 0040](../adr/0040-orchestrate-the-build-with-dagster.md) (Dagster, and the quick build without it), [ADR 0041](../adr/0041-place-sources-with-mrds-deposits-through-a-crosswalk.md) (MRDS deposits as source occurrences) [ADR 0043](../adr/0043-take-quantities-from-wikidata-with-upstream-first-and-overrides.md) (quantities from Wikidata, upstream first, with overrides) [ADR 0044](../adr/0044-require-every-upstream-dataset-with-cold-backups-in-git.md) (every dataset required, with cold backups in git) [ADR 0045](../adr/0045-bring-ore-minerals-in-from-upstream-roast-sulphides-and-queue-the-gaps.md) (ore minerals from upstream as nodes, and the curation queue) [ADR 0048](../adr/0048-run-agents-through-claude-code-on-a-claude-subscription.md) (agents proposing ore crosswalk rows) [ADR 0049](../adr/0049-have-agents-quote-sources-for-unverified-routes.md) (agents quoting sources for unverified routes) and [ADR 0054](../adr/0054-run-a-local-lakehouse-on-seaweedfs-polaris-and-postgres-in-docker-compose.md) (the raw tables in a local lakehouse, see [Lakehouse](#lakehouse)). Spatial work uses [DuckDB spatial and GeoParquet](technologies/duckdb-spatial-and-geoparquet.md); Wikidata is queried with [SPARQL](technologies/wikidata-and-sparql.md).

## Summary

| | |
|---|---|
| **Inputs** | The curated layer: `data/**/*.yaml` (quantities, things, verbs, routes, profiles, overrides, working dates), `data/crosswalks/*.csv`, `data/suppressions/*.csv`, `examples/**/*.yaml` (jobs) and `schema/*.json`. A copy of every upstream dataset (USGS MRDS, Wikidata's quantity statements and item descriptions, Pleiades' places and time periods, Cliopatria's borders of past polities, Seshat's codings of polities, what OpenAlex and Crossref hold for each cited work, and readers' open reports from GitHub issues): the latest download in `build/upstream/` or the cold backup in `snapshots/`, whichever is newer. Every dataset is required ([ADR 0044](../adr/0044-require-every-upstream-dataset-with-cold-backups-in-git.md)). |
| **Output** | `build/graph/graph_nodes.parquet` (one row per node), `build/graph/graph_facts.parquet` (where each quantity value comes from), `build/graph/source_occurrences.parquet` (where sources are found, GeoParquet), `build/graph/curation_queue.parquet` (the gaps the build found), `build/graph/reference_checks.parquet` (each cited work checked against OpenAlex and Crossref), `build/graph/profile_areas.parquet`, `profile_occurrences.parquet` and `profile_sources.parquet` (each profile's area, the places inside it, and the sources it had from the map), `build/graph/history_codings.parquet` (what Seshat says each polity had) and `build/graph/manifest.json`. After the build, the comparison with history writes `backtest_results.parquet`, `graph_gaps.parquet` and `backtest.json`. |
| **Run by** | `uv run capabilities build`, or automatically by `need`, `explore`, `check` and `serve` when the output is missing or stale. Or Dagster: the same steps as assets, plus downloading upstream snapshots, with lineage, checks and run history (see [Orchestration](#orchestration-dagster)). Only Dagster downloads. |
| **Code** | `pipeline/src/capabilities_pipeline/build.py` (extract, load, run dbt, manifest), `upstream.py` (downloading and loading snapshots), `citations.py` (looking up cited works and checking links), `lakehouse.py` and `lakehouse_manifest.py` (the raw tables in Iceberg, [Lakehouse](#lakehouse)), `assets.py` and `definitions.py` (the same steps as Dagster assets), and `pipeline/dbt/` (the dbt project). Reading: `packages/core/src/capabilities/built.py`. |
| **Engine** | DuckDB with its spatial extension, through dbt Core and the dbt-duckdb adapter: in the DuckDB warehouse (target `local`, the default), or on the lakehouse's Iceberg tables (target `lakehouse`, see [Lakehouse](#lakehouse)). |
| **Time** | About 7 seconds with `capabilities build`; about 45 seconds as a Dagster run that downloads MRDS again. The Wikidata query takes under a second; looking up the cited works about a minute and a half, mostly Crossref's limit of one search a second. |

## Stages

Numbered as in the `pipeline_overview` diagram. 1a and 1b feed 2 side by side; 3a and 3b are a pair, since `dbt build` tests each model right after building it; 5, serving, is under [Who reads what](#who-reads-what).

```
                     1b. download     1a. extract  2. load                       3a/3b. transform and test (dbt)                 4. publish
                     (Dagster only)   (Python)     (DuckDB tables)               (views and marts)
data/**/*.yaml ─────┐
examples/**/*.yaml ─┼────────────────▶ documents ─▶ raw.curated_documents ──▶ stg_curated__documents ─────────────────▶ graph_nodes ──▶ graph_nodes.parquet
schema/*.json ──────┘                                                         stg_curated__quantities,                        ▲
                                                                              __overrides, __quantity_properties ──┐          │
data/crosswalks/wikidata_things.csv ─────────────▶ raw.wikidata_things ────────────────────────────────────────────┤          │
Wikidata ──▶ build/upstream/wikidata_quantities/ ▶ raw.wikidata_quantities ─▶ stg_wikidata__quantities ────────────┼─▶ graph_facts ──▶ graph_facts.parquet
data/suppressions/*.csv ─────────────────────────▶ raw.suppressed_records ─────────────────────────────────────────┘  (and source_occurrences)
data/crosswalks/mrds_sources.csv ────────────────▶ raw.mrds_sources ─────────────────────────────┐
USGS MRDS ──▶ build/upstream/mrds_deposits/ ─────▶ raw.mrds_deposits ──▶ stg_mrds__deposits ─────┼─▶ source_occurrences ──────▶ source_occurrences.parquet
data/crosswalks/pleiades_sources.csv ────────────▶ raw.pleiades_sources ─────────────────────────┤
Pleiades ──▶ build/upstream/pleiades_places/ ────▶ raw.pleiades_places ──▶ stg_pleiades__workings ┤
Pleiades ──▶ build/upstream/pleiades_periods/ ───▶ raw.pleiades_periods ─▶ stg_pleiades__periods ──┤
             (Parquet + snapshot.json)            raw.upstream_snapshots ────────────────────────┤
data/dates/*.yaml (in raw.curated_documents) ──────────────────────────────▶ stg_curated__dates ──┘
                                                                                                   │ source_occurrences
data/profiles/*.yaml (in raw.curated_documents) ─────────────────────▶ stg_curated__profile_places ┐ ▼
Cliopatria ──▶ build/upstream/cliopatria_ ───────▶ raw.cliopatria_ ───▶ stg_cliopatria__polities ──┴─▶ profile_areas ─▶ profile_occurrences ─▶ profile_sources ─▶ profile_*.parquet
(GitHub release)  polities/                        polities
Seshat API ──▶ build/upstream/seshat_codings/ ───▶ raw.seshat_codings ──▶ stg_seshat__codings ─┬─▶ profile_areas (generated profiles)
data/crosswalks/seshat_variables.csv ────────────▶ raw.seshat_variables ───────────────────────┴─▶ history_codings ─▶ history_codings.parquet
                                                                       (after the build) graph + profile_* + history_codings ─▶ backtest ─▶ backtest_results, graph_gaps
OpenAlex, Crossref ──▶ build/upstream/reference_ ▶ raw.reference_candidates ▶ stg_references__candidates ─┬─▶ reference_checks ──▶ reference_checks.parquet
and each cited link    candidates/
(every reference in the documents and nodes) ────────────────────────────▶ stg_references__cited ──────┘
GitHub issues ──▶ build/upstream/github_reports/ ▶ raw.github_reports ────▶ stg_github__reports ─────────────────────┐
(label report)                                                                                                     │
                                                                                                                  ▼
                                                                              every mart above ─────────────▶ curation_queue ──▶ curation_queue.parquet

                                                                                                                                       manifest.json (last)
```

### 1b. Download (Dagster only)

The `upstream/mrds_deposits` asset downloads `https://mrdata.usgs.gov/mrds/mrds-csv.zip` (about 25 MB, last changed by USGS in 2022), and then:

1. checks that the published columns are the 46 it expects, and fails otherwise, leaving the last snapshot in place;
2. writes every row and column, as text and unchanged, to `build/upstream/mrds_deposits/mrds_deposits.parquet`;
3. writes `snapshot.json` last.

`snapshot.json` records:

| Field | Meaning |
|---|---|
| `url` | Where it was downloaded from. |
| `retrieved_at` | When, in UTC. |
| `last_modified` | The server's `Last-Modified` header. |
| `sha256` | The SHA-256 of the download. |
| `rows` | How many rows it holds. |
| `license` | The dataset's license. |

The `upstream/wikidata_quantities` asset sends one SPARQL query to `https://query.wikidata.org/sparql` ([Wikidata and SPARQL](technologies/wikidata-and-sparql.md)). The query is built from the curated layer: the items in `data/crosswalks/wikidata_things.csv` and `ore_minerals.csv` (rows not rejected), and the property each quantity names in its `wikidata` field (today only `P1088`, Mohs hardness, expected in unit `Q199`). It asks for each item's best-ranked statements of those properties, with their amount, lower and upper bounds and unit, and keeps the CSV result unchanged as `wikidata_quantities.parquet`. Its `snapshot.json` adds the `query` itself, the number of `items` asked about and the `properties`. On 2026-11-24 it returned 18 statements for the 24 crosswalked items.

The `upstream/wikidata_items` asset sends a second query for the same items: each one's English label and description, and its chemical formula (P274), one row per formula. It names and describes the upstream ore minerals ([ADR 0045](../adr/0045-bring-ore-minerals-in-from-upstream-roast-sulphides-and-queue-the-gaps.md)). Its result, `wikidata_items.parquet`, has the columns `item`, `label`, `description` and `formula`.

The `upstream/pleiades_places` asset downloads `https://atlantides.org/downloads/pleiades/dumps/pleiades-places-latest.csv.gz`, the daily dump of every place in Pleiades (6.5 MB compressed; 42,544 places on 2026-11-24), checks its 26 columns and keeps it unchanged as `pleiades_places.parquet` ([ADR 0046](../adr/0046-place-ancient-mines-and-quarries-from-pleiades.md)). DuckDB reads the gzip directly, so the file hashed is the file converted. License: CC BY 3.0.

The `upstream/cliopatria_polities` asset asks GitHub for the latest release of Cliopatria (`https://api.github.com/repos/Seshat-Global-History-Databank/cliopatria/releases/latest`), downloads the zip at its tag (`https://raw.githubusercontent.com/Seshat-Global-History-Databank/cliopatria/<tag>/cliopatria.geojson.zip`, 47 MB; the GeoJSON in it is 177 MB) and reads the GeoJSON with DuckDB's spatial extension ([ADR 0052](../adr/0052-give-profiles-a-cliopatria-place-and-years-and-find-their-sources-on-the-map.md)). It checks that the properties are the ten it expects (`Name`, `FromYear`, `ToYear`, `Area`, `Type`, `Wikipedia`, `Wikidata`, `SeshatID`, `Components`, `MemberOf`) and fails otherwise. It keeps them as text, as published, and each row's polygons as WKB in `geometry`, which holds the coordinates exactly. `snapshot.json` adds the `release` (v0.2.2 on 2026-11-27, 13,246 rows), the `archive` downloaded and its `etag`. The file hashed is the zip. License: CC BY 4.0.

The `upstream/seshat_codings` asset asks Seshat's public API (`https://seshat-db.com/api/<variable>/`) for every coding of each variable `data/crosswalks/seshat_variables.csv` names, following the API's `next` links, 100 codings a page and a second between pages ([ADR 0053](../adr/0053-compare-the-graph-with-seshats-codings-of-polities-in-the-build-only.md)). Using the API accepts Seshat's user agreement, which the project's owner accepted on 2026-11-27. Each coding becomes a row of text: `variable`, `record_id`, the polity's `polity_id`, `polity_name`, `polity_long_name`, `polity_start_year` and `polity_end_year`, the coding's own `year_from` and `year_to` (empty when it covers the polity's years), `value` (from the one field named for the variable; if there isn't exactly one, the format changed and the download fails), `tag`, `is_disputed`, `is_uncertain`, `description` (with Seshat's references) and, since 2026-11-28, `comment` (Seshat's note, when it has one: 31 of 1,820, 5 of them its placeholder `EMPTY_COMMENT`). A coding of no polity is kept with its polity empty. `snapshot.json` adds the `variables` asked for. On 2026-11-27: 1,820 codings of 445 polities. License: CC BY-SA 4.0. Nothing derived from it enters `data/`.

The `upstream/pleiades_periods` asset downloads `https://atlantides.org/downloads/pleiades/rdf/time-periods.ttl`, Pleiades' vocabulary of time periods as Turtle (95 KB; 220 periods on 2026-11-27), and reads it (`period_rows`) into one row per period: `key` (what a place's `timePeriodsKeys` names), `label`, `scope_note`, and `from_year` and `to_year`, the years the note gives as `[[from, to]]` (signed, negative BCE). A note with no years (63 of them: the centuries, and some regional periods) leaves both empty, and `snapshot.json` lists those periods as `undated`. If a period can't be read, the download fails, so the copy the build already has stays the newest: no periods at all, a period with no label or an empty one, a label or note in a form the reader doesn't read (such as a long string in triple quotes), or fewer periods read than the Turtle has concepts (one written another way). So does a note whose years run backwards or give year 0. The Turtle's format changed ([ADR 0051](../adr/0051-write-dates-as-signed-years-and-date-workings-from-periods-and-curated-dates.md)). The file hashed is the Turtle. License: CC BY 3.0.

The `upstream/reference_candidates` asset looks up every work the curated layer cites ([ADR 0047](../adr/0047-check-citations-against-openalex-and-crossref.md), [OpenAlex and Crossref](technologies/openalex-and-crossref.md)). `cited_works` in `citations.py` reads every reference in the YAML and the ore crosswalk's (rows not rejected); a work is its citation text, so a book cited by eleven routes is looked up once. A work with a DOI is looked up by it in OpenAlex (`/works/doi:<doi>`, free) and Crossref (`/works/<doi>`). A work with a year in brackets is searched for: OpenAlex by its title (`search=`, what follows the year up to the first full stop, without an edition or "as summarized in"), Crossref by the whole citation (`query.bibliographic=`). Five candidates each are kept; a lookup that finds nothing is one row with no candidate. A web page or undated work isn't searched. Then every cited URL is requested once and its HTTP status kept. Requests pause between each other to stay inside Crossref's anonymous limit (one search a second) and OpenAlex's (ten a second); a 429, a server error, an answer cut short or one that isn't JSON is retried three times, then fails, and the download falls back to the cold backup. Only web (http and https) links are opened; any other address is recorded as `not a web address`, and a malformed one or one that can't be reached as `unreachable: <why>`, without stopping the rest. No key is needed; `OPENALEX_API_KEY`, if set, is sent. Only bibliographic fields are kept, never an abstract. The result, `reference_candidates.parquet`, has the columns `citation`, `service` (`openalex`, `crossref` or `link`), `lookup` (`doi`, `search` or `link`), `query`, `status`, `rank`, `record_id`, `doi`, `title`, `year`, `authors`, `type`, `oa_url`, `pdf_url` and `score` (Crossref's relevance). Its `snapshot.json` adds `crossref_url`, the number of `works` and how many were `searched`. On 2026-11-24: 43 works, 27 searched or looked up by DOI, 24 links; 242 rows, in about a minute and a half.

The `upstream/github_reports` asset reads the repository's open issues labelled `report` from GitHub's issues API (`GET /repos/nvelaborja/Capabilities/issues?labels=report&state=open`, 100 a page, up to 10 pages; unauthenticated, which allows 60 requests an hour), leaving out pull requests, which the API lists too ([ADR 0050](../adr/0050-report-withdraw-and-recheck-agent-facts.md)). Each is a report a reader opened from the app's "Report a problem" link, on the form `.github/ISSUE_TEMPLATE/report.yml`, whose answers GitHub writes into the issue's body under `### <label>` headings; `report_fields` reads them back. Only what the queue needs is kept: `number`, `url`, `title`, `created_at`, and the form's `fact`, `kind`, `reference` and `run`. Who reported it and what they wrote stay on GitHub. On 2026-11-26 there were none.

An OpenAlex API key raises its free daily allowance: put `OPENALEX_API_KEY=…` in `pipeline/.env`, which git ignores and the Dagster definitions read when they load (`definitions.py`; a variable already in the environment wins). Every OpenAlex request, the citation lookups and the agents' searches, sends it.

USGS refuses Python's default user agent, so downloads send a generic one (`dataset-snapshot/1.0`), and so do the Wikidata query and the reference lookups. None sends an email address, so Crossref treats us as an anonymous user.

**When a download fails.** If the network fails (offline, a refused connection, a timeout) and the dataset has a cold backup, the asset uses the backup instead: it logs a warning and records `copy: backup` and the `download_error` in its metadata, and the run goes on (`fetch_or_fall_back`). Any other failure, such as changed columns, fails the asset.

**Cold backups.** `snapshots/<dataset>/` in the repository holds a copy of each dataset, in git: the Parquet, every value unchanged but compressed with zstd (MRDS: 15 MB, down from 32 MB; Pleiades: 5.1 MB; its periods: 11 KB; Cliopatria: 1.7 MB, down from 32 MB, every polygon kept whole; Seshat's codings: 100 KB; the reference candidates: 28 KB), and the same `snapshot.json` as the download. `uv run capabilities backup` replaces a backup with a newer download (`back_up`); commit the result. Nothing in a build downloads: a build reads the downloads and the backups ([ADR 0044](../adr/0044-require-every-upstream-dataset-with-cold-backups-in-git.md)).

### 1a. Extract

`load_documents(root)` in the core library reads every YAML file under `data/` and `examples/`, in sorted path order, and works out each file's node type from its directory (`routes/` → `route`, `things/` → `thing`, and so on). A YAML syntax error, or a file outside a known directory, stops the build with the file's path. Schema validation is not part of the build: `capabilities validate` does that, and CI runs it before the build.

### 2. Load

`load_inputs` fills the DuckDB warehouse `build/warehouse.duckdb`. It takes the fingerprint of the inputs first (see [Freshness](#freshness)), then loads each kind of input, and records the fingerprint last:

- every curated document, whole, as JSON (overrides included);
- each crosswalk and the suppressions, as text;
- each upstream dataset's newest copy, as text: the latest download or the cold backup, whichever was retrieved later (`best_copy` in `upstream.py`). If a dataset has neither, the build stops here with `MissingSnapshot`, naming it and how to get one ([ADR 0044](../adr/0044-require-every-upstream-dataset-with-cold-backups-in-git.md)).

Every table is replaced on every build. The crosswalks and suppressions are loaded here rather than as dbt seeds, because dbt reads seeds only from inside its project ([ADR 0041](../adr/0041-place-sources-with-mrds-deposits-through-a-crosswalk.md)).

**`raw.curated_documents`**

| Column | Type | Meaning |
|---|---|---|
| `ordinal` | integer | Position in read order (sorted by path). Kept to the end so the app loads nodes in the same order as the YAML. |
| `node_type` | varchar | `quantity`, `thing`, `verb`, `route`, `profile`, `job` or `override`. |
| `id` | varchar | The document's `id`. |
| `document` | json | The whole document. |
| `path` | varchar | The file, relative to the repository root. |

**`raw.mrds_sources`**: the crosswalk `data/crosswalks/mrds_sources.csv`, every column text: `source_id`, `field` (`ore` or `commodity`), `value`, `deposit_type` (optional), `notes`. See [the data format](../data-format.md#crosswalk-datacrosswalkscsv).

**`raw.wikidata_things`**: the crosswalk `data/crosswalks/wikidata_things.csv`: `id`, `wikidata` (a Q id) and `notes`.

**`raw.ore_minerals`**: the crosswalk `data/crosswalks/ore_minerals.csv`: `id`, `wikidata`, `mrds_ore`, `class`, `mined_like`, `citation`, `url`, `supports`, `quote`, `status`, `proposed_by`, `notes` ([data format](../data-format.md)).

**`raw.wikidata_items`**: the Wikidata items snapshot, as text.

**`raw.suppressed_records`**: `data/suppressions/suppressed_records.csv`: `dataset` (`mrds`, `wikidata` or `pleiades`), `record_id` and `reason`.

**`raw.wikidata_quantities`**: the Wikidata snapshot as the query returned it, every column text: `item` (Q id), `property` (P id), `amount`, `lower`, `upper` (empty when the statement has no bounds) and `unit` (Q id; `Q199`, "1", for Mohs).

**`raw.mrds_deposits`**: the MRDS snapshot as downloaded, all 46 columns as text (`dep_id`, `site_name`, `latitude`, `longitude`, `country`, `state`, `commod1`–`commod3`, `dep_type`, `dev_stat`, `ore`, `yfp_ba`, `yr_fst_prd`, `score`, `url` and the rest).

**`raw.pleiades_sources`**: the rules `data/crosswalks/pleiades_sources.csv`: `target`, `places` (`mine` or `quarry`), `word`, `notes`.

**`raw.pleiades_places`**: the Pleiades snapshot as downloaded, all 26 columns as text (`id`, `title`, `description`, `featureTypes`, `tags`, `reprLat`, `reprLong`, `locationPrecision`, `minDate`, `maxDate`, `timePeriodsKeys` and the rest).

**`raw.pleiades_periods`**: Pleiades' periods as read from the Turtle: `key`, `label`, `scope_note`, `from_year`, `to_year`, as text.

**`raw.cliopatria_polities`**: Cliopatria as downloaded: its ten properties as text (`Name`, `FromYear`, `ToYear`, `Area`, `Type`, `Wikipedia`, `Wikidata`, `SeshatID`, `Components`, `MemberOf`) and each row's polygons as WKB (`geometry`).

**`raw.seshat_codings`**: Seshat's codings as downloaded, every column as text (above).

**`raw.seshat_variables`**: the crosswalk `data/crosswalks/seshat_variables.csv`: `variable`, `compares`, `thing`, `notes` ([data format](../data-format.md)).

**`raw.reference_candidates`**: what OpenAlex and Crossref answered for each cited work, and how each cited link answered, every column as text (above).

**`raw.upstream_snapshots`**

| Column | Type | Meaning |
|---|---|---|
| `dataset` | varchar | The dataset: `mrds_deposits`, `wikidata_quantities`, `wikidata_items`, `pleiades_places`, `pleiades_periods`, `cliopatria_polities`, `seshat_codings`, `reference_candidates` or `github_reports`. |
| `url`, `retrieved_at`, `sha256`, `license` | | From `snapshot.json`. |
| `row_count` | bigint | Rows in the snapshot. |
| `copy` | varchar | `download` or `backup`: which copy was loaded. |
| `release` | varchar | The release, for a dataset published in numbered releases (Cliopatria); null for the others. The manifest copies it. |

**`raw.loads`**

| Column | Type | Meaning |
|---|---|---|
| `fingerprint` | varchar | The fingerprint of the inputs this load read. The manifest copies it, so an edit made while the build runs leaves the graph stale. |
| `loaded_at` | timestamptz | When the load ran. |

### 3a and 3b. Transform and test (dbt)

The build runs `dbt build` on `pipeline/dbt`: `capabilities build` through dbt's Python API, Dagster through dagster-dbt, which runs the dbt command line. `dbt build` runs each model and its tests in dependency order, and stops downstream models when a test fails.

**Source tests:**

- `raw.curated_documents`: `ordinal` and `path` are unique and not null; `node_type` is not null and one of the seven known types; `id` is not null.
- `raw.wikidata_things`: `id` is unique, not null and names a curated node; `wikidata` is unique and not null; `notes` is not null.
- `raw.wikidata_quantities`: `item`, `property` and `amount` are not null.
- `raw.ore_minerals`: `id` is unique; `wikidata` and `mrds_ore` are unique and not null; `class` is one of the ore classes or `none`; `citation` and `supports` are not null; `status`, when given, is `unverified`, `secondary` or `verified`.
- `raw.wikidata_items`: `item` is not null.
- `raw.suppressed_records`: `dataset` is `mrds`, `wikidata` or `pleiades`; `record_id` and `reason` are not null.
- `raw.pleiades_sources`: `target` is not null and names a curated node; `places` is `mine` or `quarry`; `word` and `notes` are not null.
- `raw.pleiades_places`: `id` is unique and not null.
- `raw.pleiades_periods`: `key` is unique and not null; `label` is not null.
- `raw.cliopatria_polities`: `Name`, `FromYear`, `ToYear` and `geometry` are not null.
- `raw.seshat_codings`: `variable` and `record_id` are not null.
- `raw.seshat_variables`: `variable` is unique and not null; `compares` is `thing` or `worked_source`; `thing`, when given, names a curated node; `notes` is not null.
- `raw.reference_candidates`: `service` is `openalex`, `crossref` or `link`; `lookup` is `doi`, `search` or `link`; `query` and `status` are not null.
- `raw.mrds_sources`: `source_id` is not null and names a curated node; `field` is `ore` or `commodity`; `value` and `notes` are not null.
- `raw.mrds_deposits`: `dep_id` is unique and not null.
- `raw.upstream_snapshots`: `dataset` is unique and not null; `retrieved_at` is not null.

**Singular tests** (`pipeline/dbt/tests/`):

- `crosswalk_maps_to_sources`: every crosswalk row names a source.
- `crosswalk_rows_are_distinct`: no rule is listed twice.
- `stg_mrds_coordinates_are_numbers`: no published coordinate fails to read as a number.
- `pleiades_rules_target_sources_or_classes`: every Pleiades rule's target is a source or a class.
- `pleiades_periods_run_forward`: every dated Pleiades period has both years, `from_year` ≤ `to_year`, and neither is 0 (signed years have no year 0). The download already checks this; the test is a backstop for a copy made before it did.
- `dates_are_one_per_record`: no upstream record has two curated working dates.
- `dates_name_occurrences` (a warning): every curated working date names a record that is an occurrence. One that names nothing does nothing; a warning, so a refreshed download that drops a record doesn't stop the build.
- `occurrences_are_valid_points`: every occurrence is a valid point within latitude ±90 and longitude ±180.
- `cliopatria_years_run_forward`: every Cliopatria row's years, as staging reads them, are both there, run forward, and neither is 0.
- `profile_places_have_areas`: every profile with a place has an area: its place names a Cliopatria entity with borders in the profile's years. A misspelt name would otherwise leave the profile with nothing from the map, silently ([ADR 0052](../adr/0052-give-profiles-a-cliopatria-place-and-years-and-find-their-sources-on-the-map.md)).
- `profile_areas_are_valid`: every profile's area is a valid, non-empty geometry.
- `ore_minerals_are_new_and_well_formed`: a row that builds nodes has an id that clashes with no curated node (nor its `-deposit` and `mine-` ids) and a `mined_like` that is a curated route whose label names the material it mines; a rejected row has neither.
- `crosswalked_items_are_in_the_wikidata_items_snapshot`: every item either crosswalk names (rejected rows aside) is in the items snapshot; one added since the last download stops the build until it is downloaded again.
- `wikidata_crosswalk_ids_are_items`: both crosswalks, rejected ore rows included, name Q ids.
- `wikidata_units_match`: every Wikidata value is in the unit its quantity expects (`wikidata.unit`); one in another unit would otherwise be read unconverted.
- `overrides_target_upstream_values`: every override's thing is in the Wikidata crosswalk, and its quantity is read from Wikidata. A value only the curated layer gives is corrected in its own file.

Macros in `pipeline/dbt/macros/citations.sql` reduce names and titles for comparing (`plain_text`: no accents, punctuation or capitals), split a title into its distinct words (`title_words`), and measure how alike two titles are (`word_overlap`: the words they share over the words either has).

Macros (`pipeline/dbt/macros/quantity_json.sql`) turn a low and high into a quantity value as the curated layer writes it (one number, or `[low, high]`; whole numbers as integers), and read the low and high ends back out of one.

**`stg_curated__documents`** (view, `models/staging/`). One row per document, with the fields every node has as columns.

| Column | From |
|---|---|
| `ordinal`, `node_type`, `id`, `document`, `path` | Unchanged from the raw table. |
| `kind` | `document ->> 'kind'` |
| `label` | `document ->> 'label'` |

Tests: `kind` not null; `label` not null for every node (overrides have none).

**`stg_curated__quantities`** (view). One row per thing and quantity it gives: `thing_id`, `quantity`, `value` (JSON, as written), `low`, `high`.

**`stg_curated__overrides`** (view). One row per override: `id`, `thing_id`, `quantity`, `value`, `replaces_dataset`, `replaces_value`, `replaces_low`, `replaces_high`, `reason`, `references`, `path`.

**`stg_curated__quantity_properties`** (view). Each quantity that names a Wikidata property: `quantity`, `property`, and the `unit` its values must be in.

**`stg_wikidata__quantities`** (view). One row per Wikidata statement, typed: `record_id` (the item), `property`, `amount`, `low` and `high` (the bounds, or the amount when there are none), `unit`.

**`stg_crosswalk__wikidata_items`** (view). Which Wikidata item each of our things is: the rows of both Wikidata crosswalks, rejected ore minerals left out. `graph_facts` reads values through it.

**`stg_wikidata__items`** (view). One row per item: `label`, `description`, and its first `formula`.

**`stg_cliopatria__polities`** (view). One row per Cliopatria row, typed: `name`, `from_year` and `to_year` (integers, signed), `area_km2`, `type` (`POLITY` or `RELATION`), `wikipedia`, `wikidata`, `seshat_ids` (several, separated by semicolons, for a relation), `components`, `member_of` (empty fields as nulls) and `geometry`. Cliopatria ends the last range before AD 1 in year 0 (the Roman Empire's -14 to 0, then 1 to 5; five rows in v0.2.2), and no range starts in 0 or ends in -1. Signed years have no year 0, so staging reads an ending 0 as 1 BCE (-1), and a starting 0 as AD 1 ([ADR 0052](../adr/0052-give-profiles-a-cliopatria-place-and-years-and-find-their-sources-on-the-map.md)). Tests: `name` not null; `type` is `POLITY` or `RELATION`.

**`stg_seshat__codings`** (view). Seshat's codings of polities, typed: `record_id`, `variable`, `polity_id`, `polity_name`, `polity_long_name`, `polity_from_year` and `polity_to_year`, `year_from` and `year_to` (Seshat's year 0 read as Cliopatria's is), `value`, `tag`, `is_disputed` and `is_uncertain` (booleans), `description`, and `comment` (null when empty or `EMPTY_COMMENT`; 26 codings have one). A coding of no polity is left out. Tests: `record_id` not null; `value` is `present`, `absent`, `unknown` or `uncoded`.

**`stg_curated__profile_places`** (view). One row per profile with a place: `id`, `cliopatria` (the entity's name), `from_year`, `to_year`, `path`. Tests: `id` unique; every column not null.

**`stg_ore_minerals__nodes`** (view). The upstream nodes ([ADR 0045](../adr/0045-bring-ore-minerals-in-from-upstream-roast-sulphides-and-queue-the-gaps.md)): for each ore crosswalk row, three documents, with `node_type`, `id`, `kind`, `label`, `document`, `provenance` and `position` (their order after the curated nodes):

- the mineral: a material in its class, `origin: extracted`, labelled from Wikidata (capitalised; MRDS's name if Wikidata has none), described from Wikidata's description and formula and the row's `notes`, citing the row's reference;
- `<id>-deposit`: a regional source;
- `mine-<id>`: the `mined_like` route as a JSON patch, with the mineral, its deposit, its label (the template's, with the template material's name replaced) and its outputs swapped in. Its references are the template's, each made `unverified`, with `supports` prefixed "Cited for the route this copies (<template label>): ".

Each node's provenance is `{"layer": "upstream", "crosswalk": "data/crosswalks/ore_minerals.csv", ...}` with what it came from: the mineral `"dataset": "wikidata", "record": <Q id>, "url": ...`; the deposit `"dataset": "mrds", "record": "deposits listing <MRDS name> as an ore mineral"`; the route `"copied_from": <template>`. A row an agent proposed adds `"proposed_by": <run>` to all three, and its `quote` joins the mineral's reference ([ADR 0048](../adr/0048-run-agents-through-claude-code-on-a-claude-subscription.md)); empty values leave the keys out.

**`stg_mrds__deposits`** (view). One row per MRDS deposit, typed.

| Column | From |
|---|---|
| `record_id`, `name`, `url` | `dep_id`, `site_name`, `url` |
| `latitude`, `longitude` | Read as numbers |
| `country`, `admin_area` | `country`, `state` |
| `development_status`, `deposit_type` | `dev_stat`, `dep_type` |
| `ore_minerals` | `ore`, split at commas into a list |
| `commodities` | `commod1`, `commod2`, `commod3`, split at commas into one list. Names that contain a comma ("Limestone, General") split too, which is harmless: the crosswalk matches whole items. |
| `first_production_year` | `yr_fst_prd`, as an integer |
| `first_production_qualifier` | `yfp_ba`: `before` ("<", production began before that year), `after` (">"), or null |
| `record_quality` | `score`: MRDS's own A–E grade of how much the record holds |

Tests: `record_id` is unique and not null; `first_production_qualifier` is `before`, `after` or null.

**`stg_pleiades__workings`** (view). One row per Pleiades place typed as a mine (`mine-2`), a quarry (`quarry`) or the deprecated "mine, quarry" (`mine`); 830 on 2026-11-24.

| Column | From |
|---|---|
| `record_id`, `name`, `description`, `url` | `id`, `title` (null when "Untitled"), `description`, and `https://pleiades.stoa.org/places/<id>` |
| `kinds` | `mine` and/or `quarry`: the deprecated type is both |
| `materials` | `tags`, lower case, without DARE's bookkeeping (`dare:…`) and tags that repeat the type |
| `text` | Title and description, lower case, with "Iron Age" removed, for matching a whole word |
| `latitude`, `longitude` | `reprLat`, `reprLong`, as numbers |
| `location_precision` | `locationPrecision`: `precise`, `rough`, `related` or `unlocated` |
| `attested_from`, `attested_to` | `minDate`, `maxDate`, as integers (negative is BC) |
| `periods` | `timePeriodsKeys`, split into a list |

**`stg_pleiades__periods`** (view). One row per Pleiades period: `key`, `label`, and `from_year` and `to_year` as integers (null when the note gives no years).

**`stg_curated__dates`** (view). One row per curated working date in `data/dates/` ([ADR 0051](../adr/0051-write-dates-as-signed-years-and-date-workings-from-periods-and-curated-dates.md)): `id`, the record it dates (`dataset`, `record_id`), `worked_by_year`, `reason`, `references` (JSON) and `path`.

**`graph_facts`** (mart, written as Parquet). Where each quantity value comes from ([ADR 0043](../adr/0043-take-quantities-from-wikidata-with-upstream-first-and-overrides.md)): one row per thing and quantity that has a value from any layer.

| Column | Meaning |
|---|---|
| `id` | `<thing>/quantities.<quantity>`, e.g. `granite/quantities.hardness_mohs`. |
| `node_id`, `field` | The thing, and `quantities.<quantity>`. |
| `layer` | Where `value` comes from: `override`, else `upstream`, else `curated`. |
| `value` | The value the graph uses (JSON: a number or `[low, high]`). |
| `curated_value`, `upstream_value` | Each layer's value, or null. Several best-ranked Wikidata statements become one range. |
| `disagrees` | Both layers have a value and they differ. |
| `upstream` | `{"dataset": "wikidata", "record": "Q41177", "url": ..., "retrieved_at": ...}`, or null. |
| `override` | `{"id", "path", "reason", "references", "replaces", "stale"}`, or null. `stale` is true when upstream no longer has the value the override says it replaces. |

Suppressed Wikidata items are left out before the choice is made. Tests: `id` unique and not null; `node_id` not null and in `graph_nodes`; `layer` one of the three; `value` not null.

With the 2026-11-24 snapshots there are 30 facts: 18 from Wikidata and 12 curated. The curated layer has no value where Wikidata gives one ([ADR 0044](../adr/0044-require-every-upstream-dataset-with-cold-backups-in-git.md)), so none disagree.

**`graph_nodes`** (mart, `models/marts/`, written as Parquet). The built graph: the curated nodes in read order, then the upstream nodes of `stg_ore_minerals__nodes`.

| Column | Meaning |
|---|---|
| `ordinal` | Read order. |
| `node_type`, `id`, `kind`, `label` | As above. Overrides aren't nodes and are left out. |
| `document` | The full document as JSON: what the app parses. Its `quantities` are the values `graph_facts` chose, so the reasoner uses upstream values and overrides without knowing where they came from. |
| `provenance` | Where the node came from: `{"layer": "curated", "path": "<file>"}`, or an upstream node's (above). Where each of its quantity values came from is in `graph_facts`. |

Tests: `ordinal` unique and not null; `id` unique and not null, across every type of node; `provenance` not null.

**`source_occurrences`** (mart, written as GeoParquet). Where each source kind is found ([ADR 0036](../adr/0036-place-sources-and-profiles-in-space-and-time.md)). It has one row per source kind and record, for every MRDS deposit or Pleiades mine or quarry with coordinates that matches a rule and isn't suppressed. MRDS's rules are those of `mrds_sources`, plus one per upstream ore mineral: its deposit is every MRDS deposit listing it as an ore. Pleiades' are those of `pleiades_sources`: a place matches when it is of the rule's kind and names its word as a tag or whole in its title or description. A Pleiades copper, iron or tin mine is an occurrence of the ore class (copper ore and copper sulphide ore, iron ore, tin ore), since it doesn't say which ore ([ADR 0046](../adr/0046-place-ancient-mines-and-quarries-from-pleiades.md)). A record that matches two source kinds appears twice.

| Column | Meaning |
|---|---|
| `id` | `<source_id>/<dataset>/<record_id>`, e.g. `hematite-deposit/mrds/10008106`, `copper-ore/pleiades/707452`. |
| `source_id` | The source kind, or the ore class for a Pleiades mine. |
| `dataset`, `record_id` | `mrds` and the MRDS `dep_id`, or `pleiades` and the place's id. |
| `name`, `country`, `admin_area`, `development_status`, `deposit_type`, `ore_minerals`, `commodities`, `record_quality`, `url` | From staging. |
| `geometry` | A point, `ST_Point(longitude, latitude)`, in WGS 84 longitude and latitude (`OGC:CRS84`). |
| `longitude`, `latitude` | The same point as numbers, for readers without a spatial library. |
| `first_production_year`, `first_production_qualifier` | As MRDS gives them. |
| `worked_by_year` | The year by which it is known to have been worked, signed (negative BCE, no year 0; [ADR 0051](../adr/0051-write-dates-as-signed-years-and-date-workings-from-periods-and-curated-dates.md)): a curated date's, if one names the record; else MRDS's first production year, unless production began only "after" it; else, for Pleiades, the end of the place's earliest-ending dated period, a period still running (Modern, to 2100) ending in the year the places snapshot was taken. |
| `worked_by_basis`, `worked_by_note` | Where the year came from: `first production` (MRDS), `period` (with the period's label), or `curated` (with the date's reason). Null with no year. |
| `worked_by_period_end` | Pleiades: the end of the period that gave the year. Later than `worked_by_year` when the period hadn't ended (Modern, to 2100), so the map doesn't say it had ended by then. Null otherwise. |
| `worked_by_date`, `worked_by_references`, `upstream_worked_by_year`, `upstream_worked_by_note` | A curated date: its id, its references (JSON text), and the year the dataset gave, kept beside it with its note (for Pleiades, the period). Null otherwise. |
| `state` | `worked` if `worked_by_year` is known, otherwise `present` ("present, not known to be worked by then"). Pleiades: always `worked`, since it is attested; a place in no dated period has no `worked_by_year`. |
| `attested_from`, `attested_to`, `periods` | Pleiades: the years it is attested from and to, and its periods. Null for MRDS. |
| `approximate` | Pleiades: true unless its location is precise. Null for MRDS, which doesn't say. |
| `matched_on` | The rule that matched, e.g. `ore: Hematite`, `tag: copper` or `text: copper`. |
| `provenance` | `{"layer": "upstream", "dataset": "mrds" or "pleiades", "record": ..., "url": ..., "retrieved_at": ...}`. |

Tests: `id` is unique and not null; `source_id` is not null and names a node in `graph_nodes`; `dataset` is `mrds` or `pleiades`; `geometry`, `state` and `provenance` are not null; `state` is `worked` or `present`; `worked_by_basis` is one of its three, and not null when there is a year. Also the valid-points test and the dates tests above.

From the snapshot of 2026-11-22 there are 14,488 occurrences of 8 source kinds: 4,960 for malachite, 4,216 for limestone, 2,655 for hematite, 1,162 for granite, 1,083 for native copper, 238 for diamond gravel, 171 for tin gravel and 3 for flint. Of these, 1,968 have a working year; the earliest is 1505. With Pleiades' snapshot of 2026-11-24, 290 ancient mines and quarries add 421 more: 118 each for copper ore and copper sulphide ore, 94 limestone, 68 iron ore, 14 granite, 8 tin ore and 1 flint. 35,732 in all, with the ore minerals' deposits. With Pleiades' periods of 2026-11-27, 416 of the 421 Pleiades occurrences have a working year: 187 BCE, 228 from AD 1 to 1000, 1 modern; the Roman period (ending AD 300) dates 224 of them.

The marts' `external` materialization (a dbt-duckdb feature) writes each result to `build/graph/<model>.parquet` instead of keeping it as a table in the warehouse. Two quirks matter to readers of a mart that comes out empty (for example `source_occurrences.parquet` from a dataset with no matching records):

- dbt-duckdb writes an empty table as **one row of nulls**, so its columns keep their types. Skip rows whose `id` is null; the manifest's counts already do.
- DuckDB writes no GeoParquet metadata for a file with no rows, so `geometry` reads back as WKB bytes. Cast it (`geometry::geometry`) before using spatial functions.

**`profile_areas`** (mart, written as GeoParquet). Each profile's area ([ADR 0052](../adr/0052-give-profiles-a-cliopatria-place-and-years-and-find-their-sources-on-the-map.md)): the union (`ST_Union_Agg`) of its Cliopatria entity's polygons in every row whose years overlap the profile's. One row per curated profile with a place (`origin` `curated`), and one per polity Seshat codes that Cliopatria gives borders (`origin` `seshat`, id `seshat-<polity>`, [ADR 0053](../adr/0053-compare-the-graph-with-seshats-codings-of-polities-in-the-build-only.md)): its years are the polity's, and its area is the union of Cliopatria's polity rows (not relations, whose borders are the whole relation's) that carry its Seshat id and overlap them. `profile_occurrences` and `profile_sources` work for both; the app loads only curated ones, and the date queue counts only curated ones.

| Column | Meaning |
|---|---|
| `id` | The profile. |
| `origin`, `label`, `seshat_polity` | `curated` or `seshat`; for a generated profile, the polity's name and Seshat id. |
| `cliopatria`, `from_year`, `to_year` | Its place and years, as the profile gives them; for a generated one, every entity whose rows carry the id, and the polity's years. |
| `cliopatria_rows`, `cliopatria_from_year`, `cliopatria_to_year` | How many of Cliopatria's rows made the area, and the years they cover, which can start before the profile's and end after them. |
| `wikidata` | The entity's Wikidata item, from one of those rows. |
| `geometry` | The area. |
| `geojson` | The area as GeoJSON, for the app, which reads it without a spatial library. |
| `cliopatria_release` | The Cliopatria release it came from. |

Tests: `id` unique and not null; `origin` `curated` or `seshat`; `geojson` not null; `profile_places_have_areas`; `profile_areas_are_valid`. With Cliopatria v0.2.2, Middle Kingdom Egypt (2050–1650 BCE) comes from 2 rows, 2000–1601 BCE; and 268 of Seshat's polities have generated profiles.

**`history_codings`** (mart, written as Parquet). What Seshat says each generated profile's polity had: one row per polity and crosswalked variable, `history` `present` if coded present in any of its years, else `absent` if coded absent, else `unknown`; with `compares` and `thing` from the crosswalk, Seshat's `tags`, `disputed`, and the codings' `records`. CC BY-SA 4.0, in the build only. Tests: `id` unique and not null; `history` one of the three.

**`profile_occurrences`** (mart, written as Parquet). Each occurrence inside each profile's area (`ST_Contains`), with `worked_by_then`: its `worked_by_year` is no later than the profile's last year. Columns `id` (`<profile>/<occurrence>`), `profile_id`, `occurrence_id`, `source_id`, `worked_by_then`. The map marks these places; a place can be inside many areas, so they aren't a column of `source_occurrences`. Tests: `id` unique and not null; `occurrence_id` names an occurrence.

**`profile_sources`** (mart, written as Parquet). Which sources each profile had from the map: one row per profile and source kind with a place inside its area. `availability` is `yes` when one of them was worked by the profile's last year, `maybe` when none is known to have been. With `source_kind` (`source`, or `category` for an ore class, which is never added to a selection), the counts `worked_by_then` and `not_known_worked`, and up to five `examples` (id, name, dataset, year), the earliest worked first. A source kind with nothing inside has no row: it isn't in the area. Tests: `id` unique and not null; `availability` `yes` or `maybe`; `source_kind` not null. Middle Kingdom Egypt has 35 places of 7 source kinds inside, none worked by 1650 BCE: all maybes.

**`curation_queue`** (mart, written as Parquet). The gaps the build found, as a to-do list ([ADR 0045](../adr/0045-bring-ore-minerals-in-from-upstream-roast-sulphides-and-queue-the-gaps.md)). One row per item:

| Column | Meaning |
|---|---|
| `id` | `<kind>/<subject>`. |
| `kind` | `reported`, `date_unknown`, `ore_candidate`, `extracted_without_route`, `source_without_places`, `route_unverified`, `upstream_disagreement`, `stale_override`, `unread_reference` or `unmatched_place`. |
| `subject`, `label` | What the item is about: an MRDS ore name (lower case), a node or fact id, a work's check id (`ref-…`, labelled with its citation), or an upstream record (`pleiades:<id>`, `mrds:<dep_id>`, labelled with its name), and how to show it. |
| `detail` | What is missing, and what to do. |
| `priority` | For reports, the number of open issues about the fact; for undated places, the number of profiles they would answer for; for ore candidates, the number of MRDS deposits of copper, iron or tin listing the mineral as an ore; for unread references, the number of routes citing the work; for unmatched places, the number of places; otherwise null. |
| `evidence` | JSON: the deposits and metals for a candidate, the values behind a disagreement, and so on. |

A report is every open issue about one fact (by the fact the app's link named; an issue naming none is an item of its own, `#<number>`), labelled with the node's label, listing each issue, with the runs and references they name in `evidence`. Reports come first, before every other kind: someone told us the graph is wrong ([ADR 0050](../adr/0050-report-withdraw-and-recheck-agent-facts.md)). An undated place (`date_unknown`) is a mine, quarry or deposit inside a profile's area, of a source the profile has only as a maybe and doesn't list (a listed source is had anyway, and an ore class is never added, so a date for either changes no answer): a cited date that it was worked by the profile's last year would make it a yes. One item per upstream record, which can be an occurrence of several source kinds, saying which profiles and sources it would answer for and the year its dataset gives, if any ([ADR 0052](../adr/0052-give-profiles-a-cliopatria-place-and-years-and-find-their-sources-on-the-map.md)). The kinds sort by name after reports, so these come next. An ore candidate is a mineral listed on at least 20 such deposits and not yet reviewed: in neither the ore crosswalk nor `mrds_sources`. An unmatched place group is the located Pleiades mines and quarries that no rule matches and none suppressed, by a material they name (gold, marble…), or naming none. They come last, after every other kind: where a material was found matters least to the app's questions ([ADR 0046](../adr/0046-place-ancient-mines-and-quarries-from-pleiades.md)). An unread reference is a work not yet verified everywhere it is cited: the reading queue, ranked by how many routes cite it, saying what the check found and offering a free copy ([ADR 0047](../adr/0047-check-citations-against-openalex-and-crossref.md)). Tests: `id` unique and not null; `kind` one of the ten; `detail` not null. With the 2026-11-24 snapshots there are 264 items: 135 ore candidates (galena first, on 6,326 deposits), 49 routes with only unverified references, 2 sources with no places, 43 unread references (Craddock and Tylecote first, 11 routes each), and 35 groups of unmatched places (236 naming no material, then gold, 100). With Cliopatria's borders (2026-11-27), 2 undated places inside Middle Kingdom Egypt's area join them (Aswan's iron mines and Bahariya). `uv run capabilities queue` prints them.

**`stg_references__cited`** (view). Every reference in the graph, one row per use: `node_id`, `node_type`, `citation`, `doi` and `url` (with whitespace trimmed from both ends, as the download trims it), `status`, and `copied`: true for a mining route copied for an ore mineral, whose references are its template's, marked unverified (ADR 0045). It walks each document with `json_tree`, so a reference nested anywhere (a route's, a profile item's, an override's) is found: in the curated documents, example jobs included, and in the upstream nodes (an ore mineral's reference, and those a copied mining route keeps).

**`stg_references__candidates`** (view). The candidates of `raw.reference_candidates`, typed (`rank`, `year` integers; `score` a double; `doi` lower case), with `title_words`, `main_title_words` (before a colon) and `plain_authors` for comparing. Link rows are left out.

**`reference_checks`** (mart, written as Parquet). Every cited work, checked ([ADR 0047](../adr/0047-check-citations-against-openalex-and-crossref.md)). From the citation it reads the year in brackets, the title after it (up to the first full stop, without an edition), and the first author's surname at the start. A candidate's title score is the `word_overlap` of the two titles, whole or before a colon, whichever is higher. A candidate is the work when its title scores at least 0.8, it isn't a review, its authors include the surname, and its year is the cited year give or take one (another edition is only possible). The surname must be a whole word among the authors (Fall isn't Fallon). A review (`book-review`, `review`) with the title, from the cited year to five years after, is a review of it. A title scoring at least 0.5 is a possible match. The best candidate is the work, else a review, else a possible match, by title score, closeness of year, OpenAlex first, then rank.

| Column | Meaning |
|---|---|
| `id` | `ref-` and the first 12 hex digits of the citation's MD5. |
| `citation`, `doi` | The work, and the DOI cited for it (the largest, if uses disagree; `citations.py` makes the same choice). |
| `statuses`, `verified` | The statuses its uses give, and `verified` when every use is, leaving out copied routes: they follow their template, where a person reads the work. A work cited in the ore crosswalk takes the row's `status`. |
| `cited_by`, `routes` | The nodes citing it, and how many are routes (copied mining routes included). |
| `result` | `found`, `review_found`, `possible`, `not_found`, `doi_disagrees` (the DOI cited leads to a different work), `not_searched` (a web page or undated work) or `not_checked_yet` (not looked up the way it is cited now: cited since the last download, or its DOI added or changed since). |
| `note` | Why, in words: what differs for a possible match ("the year differs (cited 1992, found 1978): perhaps another edition"), and the meaning of the other results. |
| `match_service`, `match_id`, `match_doi`, `match_title`, `match_year`, `match_authors`, `match_type`, `title_score` | The record matched, for a work found, a review, a possible match or a wrong DOI's work. |
| `free_copy` | For a work found only: OpenAlex's PDF link, else its best open-access link, for the record matched or another OpenAlex record with its DOI. Not for a review or a possible match, whose copy may not be the work. |
| `links` | JSON: each URL cited for the work, its `status` and `state`: `works` (2xx or 3xx), `refused` (401, 403 or 429: the site turns automated requests away) or `broken` (any other answer, `unreachable`, or `not a web address`). |
| `checked_at` | When the candidates were retrieved. |

Tests: `id` and `citation` unique and not null; `result` one of the seven; `cited_by` not null. A check never changes a reference's status. With the lookup of 2026-11-24: 16 works found, 4 known only by reviews, 5 possible, 2 not found and 16 not searched; 23 of 24 links work and Britannica's refuses; 4 works have a free copy.

### 4. Publish

The build counts the rows in each Parquet file and writes **`build/graph/manifest.json`**, with the fingerprint recorded at load time:

| Field | Meaning |
|---|---|
| `format_version` | The artifact's shape (`FORMAT_VERSION` in `built.py`, now 7: `history_codings.parquet` was added, and generated profiles to `profile_areas`). Bumping it makes every older build stale. |
| `fingerprint` | SHA-256 over the path and bytes of every input file and of the pipeline's code (below). |
| `built_at` | UTC time of the build. |
| `git_commit` | The commit checked out, if git is available. |
| `target` | Where dbt built it: `local` (the warehouse) or `lakehouse` (Iceberg tables, [Lakehouse](#lakehouse)). |
| `tables` | Row count per file, e.g. `{"graph_nodes.parquet": 203, "source_occurrences.parquet": 39541, "curation_queue.parquet": 264, "profile_areas.parquet": 269, "history_codings.parquet": 1340, …}`. |
| `upstream` | The snapshot loaded for every dataset: `url`, `retrieved_at`, `sha256`, `rows`, `license`, and `copy` (`download` or `backup`); and `release` for Cliopatria. |
| `lakehouse` | Only once the raw tables were published from this build's inputs: the catalog, and each raw table's Iceberg snapshot id (`null` for a table that has always been empty). See [Lakehouse](#lakehouse). |

The manifest is written **last**. If anything fails earlier, no manifest matches the current inputs, so the failed build is never read as current.

## Lakehouse

When the local lakehouse is running, the raw tables are also kept as [Apache Iceberg](technologies/apache-iceberg.md) tables in an [Apache Polaris](technologies/apache-polaris.md) catalog on [SeaweedFS](technologies/seaweedfs.md), where any engine can read them ([ADR 0054](../adr/0054-run-a-local-lakehouse-on-seaweedfs-polaris-and-postgres-in-docker-compose.md); `lakehouse.py`). It is optional: the build, the tests and the app never need it, and the DuckDB warehouse stays the build's engine.

**The stack** is `deploy/compose/compose.yaml`, in [Docker Compose](technologies/docker-compose.md): SeaweedFS, Postgres (Polaris's entities), a job that bootstraps Polaris's realm, Polaris, and Spark Connect in the `spark` profile. `deploy/compose/lakehouse.sh up` writes `deploy/compose/.env` with random keys the first time, starts the services, and runs `capabilities lakehouse setup`, which creates whatever is missing:

| What | Name | Notes |
|---|---|---|
| Bucket | `lakehouse` | On SeaweedFS. |
| Catalog | `capabilities` | On `s3://lakehouse/capabilities`. `stsUnavailable`, no client endpoint, dropping purges files. |
| Namespaces | `raw`, `staging`, `marts` | `raw` is written today; staging and marts come with slice 5b. |
| Principal `pipeline` | its principal role and catalog role, `pipeline` | `CATALOG_MANAGE_CONTENT`; S3 key `pipeline`, which may write. |
| Principal `reader` | its principal role and catalog role, `reader` | Lists and reads tables and views only; S3 key `reader`, which may only read. DuckDB's checks and Trino use it. |

**Publishing.** After a build, `capabilities lakehouse publish`, or the Dagster asset `lakehouse/raw`, copies each table in DuckDB's `raw` schema to `raw.<table>`, as the pipeline. JSON columns become text, timestamps UTC, and Cliopatria's polygons stay WKB bytes. A table whose content changed is overwritten as a new snapshot, whose properties carry the build's fingerprint (`capabilities.fingerprint`) and a hash of the content (`capabilities.content-sha256`). An unchanged table gets no snapshot, and an always-empty one none at all, since DuckDB can't read PyIceberg's empty manifest list. A new column is added to the table's schema before it is written. The snapshot ids go to `build/lakehouse.json` and into the manifest when it is the same build's. The asset runs after `graph_manifest`, so a stopped lakehouse fails only itself.

**Reading.** DuckDB attaches the catalog as the reader (`attach_duckdb`), Trino uses it as the reader too, and Spark, through Spark Connect, uses it as the pipeline (the check writes a table). `capabilities lakehouse check` counts every table as the catalog records it and as DuckDB reads it; with `--spark`, as Spark reads it too, and then Spark writes `staging.engine_check`, DuckDB reads it, and Spark drops it.

On 2026-11-28, publishing the 18 raw tables from nothing took about 6 seconds, and a second publish wrote nothing. Going from an empty stack to every table checked in both engines took 69 seconds.

### Building on the lakehouse

`uv run capabilities build --lakehouse` builds staging and marts in the lakehouse too ([ADR 0055](../adr/0055-run-dbt-on-duckdb-against-iceberg-with-a-materialization-of-our-own.md)). In Dagster, set `CAPABILITIES_DBT_TARGET=lakehouse` before loading the definitions. The steps:

1. **Load**, as always, into the DuckDB warehouse. The fingerprint is taken there.
2. **Publish** the raw tables to Iceberg (above), and **purge** every table in `staging` and `marts`. dbt builds them from nothing, and DuckDB's own drop would leave their files behind.
3. **`dbt build --target lakehouse`.** DuckDB attaches Polaris as `lake`, as the pipeline principal, with keys from `deploy/compose/.env` in the environment. Sources read `lake.raw.*`. Each staging model and mart uses the `iceberg_table` materialization (`pipeline/dbt/macros/iceberg.sql`):
   - It writes `lake.staging.<model>` or `lake.marts.<model>`, with JSON as text and geometries as WKB, in a format 2 table every engine reads.
   - It creates a DuckDB view of the model's name, in `build/lakehouse.duckdb`, that casts them back. `ref()` and the tests read that view, so the models are the same SQL as locally.
   - Each mart is also written to `graph/<mart>.parquet`, as the `external` materialization writes it.
4. **Write the manifest**, with `"target": "lakehouse"` and the raw tables' snapshots.

The artifact is the same either way. On 2026-11-28, every mart had the same column types and rows from both targets, from the command line and from Dagster. A lakehouse build took about 35 s, against 23 s locally. Staging and marts keep one snapshot each; their history is the raw snapshots the manifest names.

Two models depended on row order, which the lakehouse changed, and now take an explicit one: `profile_areas`' `st_union_agg` and its `arg_max` of the Wikidata item.

**Trino** (`deploy/compose/lakehouse.sh trino`, then `lakehouse.sh sql '<query>'`) is a third engine on the same tables. It runs one at a time with Spark.

### The audit log, history and upkeep

These are described in [ADR 0056](../adr/0056-keep-the-lakehouse-history-the-audit-log-and-its-upkeep.md); the code is in `lakehouse_audit.py`, `lakehouse_history.py`, `lakehouse_maintenance.py` and `lakehouse_verify.py`.

**The audit log's copy.** `capabilities lakehouse audit`, or the Dagster asset `lakehouse/audit`, appends to `audit.run_starts`, `audit.calls`, `audit.checks`, `audit.outcomes` and `audit.run_ends` the rows of every run that has ended since the last copy. Each copy is one snapshot per table. JSON is kept as text. `audit/agents.duckdb` stays the record, and the agents never write to the lakehouse.

**Builds and time travel.** Each raw snapshot's properties name its build (`capabilities.build`, when the build loaded its inputs) and fingerprint.
- `capabilities lakehouse builds` lists the builds the lakehouse remembers, from `raw.loads`' snapshots.
- `capabilities lakehouse diff <before> <after> [--table t]` compares each raw table at two builds, reading each at the snapshot that build left it in. It reports rows added and removed, with examples, and columns added and removed. A build is named by its fingerprint, the start of it, `previous` or `latest`.

**Upkeep.** `capabilities lakehouse maintain [--keep N]`, or the Dagster job `lakehouse_maintenance`, runs Iceberg's procedures through Spark Connect. Start Spark first with `lakehouse.sh spark`.

| Procedure | On | Does |
|---|---|---|
| `expire_snapshots` | raw, audit | Forgets snapshots and deletes the files only they used. A raw table keeps the snapshot it was in at each of the last N builds (default 10) and its current one; an audit table keeps its last N. Snapshots are expired by id, with expiry by age turned off (`older_than` the epoch), which Iceberg would otherwise also apply (5 days). A lakehouse from before snapshots named their builds has no builds to keep: each raw table keeps only its current snapshot. |
| `rewrite_data_files`, `rewrite_manifests` | raw, audit | Compacts small files. |
| `remove_orphan_files` | every table | Deletes files older than 24 hours that no snapshot uses (Iceberg's own limit), listed through the table's S3 client (`prefix_listing`). |

**Schema evolution.** An upstream column is taken on purpose, in five steps:

1. A dataset that publishes a new column fails its download, because the columns are checked against `columns` in `upstream.py`.
2. To take it, add it to `columns`, to the staging model and to its tests.
3. Download in Dagster, then `capabilities backup`.
4. The next publish adds the column to the raw table. Older snapshots read it as empty, and `lakehouse diff` names it under "columns added".
5. A copy taken before the column (an older backup) loads with it empty: the loader gives each raw table its dataset's columns now (`add_missing_columns`), so staging reads it from either copy, and the Iceberg table keeps it. A column leaves a table only when someone drops it.

Seshat's `comment` was the first to take this path, on 2026-11-28. `lakehouse diff previous latest --table seshat_codings` then showed `raw.seshat_codings: 1,820 → 1,820 rows, 0 added, 0 removed`, with `columns added: comment`.

**M5's done-when check.** `capabilities lakehouse verify [--spark]`:
1. builds locally and keeps the graph in `build/verify-local-graph/`;
2. builds on the lakehouse;
3. compares every mart;
4. copies the audit log;
5. counts every table in each engine.

`deploy/compose/lakehouse.sh rebuild` does that from an empty lakehouse. On 2026-11-28 it took 108 s: the same nine marts, and 50 tables agreeing in the catalog, DuckDB and Spark.

## Comparison with history

After the build, the `backtest` asset, or `uv run capabilities backtest`, compares the graph with Seshat ([ADR 0053](../adr/0053-compare-the-graph-with-seshats-codings-of-polities-in-the-build-only.md); `history.py`). For each generated profile it explores from the sources worked in its area by its last year, nothing hand-picked, and compares each crosswalked variable: a thing (is it reached?) or `worked_source` (was a place in the area worked by then?).

**`backtest_results.parquet`**: one row per polity and variable, with what `history_codings` says, `graph` (`yes`, `maybe` or `no`), `outcome` (`agree`, `history_yes_graph_no`, `graph_yes_history_no`, or `unknown` when Seshat doesn't know or the graph says maybe), the sources `had`, and for a no, `missing`, `reason` and `cause`:

The cause is the least it takes, widening what the polity had, to reach it:

- `ore_unrecorded`: with the sources of the ore classes that have a mine worked there by then; which ore isn't recorded, so it can't be had. `missing` names the classes.
- `undated`: with every place mapped there, worked by then or not; `missing` names the places a date is needed for (and the reason, any worked ore-class mine needed as well).
- `absent`: not even with every place mapped there. `missing` is what is still missing then, so it names what the area lacks, not what is there undated: the raw ingredients one of which would be enough (one step away), else the needs every route shares that aren't met.

**`graph_gaps.parquet`**: what history shows and the graph can't reach, grouped by thing and cause (and, for absent, by what is missing; the id keeps a short digest of it, and `missing` the list), with how many polities and ten examples. **`backtest.json`**: when it ran, the fingerprint of the build it compared, and the counts. While that fingerprint is the manifest's, `load_queue` adds each gap as a `history_gap` item.

With the snapshots of 2026-11-27: 268 polities, 1,340 comparisons; 260 agree, 667 Seshat yes and graph no (313 absent, 214 undated, 140 ore unrecorded), 5 graph yes and Seshat no, 408 unknown; 13 gaps, tin bronze first: in 98 polities only tin is missing (tin-bearing gravel would do), in 57 copper too. It takes about ten seconds. Everything here is CC BY-SA 4.0 and stays in the build.

## Orchestration (Dagster)

The same steps are Dagster assets ([Dagster](technologies/dagster.md)). `assets.py` defines them, and `definitions.py` is the module Dagster loads, building into the same build directory as `capabilities build`.

| Asset | Group | Step | Checks |
|---|---|---|---|
| `upstream/mrds_deposits`, `upstream/wikidata_quantities`, `upstream/wikidata_items`, `upstream/pleiades_places`, `upstream/pleiades_periods`, `upstream/cliopatria_polities`, `upstream/seshat_codings`, `upstream/reference_candidates`, `upstream/github_reports` | upstream | Download (`fetch_or_fall_back` in `upstream.py`), or the cold backup when the network fails. Their URLs come from the `downloads` resource (`openalex_url` and `crossref_url` for the references; `cliopatria_url` for the release and `cliopatria_archive` for the zip at its tag; `seshat_url` and `seshat_pause_s`), which tests point at a local zip or gzip, local stand-ins for the SPARQL endpoint, for OpenAlex and Crossref and for GitHub's issues, or a port that refuses connections. | None |
| `raw/curated_documents`, `raw/mrds_sources`, `raw/wikidata_things`, `raw/ore_minerals`, `raw/suppressed_records`, `raw/pleiades_sources`, `raw/mrds_deposits`, `raw/wikidata_quantities`, `raw/wikidata_items`, `raw/pleiades_places`, `raw/pleiades_periods`, `raw/cliopatria_polities`, `raw/seshat_codings`, `raw/seshat_variables`, `raw/reference_candidates`, `raw/github_reports`, `raw/upstream_snapshots` | raw | Load (`load_inputs`): one multi-asset, since the fingerprint is taken once before anything is read. The keys are the dbt sources' keys, so lineage runs into dbt. | The source tests above |
| `stg_curated__documents`, `stg_curated__quantities`, `stg_curated__overrides`, `stg_curated__quantity_properties`, `stg_crosswalk__wikidata_items`, `stg_wikidata__items`, `stg_ore_minerals__nodes`, `stg_mrds__deposits`, `stg_wikidata__quantities`, `stg_pleiades__workings`, `stg_pleiades__periods`, `stg_curated__dates`, `stg_cliopatria__polities`, `stg_curated__profile_places`, `stg_seshat__codings`, `stg_references__cited`, `stg_references__candidates`, `stg_github__reports` | staging | dbt views | Their tests above |
| `graph_facts`, `graph_nodes`, `source_occurrences`, `profile_areas`, `profile_occurrences`, `profile_sources`, `history_codings`, `reference_checks`, `curation_queue` | marts | dbt marts, written as Parquet | Their tests above |
| `graph_manifest` | marts | Publish (`write_manifest`) | None |
| `backtest` | marts | The comparison with history (`write_backtest` in `history.py`), after the manifest | None |
| `lakehouse/audit` | lakehouse | Copy the agents' audit log to the lakehouse's `audit` namespace: ended runs not yet copied (`publish_audit` in `lakehouse_audit.py`). Defined once the lakehouse is set up | None |
| `lakehouse/raw` | lakehouse | Publish the raw tables to Iceberg (`publish_build` in `lakehouse.py`), after the manifest. Defined only once `deploy/compose/.env` exists, so `--assets '*'` works without the lakehouse, and not on the lakehouse target, where the raw step publishes them | None |

**The agent job.** `agent_curation` is a job, not an asset, so "Materialize all" never starts it. Its one op, `curate`, takes its task, size and settings as run config (`task`, `items`, `names`, `evaluate`, `find_only`, the two models and their efforts, the usage thresholds, `pull_request`, `base`) and the `downloads` resource for the gate's downloads. See [Agent curation](#agent-curation). `agent_recheck`, also a job and only started by hand, checks merged agent facts again; see [Withdrawing and re-checking](#withdrawing-and-re-checking). `lakehouse_maintenance` (once the lakehouse is set up) runs Iceberg's upkeep through Spark, with `keep` as run config; see [The audit log, history and upkeep](#the-audit-log-history-and-upkeep).

Every dbt test that belongs to one model or source is an asset check (94 today). Tests that compare two tables, such as `crosswalk_maps_to_sources`, still run in `dbt build` but aren't attached to an asset. "Materialize all" downloads every dataset again, and looks up every cited work; to rebuild from the snapshots you have, select everything except the `upstream` group. Loading the definitions runs `dbt parse` first, so the asset list always matches the dbt project. dbt's files for each Dagster run go in `build/dbt/target/<run>/`.

## Agent curation

Agents work through the curation queue, one task a run: ore candidates, for which they propose rows of the ore crosswalk, or routes whose references are all unverified, for which they propose a quoted source ([ADR 0035](../adr/0035-propose-curated-facts-with-audited-agents.md), [ADR 0048](../adr/0048-run-agents-through-claude-code-on-a-claude-subscription.md), [ADR 0049](../adr/0049-have-agents-quote-sources-for-unverified-routes.md), [Claude Code agents](technologies/claude-code-agents.md)). The run, the curator, the usage thresholds, the library of sources, the audit log, the gate and the pull request are the same for both; a task (`agents/task.py`) supplies its items, what a passage must say, its prompts, proposal, checks and the files it changes. The diagram and table below follow ore candidates; [Route sources](#route-sources) says what differs. It is a stage beside the build, not in it: started by hand, it reads the built graph's queue and ends in a draft pull request against the curated layer, which a person merges or closes. Nothing an agent proposes reaches the built graph until then.

```
curation_queue.parquet ──▶ ore candidates, top N ──▶ for each, one at a time:
                                                     find, in code: Wikidata item (search, mineral species),
                                                     sources (pages the repository cites, OpenAlex open-access works),
                                                     passages (sentences naming the mineral and ore or smelting)
                                                       ▼ (no item or no passages: skipped, no model asked)
                                                     proposer (claude -p: no tools) chooses a class and a passage
                                                     ──▶ code makes the row: quote, citation and URL from the passage
                                                       ▼
                                                     mechanical checks: class and template, Wikidata item, id, site,
                                                     page downloaded by us (HTML, PDF, text), quote on it word for word
                                                       ▼ (fail: back to the proposer, with the reasons; two proposals at most)
                                                     reviewer (claude -p: no tools) reads the downloaded page ──▶ accept / revise / reject
accepted rows ──▶ temporary worktree, branch agents/<run>, from origin/main:
                  write the crosswalk ─▶ download Wikidata items and quantities, OpenAlex and Crossref ─▶ build and test
                  ─▶ drop a row whose cited DOI leads to another work, and check the rest again
                  ─▶ back up the three snapshots, regenerate CREDITS.md, write data/agent_runs/<run>.json
                  ─▶ commit, push, gh pr create --draft
every call, check and outcome ──▶ audit/agents.duckdb (append-only), and the run's summary to audit/runs/<run>.json
```

| Step | Code | What it checks or writes |
|---|---|---|
| Preflight | `claude.check_login`, `branch.check_gh` | `claude auth status` says `claude.ai` and no API key is set; `gh` is logged in. Before anything is spent. |
| Items | `ore_candidates.queue_candidates`, `evaluation_set` | The first N `ore_candidate` items of the current build's queue, most widely listed first. An evaluation takes the minerals a person decided instead, treating their rows as undecided. |
| Find | `sources.Library`, `sources.known_sources`, `web.py` | The Wikidata item: `wbsearchentities` for the name, keeping the item called exactly that that is an instance of *mineral species* (Q12089225) or a subclass of a class of minerals (a parent whose English label says "mineral"); a one-word name is tried again as "native <name>"; an item the ore crosswalk has is skipped as decided, and a curated thing's item is left to a person. Every search hit is recorded with why it was or wasn't taken; only the classes the decision needs are looked up. The sources: pages the repository cites (crosswalk rows and the curated layer's references; an evaluation leaves out pages only the evaluated rows cite), then OpenAlex's open-access works for "<mineral> archaeometallurgy" and "<mineral> ancient smelting" (five each), each downloaded once a run. The passages: sentences of 40 to 1,000 characters naming the mineral and ore, smelting, roasting or a metal, with the sentence either side, never a caption; three a source, twelve in all, ranked across sources. No item or no passages: the item is `skipped`, and no model is asked. |
| Choose | `curate.Curator`, `prompts/ore_proposer.md` | Sonnet 5.5 at medium effort by default (`proposer_model`, `proposer_effort`), no tools, 3 turns, answering to `proposal_schema`: decision, class or `none`, the passage's number, supports, notes; or `unsure`. Code makes the proposal: the quote is the chosen sentence, the citation and URL its source's (the repository's own citation, or one made from OpenAlex's record). |
| Check | `ore_candidates.check`, `web.py` | The class has a route to be mined like (the one its rows use); the Wikidata item exists, wasn't merged, is called the mineral's name, and is in no crosswalk; the id is new; the site may be cited (not Mindat); the page is on the public web (never this machine or its network, nor a redirect there) and loads; the quote (40 to 1,000 characters) is on it word for word, ignoring case and typography, and names the mineral. |
| Challenge | `prompts/ore_reviewer.md` | Sonnet 5.5 at high effort by default (`reviewer_model`, `reviewer_effort`) with no tools, 3 turns: the proposal, the Wikidata item and 2,500 characters each side of the quote, as downloaded. `task.review_schema`: accept, revise or reject, with objections. Reviewing a revision, it is shown the changes it asked for, and judges whether they were made before raising anything new. |
| Gate | `branch.gate`, `branch.work_check` | Validates the worktree's data (`capabilities validate`), downloads `wikidata_items`, `wikidata_quantities` and `reference_candidates` for it, and builds it. The citation check's result is noted on each row; only `doi_disagrees` (the DOI cited leads to another work) drops one, since the row's own page was downloaded and its quote found. A rejected mineral's (`none`) isn't looked up. |
| Publish | `branch.publish` | The crosswalk, the three refreshed backups, `CREDITS.md` and `data/agent_runs/<run>.json`, in one commit on `agents/<run>` (`feat(data): agent proposals for …`); a draft pull request titled "Agent proposals: …". Text from pages and agents in its body can't mention anyone on GitHub. |

If OpenAlex refuses a search (429: its free daily allowance is spent), the run stops there, as it does at the plan's limit, rather than skip items as if nothing spoke of them; `OPENALEX_API_KEY` raises the allowance. Other failed searches are listed in the summary (`sources.openalex_failures`), with how every page download answered (`sources.page_statuses`).

`names: ["Gold", "Silver"]` runs the items named (minerals by MRDS name, routes by id), in that order, instead of the top of the queue (a mineral the queue doesn't list is run all the same, a route only if it is a curated one; an evaluation lists in its summary, as `not_evaluated`, any it has no answer for); tests name theirs, so they don't depend on what the queue holds.

`find_only: true` runs the *Find* step alone and records what each item would be offered, asking no model: it uses none of the plan, only OpenAlex searches and downloads.

A run stops before its next item when the plan's five-hour usage, as Claude Code last reported it, reaches `stop_at_five_hour` (0.8) or the weekly reaches `stop_at_seven_day` (0.9), and at once if a call says the limit is reached. A call that fails still reports what it used, and that counts. The thresholds are shares (0.8, not 80): a run refuses anything outside 0 to 1, which would never stop it. What was accepted before it stopped still goes through the gate.

### Route sources

`task: route_sources` ([ADR 0049](../adr/0049-have-agents-quote-sources-for-unverified-routes.md), `agents/route_sources.py`) works through the queue's `route_unverified` items that are curated routes; the mining routes copied for each ore mineral follow their template, and the pull request names a template's copies. Where it differs from ore candidates:

| Step | What it does |
|---|---|
| Find | No Wikidata item. The sources: the route's own references' pages first (a reference's URL, or the free copy OpenAlex lists for a work the citation check `found`, read from `reference_checks.parquet`), then the pages the repository cites, then OpenAlex's open-access works for "<label> archaeology" and "<label> experimental archaeology". A passage names what the route makes (its thing; for a route that does something, its tools and technique) and something else of it (its materials, tools or technique, or what it does, from its label's first word unless that is as broad as "making", in a verb's own forms: "alloying" finds "alloyed", never "allow"). A sentence starting with a number, or carrying a journal's volume and issue (a PDF's running header), is never offered, for either task. |
| Choose | `prompts/route_proposer.md`: the route as a person reads it (what it makes, what it takes and under what conditions, its notes, its references and what each supports), and the passages, those from its own references marked. It answers with a passage's number and what it supports, or `unsure`. A passage from one of its own references becomes a quote for that reference (with the page's URL if it had none), keeping what it says it supports; any other becomes a new reference, its citation the repository's or OpenAlex's. |
| Check | A new reference cites a work the route doesn't (citation or URL) and says what it supports; an existing one has no quote yet and is `unverified` (a route named for a run needn't be in the queue, and a person's verified or secondary reference never takes an agent's quote); then the site, page and quote checks of ore candidates, and that the quote names what the route makes or uses. |
| Challenge | `prompts/route_reviewer.md`: the route, its references, the proposal and the page around the quote. |
| Gate and publish | `RouteSources.write` edits the route's file as text (`agents/yaml_edit.py`): the reference's lines are inserted, or the fields into one (found by its citation, as the base branch may order the references differently than the run's copy), and the file is parsed again; an edit that changes anything else, or a file whose references aren't a block list, is refused. A change that can't be written rejects only its item: the gate checks the rest. Every reference stays `unverified`, with `proposed_by`. The commit holds the route files, not the crosswalk. |

There is no evaluation set: `evaluate: true` refuses the task. Once merged, the queue's item for a route with a quote says "A quote is ready to check".

**The audit log** (`audit/agents.duckdb`, not in git; `agents/audit.py`). Rows are only ever added:

| Table | One row per |
|---|---|
| `run_starts` | Run started: its id, task (`recheck` for a re-check), mode (`propose`, `evaluate`, or a re-check's `checks` or `checks and review`), settings with the prompts' versions, login method and plan, and git commit |
| `calls` | Call to an agent: item, attempt, role, prompt version, model (the alias asked for and the model it ran on) and settings, the prompt, the answer, every tool call (searches and URLs), token usage, API-equivalent cost, the plan's usage after it, turns, time, error, and every event printed |
| `checks` | Mechanical check: its name, whether it passed, and why |
| `outcomes` | Item's outcome (`accepted`, `rejected`, `sent_back`, `unsure`, `failed`; for a re-check, each fact's `holds`, `fails`, `objected` or `failed`) and reason, with the row when accepted. A later row for the same item (dropped at the gate) supersedes an earlier one |
| `run_ends` | Run finished, however it ended (an error too): why it stopped early, if it did, the outcomes, the pull request, and the usage |

```python
import duckdb
duckdb.sql("select run_id, item, outcome, reason from 'audit/agents.duckdb'.outcomes order by recorded_at").show()
duckdb.sql("select run_id, role, count(*), sum(cost_usd) from 'audit/agents.duckdb'.calls group by all").show()
```

## Withdrawing and re-checking

Agents' facts that turn out wrong are found by readers' reports and by re-checks, and taken out by withdrawals ([ADR 0050](../adr/0050-report-withdraw-and-recheck-agent-facts.md)).

```
app: "Report a problem" ──▶ GitHub issue (label report) ──▶ upstream/github_reports ──▶ curation_queue: reported (first)
admin: agent_recheck ──▶ code's checks (free), reviewer if asked (plan) ──▶ summary, audit log; report_failures ──▶ issue
person: capabilities withdraw ──▶ fact removed, data/withdrawals.csv ──▶ pull request "Closes #<issue>"
```

| Step | Code | What it does |
|---|---|---|
| Report | `web/src/detail/report.ts`, `ReportLink.tsx`; `.github/ISSUE_TEMPLATE/report.yml` | On every node, line, route and reference in the detail pane: a link to a new issue on the report form, the fact's id, kind, a reference's citation and the agent run filled in from the link's query. The app sends nothing. |
| Queue | `upstream/github_reports`, `stg_github__reports`, `curation_queue` | Open reports, one item per fact (above). |
| Withdraw | `packages/core/src/capabilities/withdraw.py`, `capabilities withdraw` | Removes an agent's ore row (CSV rewritten, every other row byte for byte), an agent's reference, or an agent's quote on a person's reference, with the URL it brought (what the run changed is read from its summary in `data/agent_runs/`); the route file is edited as text and parsed again (`capabilities/yaml_edit.py`). Appends to `data/withdrawals.csv`. Refuses a person's fact, a route's only reference (every route cites one), and an edit it can't make as text (edit the file by hand). A copied mining route (`mine-<mineral>`) has no file: its fact is taken off the route it was copied from (`mined_like`), and so off every copy. `validate` then refuses the quote back on the same subject, and agents' checks include `quote_not_withdrawn`. |
| Re-check | `agents/recheck.py`, the `agent_recheck` job | Chooses merged agent facts by `runs`, `prompt_versions` or `models` (matched in the run summaries), or `every_fact`; one is required. Each task rebuilds its facts as the proposals they were, on their items as they were before (`Task.merged`, `Task.before_merging`): an ore row with the agents' rows left out of the context, a route without the agent's reference or with the person's reference unquoted and `unverified`, as it was when quoted (a person may have verified it since). Code's checks run again; with `reviewer: true`, the reviewer is asked about each fact that passes, on the plan, stopping at the usual thresholds. Outcomes: `holds`, `fails`, `objected`; and, listed as `not_rechecked` in the summary, `unreachable` (a check failed only because Wikidata or the cited site didn't answer: a connection error, 429 or 5xx) and `failed` (the reviewer couldn't be asked). Changes no data. The summary is `audit/rechecks/<id>.json`, written even if the re-check breaks, and the audit log records it as a run (each fact's checks, review and outcome under its item's name) (`task` `recheck`, mode `checks` or `checks and review`). With `report_failures: true`, each fact that `fails` or is `objected` to becomes a `report` issue in the form's shape, unless an open report already names it: the same fact in its Fact field, and for a reference the same citation, whether a reader's or an earlier re-check's. |

## Freshness

A build is current when `manifest.json` exists, its `fingerprint` equals the fingerprint of the inputs now, and `graph_nodes.parquet` exists. The fingerprint covers:

- `data/**/*.yaml`, `data/**/*.csv` (crosswalks and suppressions), `examples/**/*.yaml` and `schema/*.json` under the repository root;
- each upstream snapshot's `snapshot.json`, downloaded in the build directory and backed up in `snapshots/`, so downloading again or refreshing a backup makes the graph stale;
- the pipeline's code, wherever the pipeline package is installed: `src/capabilities_pipeline/*.py`, `dbt/**/*.sql`, `dbt/**/*.yml`;
- the artifact's `format_version`.

`current_graph()` (used by `need`, `explore`, `check` and the server) rebuilds when the build isn't current, printing a note to stderr, and then loads it. The server loads the graph once at start-up, so restart it after changing data.

## Who reads what

| Reader | Reads | Why |
|---|---|---|
| `need`, `explore`, `check`, `serve` | The built graph (`load_built` via `current_graph`), and `graph_facts.parquet` (`load_facts`) as `Graph.facts` | They answer questions from what the pipeline built, upstream values included. The detail pane shows where each quantity value came from (`quantity_source` in `views.py`). |
| `serve`, for the map | `source_occurrences.parquet` (`load_occurrences`) and the manifest's `upstream` | Where each source is found, for `GET /api/occurrences/{id}` ([ADR 0042](../adr/0042-show-where-things-are-found-on-a-maplibre-map.md)). It reads the longitude and latitude columns, so the server needs no spatial extension. |
| `explore`, `check`, `serve`, for profiles | `profile_areas.parquet` and `profile_sources.parquet` (`load_profile_places`) as `Graph.profile_places`, and `profile_occurrences.parquet` (`load_profile_occurrences`) | A profile with a place starts with its list and the sources it had from the map (`profile_selection` in `profiles.py`); `GET /api/profiles/{id}` shows its area and sources, and `GET /api/occurrences/{id}?profile=` marks which places are inside ([ADR 0052](../adr/0052-give-profiles-a-cliopatria-place-and-years-and-find-their-sources-on-the-map.md)). |
| `backtest` | `profile_areas`, `profile_sources` and `history_codings.parquet` (generated profiles only), and the built graph | It runs the reasoner for each polity and writes `backtest_results.parquet`, `graph_gaps.parquet` and `backtest.json` ([Comparison with history](#comparison-with-history)). |
| `queue` | Also `graph_gaps.parquet`, while `backtest.json`'s fingerprint is the manifest's | Each gap is a `history_gap` item; a newer build drops them until the comparison runs again. |
| `validate` | The curated YAML (`Graph.from_curated`) | It checks what people wrote, file by file. |
| `credits` | The curated YAML, and the references of `data/crosswalks/ore_minerals.csv` | The works cited are in the curated layer. |
| `queue` | `curation_queue.parquet` (`load_queue`) | The gaps the last build found, the reading queue among them. |
| `serve`, for the detail pane | `reference_checks.parquet` (`load_reference_checks`) as `Graph.reference_checks` | What the check found for each reference's work, shown under it (`reference_check` in `views.py`). |
| Reasoner and view tests | The built graph (the `graph` fixture: built once per test run from the cold backups), the curated YAML (`curated_graph`), or small graphs built in the test | The answers the app gives. |
| Pipeline and server tests, `test_cli` | A build made once per test run in a temporary directory, from the cold backups | They test the real path, with no network. |
| Upstream tests (`pipeline/tests/test_upstream.py`) | A snapshot of 14 real MRDS records (`pipeline/tests/fixtures/mrds-sample.csv`), "downloaded" from a local file | Every crosswalk rule and year rule, with no network. |
| Pleiades tests (`pipeline/tests/test_pleiades.py`) | 13 real Pleiades places (`pipeline/tests/fixtures/pleiades-sample.csv`), gzipped and "downloaded" from a local file, some with their periods changed; 26 real periods (`pleiades-periods-sample.ttl`); and every place, from the cold backup | Matching by tag and by text, "Iron Age", class-level copper mines, dates, approximate locations, unmatched places in the queue, suppressions, and class-level places on a mineral's map. Reading the periods (a missing bracket, a note with no years, a changed format); the year worked by from the earliest-ending dated period, undated periods passed over, a running period ending at the snapshot; curated dates winning, dating a deposit with none, and one per record. |
| Profile tests (`pipeline/tests/test_profiles.py`) | 5 real Cliopatria rows (`pipeline/tests/fixtures/cliopatria-sample.geojson`: the Middle Kingdom of Egypt, and the Twenty-sixth Dynasty when it held Cyprus), zipped at a release's tag and "downloaded" from local files, with the Pleiades samples | Reading the borders exactly, changed properties, Cliopatria's year 0; areas from the rows that overlap a profile's years; a misspelt place or years with no borders stopping the build; yes, maybe and not in the area; the map adding a had source, never a maybe or an ore class; a listed source winning; undated places in the queue. |
| History tests (`pipeline/tests/test_history.py`) | Seshat's codings of the five variables for the Middle Kingdom and Saite Period of Egypt (`pipeline/tests/fixtures/seshat-sample.json`), served one a page by a stand-in for its API (`seshat_endpoint` in `conftest.py`), with the Cliopatria and Pleiades samples; made-up polities on the graph from the cold backups | The download (pages followed, a changed format, a coding of no polity); generated profiles (borders by Seshat id, relations left out, kept out of the app's profiles); what each polity had; every outcome and cause (absent, undated, an ore unrecorded); gaps, and their joining and leaving the queue. |
| Citation tests (`pipeline/tests/test_citations.py`) | What OpenAlex and Crossref answered on 2026-11-24 (the committed backup, `snapshots/reference_candidates/`), served by a local stand-in for both (`scholarly_endpoint` in `conftest.py`), with links answered from the backup too (`lookups_offline`); a local service that is always busy or answers a web page | A download gives back the backup unchanged; each work looked up once; DOIs, searches and web pages; retries and the fallback; only web links opened; every result, a wrong DOI, a citation or DOI added since the lookup, free copies only for works found, and the reading queue (copied routes and the ore crosswalk's `status`), with no network. |
| Ore mineral tests (`pipeline/tests/test_ore_minerals.py`) | The built graph from the cold backups | The upstream nodes, roasting, and the queue. |
| Agent tests (`pipeline/tests/test_agents.py`) | A stand-in for `claude` that plays back scripted answers as stream-json (`fixtures/agents/fake_claude.py`), a fake web of made-up pages and Wikidata items, a stand-in `gh`, and for the gate a throwaway git repository with a local bare "origin" and the Wikidata, OpenAlex and Crossref stand-ins | Calling Claude Code (arguments, events, limits, the login check and an API key), reading pages and quotes, every mechanical check, retries and their bound, the reviewer's view, usage thresholds, the audit log, the evaluation score, and a whole run to a draft pull request with a row dropped at the gate; for route sources, made-up routes in a copy of the repository: editing every route file without moving anything else, the terms and passages found, both kinds of proposal and their checks, and a run to a draft pull request whose merge makes the queue say a quote is ready; for re-checks, made-up merged facts (an ore row, a quote, a reference whose page changed): code's checks, the reviewer only when asked, choosing by prompt version, no data changed, and failures reported once as issues. No network and no Claude usage. |
| Report tests (`pipeline/tests/test_reports.py`) | Made-up report issues in GitHub's shape, one of them a pull request (`fixtures/github-report-issues.json`), served by a local stand-in for the issues API (`github_endpoint` in `conftest.py`) | Reading the form's fields, keeping no reporter or text, leaving pull requests out, and reports first in the queue, one item per fact. |
| Withdrawal tests (`packages/core/tests/test_withdraw.py`) | Made-up routes, ore rows and run summaries in a copy of the data | Each kind of withdrawal changes only its fact and is recorded; a person's fact, a missing one and a run with no summary are refused; validate refuses a withdrawn quote put back; the command's messages. |
| Wikidata tests (`pipeline/tests/test_wikidata.py`) | 4 real Wikidata statements (`pipeline/tests/fixtures/wikidata-sample.csv`) and every crosswalked item's label, description and formula (the committed backup, `snapshots/wikidata_items/`), served by a local stand-in for the SPARQL endpoint (`wikidata_endpoint` in `conftest.py`) | The query, the snapshot, precedence, overrides (and stale ones) and suppressions, with no network. |

The built graph has the curated graph's documents in the same order, except that each thing's quantities are the values `graph_facts` chose, followed by the upstream nodes. `pipeline/tests/test_build.py` checks both. Copies of the data made for tests (`data_copy`) link to the real cold backups; a test that needs a dataset missing replaces the link with a copy that leaves it out.

## Files and configuration

| Path | What |
|---|---|
| `build/upstream/<dataset>/` | Downloaded snapshots: the data as Parquet, and `snapshot.json`. Without them, the build uses the cold backups. |
| `snapshots/<dataset>/` | The cold backups, in git, with a README of their licenses. Refreshed by `capabilities backup`. |
| `build/warehouse.duckdb` | The warehouse: the raw tables and the staging views. |
| `build/graph/` | The artifact the app reads. |
| `build/dbt/target/`, `build/dbt/logs/dbt.log` | dbt's compiled SQL, run results, and log. Dagster runs each get a folder under `target/`. |
| `pipeline/dbt/dbt_project.yml` | Project settings: staging models are views, marts are external Parquet, each layer's Dagster group, and anonymous usage statistics are off. |
| `pipeline/dbt/profiles.yml` | The DuckDB connection: the warehouse path, and `external_root` (where external models are written), both from `$CAPABILITIES_BUILD_DIR`, and the `spatial` extension. DuckDB downloads the extension the first time it loads it. |
| `pipeline/pyproject.toml`, `[tool.dg]` | Where the `dg` command finds the Dagster definitions. |
| `audit/agents.duckdb`, `audit/runs/<run>.json`, `audit/rechecks/<id>.json` | The agents' append-only audit log, every run's summary, and every re-check's. Ignored by git. `$CAPABILITIES_AUDIT_DIR` puts them elsewhere (tests do). |
| `data/agent_runs/<run>.json` | The summary of a run whose proposals are in a pull request, committed with them. Withdrawing and re-checking read it. |
| `data/withdrawals.csv` | Agents' facts withdrawn, with what they said and why. |
| `deploy/compose/compose.yaml`, `lakehouse.sh` | The lakehouse's services, and the script that starts, reports on, stops and resets them. |
| `deploy/compose/.env` | The lakehouse's keys: Postgres, Polaris's root, `pipeline` and `reader` principals, and the three S3 identities. Written by `lakehouse.sh up`; ignored by git. |
| `build/lakehouse.json` | The Iceberg snapshot of each raw table published, with the fingerprint of the build it came from. |
| `build/verify-local-graph/` | `lakehouse verify`'s copy of the local build's graph, to compare with the lakehouse's. |
| `build/lakehouse.duckdb` | On the lakehouse target, dbt's DuckDB views over the Iceberg tables, which give them their types back. |
| `pipeline/dbt/macros/iceberg.sql` | The lakehouse target's materialization, `iceberg_table`, and its schema names. |
| `.github/ISSUE_TEMPLATE/report.yml` | The report form the app's links open. |
| `pipeline/src/capabilities_pipeline/agents/prompts/`, `evaluation/` | The agents' prompts, and the evaluation set. |

The build directory is, in order: `--build-dir`, then `$CAPABILITIES_BUILD_DIR`, then `build/` in the repository. `build/` is ignored by git. Tests always use a temporary directory.

## When a build fails

`BuildError` names the failing models or tests and points to `build/dbt/logs/dbt.log`. Common causes:

- **A data test failed**, for example two nodes share an id. The YAML files can each be valid on their own and still clash. Fix the data and rebuild.
- **No copy of a dataset** (`MissingSnapshot`): nothing downloaded and no cold backup. Download it with Dagster, or restore `snapshots/<dataset>/` from git.
- **A YAML syntax error.** The message names the file.
- **A crosswalk row names something that isn't a source**, or isn't in the graph (`crosswalk_maps_to_sources`, `relationships_...`).
- **An override names a thing that isn't in the Wikidata crosswalk, or a quantity not read from Wikidata** (`overrides_target_upstream_values`): correct the curated value in the thing's file instead.
- **A Wikidata value is in another unit than its quantity expects** (`wikidata_units_match`): add a conversion, or suppress the item.
- **A profile's place has no area** (`profile_places_have_areas`): its `cliopatria` name isn't an entity Cliopatria has, as Cliopatria writes it, or the entity has no borders in the profile's years. Check the name and years against the snapshot.
- **The download's columns changed** (Dagster only): USGS changed the file. The last snapshot stays in place; update `MRDS.columns` and the staging model.
- **The pipeline package isn't installed** (only the core package was). Run `uv sync` in the repository.

## Commands

```bash
uv run capabilities build                      # build into build/
uv run capabilities --build-dir /tmp/b build   # build somewhere else
uv run capabilities need steel                 # rebuilds first if stale
duckdb build/warehouse.duckdb                  # explore the warehouse (needs the DuckDB CLI)
cd pipeline && uv run dg dev                   # Dagster UI at http://localhost:3000
cd pipeline && uv run dg launch --assets '*'   # a full build as a Dagster run, downloading MRDS again
cd pipeline && uv run dg launch --assets 'upstream/mrds_deposits'   # just download a new MRDS snapshot
cd pipeline && uv run dg launch --assets 'upstream/wikidata_quantities'   # just query Wikidata again
cd pipeline && uv run dg launch --assets 'upstream/cliopatria_polities'   # Cliopatria's latest release of borders
cd pipeline && uv run dg launch --assets 'upstream/seshat_codings'   # Seshat's codings of the crosswalked variables
uv run capabilities backtest                   # compare the graph with Seshat; --polity 'Saite' for one polity's answers
uv run capabilities backup                     # make newer downloads the cold backups in snapshots/ (then commit)
uv run capabilities queue                      # the curation queue: what to review next
claude auth status                             # agents run on this login: authMethod must be "claude.ai"
cd pipeline && uv run dg launch --job agent_curation --config-json '{"ops": {"curate": {"config": {"items": 10, "evaluate": true}}}}'   # an evaluation
cd pipeline && uv run dg launch --job agent_curation --config-json '{"ops": {"curate": {"config": {"items": 5}}}}'   # five ore candidates, to a draft PR
cd pipeline && uv run dg launch --job agent_curation --config-json '{"ops": {"curate": {"config": {"task": "route_sources", "items": 40, "find_only": true}}}}'   # what each queued route would be offered, for none of the plan
cd pipeline && uv run dg launch --job agent_curation --config-json '{"ops": {"curate": {"config": {"task": "route_sources", "items": 10}}}}'   # ten routes, to a draft PR
cd pipeline && uv run dg launch --assets 'upstream/github_reports'   # readers' open reports, for the queue
cd pipeline && uv run dg launch --job agent_recheck --config-json '{"ops": {"recheck": {"config": {"runs": ["ore-20261125-222345"]}}}}'   # check a run's merged facts again, free
cd pipeline && uv run dg launch --job agent_recheck --config-json '{"ops": {"recheck": {"config": {"every_fact": true, "reviewer": true, "report_failures": true}}}}'   # every fact, with the reviewer (uses the plan), reporting failures
uv run capabilities withdraw reference <route> --citation "<citation>" --reason "<why>" --report <issue>   # take an agent's fact out
deploy/compose/lakehouse.sh up                 # the lakehouse: keys, services, catalog setup (needs Docker and gum)
uv run capabilities lakehouse publish          # the last build's raw tables to Iceberg, a snapshot per changed table
uv run capabilities lakehouse status           # its tables: rows, snapshots, last written
deploy/compose/lakehouse.sh spark              # Spark Connect too (one engine at a time on 8 GB)
uv run capabilities lakehouse check --spark    # DuckDB and Spark count every table; Spark writes one DuckDB reads
uv run capabilities build --lakehouse          # staging and marts as Iceberg tables too, writing the same artifact
cd pipeline && CAPABILITIES_DBT_TARGET=lakehouse uv run dg launch --assets 'group:raw or group:staging or group:marts'   # the same, in Dagster
deploy/compose/lakehouse.sh trino              # Trino instead of Spark; then lakehouse.sh sql 'select ...'
uv run capabilities lakehouse audit            # the agents' audit log into the lakehouse (ended runs not yet copied)
uv run capabilities lakehouse builds           # the builds the lakehouse remembers
uv run capabilities lakehouse diff previous latest   # what changed in the raw tables between two builds
uv run capabilities lakehouse maintain         # expire, compact, remove orphans (needs lakehouse.sh spark)
uv run capabilities lakehouse verify --spark   # M5's done-when check; lakehouse.sh rebuild does it from nothing
deploy/compose/lakehouse.sh down               # stop it, keeping the data (reset deletes it)
```

To look at the output from Python:

```python
import duckdb
duckdb.sql("select node_type, count(*) from 'build/graph/graph_nodes.parquet' group by all").show()
duckdb.sql("""
    select source_id, state, count(*) from 'build/graph/source_occurrences.parquet'
    where id is not null group by all order by all
""").show()
duckdb.sql("select id, layer, value, curated_value, disagrees from 'build/graph/graph_facts.parquet' order by all").show()
```

## Planned changes

| Milestone | Change to the pipeline |
|---|---|
| M1 | Done: Dagster runs the build; MRDS, the MRDS crosswalk and `source_occurrences`, served by `GET /api/occurrences/{id}` to the map; Wikidata's quantities through a crosswalk, overrides, suppressions and `graph_facts`; every dataset required, with cold backups; upstream ore minerals as nodes, roasting, and `curation_queue`. Pleiades' ancient mines and quarries as occurrences of sources and ore classes, and `unmatched_place` in the queue (slice 4c, [ADR 0046](../adr/0046-place-ancient-mines-and-quarries-from-pleiades.md)). |
| M2 | Done: every cited work looked up in OpenAlex and Crossref, and every cited link checked (`upstream/reference_candidates`); the `reference_checks` mart; the reading queue (`unread_reference`) ([ADR 0047](../adr/0047-check-citations-against-openalex-and-crossref.md)). |
| M3 | Slice 3a: the agent curation job on ore candidates, its mechanical checks, gate, draft pull requests and append-only audit log, on a Claude subscription ([ADR 0048](../adr/0048-run-agents-through-claude-code-on-a-claude-subscription.md)). Slice 3b: agent runs take a task, and the second quotes sources for routes whose references are all unverified ([ADR 0049](../adr/0049-have-agents-quote-sources-for-unverified-routes.md)). Slice 3c: readers' reports as GitHub issues, queued first; withdrawing agents' facts into `data/withdrawals.csv`; re-checking merged facts by run, prompt or model, only when an admin starts it ([ADR 0050](../adr/0050-report-withdraw-and-recheck-agent-facts.md)). |
| M4 | Slice 4a: Pleiades' time periods (`upstream/pleiades_periods`), the year each occurrence was worked by and where it came from, and curated working dates in `data/dates/` ([ADR 0051](../adr/0051-write-dates-as-signed-years-and-date-workings-from-periods-and-curated-dates.md)). Slice 4b: Cliopatria's borders (`upstream/cliopatria_polities`), profiles with a place and years, `profile_areas`, `profile_occurrences` and `profile_sources`, and `date_unknown` in the queue ([ADR 0052](../adr/0052-give-profiles-a-cliopatria-place-and-years-and-find-their-sources-on-the-map.md)). Slice 4c: Seshat's codings (`upstream/seshat_codings`) and its crosswalk, generated profiles, `history_codings`, and the comparison with history (`backtest`, `history_gap` in the queue) ([ADR 0053](../adr/0053-compare-the-graph-with-seshats-codings-of-polities-in-the-build-only.md)). |
| M5 | Slice 5a: the local lakehouse (SeaweedFS, Postgres, Polaris and Spark Connect in Docker Compose), its principals and roles, the raw tables published to Iceberg after each build with their snapshots in the manifest, and DuckDB and Spark reading the same tables ([ADR 0054](../adr/0054-run-a-local-lakehouse-on-seaweedfs-polaris-and-postgres-in-docker-compose.md)). Slice 5b: dbt tried on DuckDB, Spark and Trino against Iceberg, and run on DuckDB with a materialization of our own; staging and marts on Iceberg with `build --lakehouse`, writing the same artifact; Trino as a third engine ([ADR 0055](../adr/0055-run-dbt-on-duckdb-against-iceberg-with-a-materialization-of-our-own.md)). Slice 5c: the audit log's copy in Iceberg, builds named in every raw snapshot with `lakehouse builds` and `lakehouse diff`, upkeep through Spark (`lakehouse maintain`), the schema evolution path, and M5's done-when check (`lakehouse verify`, `lakehouse.sh rebuild`) ([ADR 0056](../adr/0056-keep-the-lakehouse-history-the-audit-log-and-its-upkeep.md)). M5 is done. The build still exports this artifact for the app. |

Each change updates this page in the same pull request ([ADR 0039](../adr/0039-keep-architecture-docs-and-diagrams-current.md)).
