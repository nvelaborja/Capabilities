# Credits

Capabilities is built on other people's work: datasets, published research, open-source software and design research. This page credits all of it. Every fact in the graph also says where it came from, in the app's detail pane.

The project itself is free for non-commercial use: the code under the [PolyForm Noncommercial License 1.0.0](LICENSE) and the data under [CC BY-NC-SA 4.0](data/LICENSE) ([ADR 0037](docs/adr/0037-license-the-project-for-non-commercial-use-only.md)). The works below keep their own licenses.

## Datasets

The upstream datasets the graph is built from ([ADR 0034](docs/adr/0034-build-the-graph-from-upstream-datasets-and-a-curated-layer.md)). USGS MRDS (since 2026-11-22), Wikidata, Pleiades, OpenAlex and Crossref (since 2026-11-24), and the project's own report issues (since 2026-11-26) are ingested; the others are not yet, and each row says what it will be used for. Licenses were checked on 2026-11-20. Before a new dataset is ingested, it gets a row here. A cold backup of each ingested dataset is kept in [`snapshots/`](snapshots/README.md) under the dataset's own license ([ADR 0044](docs/adr/0044-require-every-upstream-dataset-with-cold-backups-in-git.md)).

| Dataset | Used for | License | Credit |
|---|---|---|---|
| [Wikidata](https://www.wikidata.org/) | Quantity values of our materials (Mohs hardness), through a crosswalk to Wikidata items ([ADR 0043](docs/adr/0043-take-quantities-from-wikidata-with-upstream-first-and-overrides.md)); the names, descriptions and formulas of the ore minerals that join the graph ([ADR 0045](docs/adr/0045-bring-ore-minerals-in-from-upstream-roast-sulphides-and-queue-the-gaps.md)) | CC0 1.0 | Wikidata contributors. Snapshot of a SPARQL query to `query.wikidata.org`, retrieved 2026-11-24, kept in `snapshots/wikidata_quantities/` |
| [USGS Mineral Resources Data System (MRDS)](https://mrdata.usgs.gov/mrds/) | Mineral deposits and their locations: where our sources (hematite, malachite and native copper deposits, tin and diamond gravels, flint, granite and limestone) are found ([ADR 0041](docs/adr/0041-place-sources-with-mrds-deposits-through-a-crosswalk.md)) | US public domain (its metadata lists no use constraints) | U.S. Geological Survey, 2005, Mineral Resources Data System: U.S. Geological Survey, Reston, Virginia. Snapshot of `mrds-csv.zip` (last changed 2022-08-23) retrieved 2026-11-22, kept in `snapshots/mrds_deposits/` |
| [Pleiades](https://pleiades.stoa.org/) | Ancient mines and quarries, and the periods they are attested in: where our sources and ore classes were worked in antiquity ([ADR 0046](docs/adr/0046-place-ancient-mines-and-quarries-from-pleiades.md)); its time periods' years, which date when they were worked by ([ADR 0051](docs/adr/0051-write-dates-as-signed-years-and-date-workings-from-periods-and-curated-dates.md)) | CC BY 3.0 | Pleiades contributors, *Pleiades: A Gazetteer of Past Places*, https://pleiades.stoa.org. Snapshot of the daily dump `pleiades-places-latest.csv.gz` retrieved 2026-11-24, kept in `snapshots/pleiades_places/`; its vocabulary of time periods `time-periods.ttl` retrieved 2026-11-27, kept in `snapshots/pleiades_periods/` |
| [Cliopatria](https://github.com/Seshat-Global-History-Databank/cliopatria) | Borders of past polities over time: a profile's area is one entity's borders in its years ([ADR 0052](docs/adr/0052-give-profiles-a-cliopatria-place-and-years-and-find-their-sources-on-the-map.md)). Kept unchanged in `snapshots/cliopatria_polities/`, with the release used | CC BY 4.0 | Seshat: Global History Databank. Paper: [Scientific Data (2025), doi:10.1038/s41597-025-04516-9](https://doi.org/10.1038/s41597-025-04516-9) |
| [Seshat: Global History Databank](https://seshat-db.com/) | Comparing the graph with what polities had: its codings of military use of copper, bronze, iron and steel, and of mines or quarries, from its public API ([ADR 0053](docs/adr/0053-compare-the-graph-with-seshats-codings-of-polities-in-the-build-only.md)). Kept unchanged in `snapshots/seshat_codings/` under its own license; the comparison stays in the build | CC BY-SA 4.0 (the site's public data, per its user agreement, accepted by the project's owner on 2026-11-27) | This research used data from the Seshat Databank (https://seshat-db.com) under the Creative Commons Attribution–ShareAlike 4.0 International License (CC BY-SA 4.0): https://creativecommons.org/licenses/by-sa/4.0/. Nothing derived from it goes into `data/` |
| [OpenAlex](https://openalex.org/) | Checking that cited works exist, and finding free copies to read ([ADR 0047](docs/adr/0047-check-citations-against-openalex-and-crossref.md)) | CC0 1.0 | OurResearch. Snapshot of the works found for each citation, retrieved 2026-11-24, kept in `snapshots/reference_candidates/` |
| [Crossref](https://www.crossref.org/) | Checking that cited works exist, and that their DOIs lead to them ([ADR 0047](docs/adr/0047-check-citations-against-openalex-and-crossref.md)) | Bibliographic metadata: no restrictions. Abstracts are copyrighted, so we don't store them | Crossref and its members. Snapshot of the works found for each citation, retrieved 2026-11-24, kept in `snapshots/reference_candidates/` |
| [The project's report issues on GitHub](https://github.com/nvelaborja/Capabilities/issues?q=label%3Areport) | Readers' reports of wrong facts, listed first in the curation queue ([ADR 0050](docs/adr/0050-report-withdraw-and-recheck-agent-facts.md)) | Written by their reporters, under GitHub's Terms of Service. Only each issue's number, link, title and date, and the fields the app filled in, are kept; never the reporter or what they wrote | The reporters. Snapshot of the open issues labelled `report`, retrieved 2026-11-26 (none yet), kept in `snapshots/github_reports/` |

Not used: [Mindat](https://www.mindat.org/). Its terms forbid copying its data into another product.

## Works cited in the data

The references behind routes, materials and numbers. A status of *unverified* means the work is cited but nobody on the project has yet read it and confirmed the claim. *Secondary* means the claim was taken from a summary, and *verified* means someone read the source ([ADR 0008](docs/adr/0008-record-the-basis-of-every-number.md)). Report anything wrong through the issue tracker.

<!-- works-cited:start (generated by `capabilities credits`; do not edit by hand) -->
49 works are cited in the data. Each line says what cites it and how far the citation has been checked.

- [Ball, V. (1881). The Diamonds, Coal and Gold of India: Their Mode of Occurrence and Distribution. Trübner & Co.](https://archive.org/details/diamondscoalgold00ballrich) *unverified*. Cited by `wash-diamonds`.
- [Calgaro, I., Radivojević, M., Veronesi, U. & Yermolayeva, A. S. (2023). Copper smelting technology at 2nd millennium BC Taldysai (Kazakhstan) and its place in the wider Eurasian metalmaking framework. Author's accepted manuscript, UCL Discovery.](https://discovery.ucl.ac.uk/id/eprint/10172870/) *unverified*. Cited by `azurite`, `bornite`, `chalcocite`, `cuprite`, `roast-copper-sulphide-ore`, `tenorite`.
- [Cementation process. Wikipedia.](https://en.wikipedia.org/wiki/Cementation_process) *secondary*. Cited by `steel-by-carburizing`.
- Clarke, S. & Engelbach, R. (1930). Ancient Egyptian Masonry: The Building Craft. Oxford University Press. *unverified*. Cited by `collect-dolerite`, `quarry-granite`, `shape-by-pounding`.
- Craddock, P. T. (1995). Early Metal Mining and Production. Edinburgh University Press. *unverified*. Cited by `mine-hematite`, `mine-malachite`.
- [Crucible process. Encyclopaedia Britannica.](https://www.britannica.com/technology/crucible-process) *unverified*. Cited by `steel-by-crucible`.
- [Daniel Berger et al. (2025). Multiproxy analysis unwraps origin and fabrication biographies of Sardinian figurines: On the trail of metal-driven interaction and mixing practices in the early first millennium BCE. PLoS ONE.](https://journals.plos.org/plosone/article/file?id=10.1371/journal.pone.0328268&type=printable) *unverified*. Cited by `molybdenite`.
- [Diamond blade. Wikipedia.](https://en.wikipedia.org/wiki/Diamond_blade) *unverified*. Cited by `cut-diamond-saw`.
- [Djehutihotep. Wikipedia.](https://en.wikipedia.org/wiki/Djehutihotep) *secondary*. Cited by `move-on-sledge`.
- [English Heritage. Discoveries at Grime's Graves.](https://www.english-heritage.org.uk/visit/places/grimes-graves-prehistoric-flint-mine/history/collection/) *secondary*. Cited by `mine-flint`.
- [Experimental evaluation of the fracture toughness on a limestone. Institut Polytechnique de Paris research portal.](https://researchportal.ip-paris.fr/en/publications/experimental-evaluation-of-the-fracture-toughness-on-a-limestone/) *secondary*. Cited by `limestone`.
- [Experimental ironmaking papers, EXARC euroREA 6 (2009): 'A new look at experimental ironmaking'.](https://exarc.net/sites/default/files/exarc-eurorea_6_2009-a_new_look_at_experimental_ironmaking.pdf) *secondary*. Cited by `bloomery-smelting`, `heat-forced-draft-furnace`.
- [Fall, A. et al. (2014). Sliding Friction on Wet and Dry Sand. Physical Review Letters 112, 175502.](https://doi.org/10.1103/PhysRevLett.112.175502) *secondary*. Cited by `move-on-sledge`.
- [Fire making. Wikipedia.](https://en.wikipedia.org/wiki/Fire_making) *unverified*. Cited by `make-fire-drill`.
- [Fire piston. Wikipedia.](https://en.wikipedia.org/wiki/Fire_piston) *unverified*. Cited by `heat-fire-piston`, `make-fire-piston`.
- [Föll, H. Iron, Steel and Swords (lecture notes), University of Kiel: Confusing the crucible steel issue.](https://www.tf.uni-kiel.de/matwis/amat/iss/kap_a/illustr/ia_4_1.html) *secondary*. Cited by `steel-by-crucible`.
- [Föll, H. Iron, Steel and Swords (lecture notes), University of Kiel: Iron ores.](https://www.tf.uni-kiel.de/matwis/amat/iss/kap_a/advanced/aa_2_1.html) *unverified*. Cited by `pyrite`, `siderite`.
- [Föll, H. Iron, Steel and Swords (lecture notes), University of Kiel: Smelting wrought iron, steel and cast iron.](https://www.tf.uni-kiel.de/matwis/amat/iss/kap_a/backbone/ra_2_3.html) *secondary*. Cited by `steel-by-carburizing`.
- [Hamilton, E. G. (2007). Adventures in Experimental Smelting: Iron the Old-fashioned Way. Expedition 49 (3). Penn Museum.](https://www.penn.museum/sites/expedition/adventures-in-experimental-smelting/) *unverified*. Cited by `goethite`, `magnetite`.
- [Hans Lohmann (2023). Laurion – The present state and future scope of research. Der Anschnitt. Beiheft.](https://omp.ub.rub.de/index.php/DBM/catalog/download/264/241/1498?inline=1) *unverified*. Cited by `sphalerite`.
- [Harrell, J. A. & Storemyr, P. (2009). Ancient Egyptian quarries: an illustrated overview. In: Abu-Jaber, N. et al. (eds.), QuarryScapes: Ancient Stone Quarry Landscapes in the Eastern Mediterranean. Geological Survey of Norway Special Publication 12, 7–50.](https://www.ngu.no/upload/Publikasjoner/Special%20publication/SP12_s7-50.pdf) *secondary*. Cited by `quarry-limestone`.
- [Haubner, R. & Strobl, S. (2023). Considerations on Copper Smelting from Fahlores and the Metallurgy of Cu-As Bronzes. Berg- und Hüttenmännische Monatshefte 168 (9), 434–444.](https://doi.org/10.1007/s00501-022-01230-6) *unverified*. Cited by `chalcopyrite`, `copper-sulphide-ore`, `roast-copper-sulphide-ore`, `roasted-copper-ore`.
- Haynes, W. M. (ed.). CRC Handbook of Chemistry and Physics. CRC Press. *unverified*. Cited by `copper`, `copper-from-ore`.
- Klein, C. & Dutrow, B. (2007). Manual of Mineral Science, 23rd ed. Wiley. *unverified*. Cited by `dolerite`, `flint`, `hardness_mohs`, `quartz-sand`.
- Klemm, R. & Klemm, D. D. (2008). Stones and Quarries in Ancient Egypt. British Museum Press. *unverified*. Cited by `quarry-limestone`.
- [Lorna Anguilano, Simon Timberlake & Thilo Rehren (2010). An early medieval lead-smelting bole from Banc Tynddol, Cwmystwyth, Ceredigion. Historical Metallurgy.](https://hmsjournal.org/index.php/home/article/download/150/146) *unverified*. Cited by `galena`.
- Martin, S. R. (1999). Wonderful Power: The Story of Ancient Copper Working in the Lake Superior Basin. Wayne State University Press. *unverified*. Cited by `mine-native-copper`.
- [Marčiš, M. & Fraštia, M. (2023). The problems of the obelisk revisited: Photogrammetric measurement of the speed of quarrying granite using dolerite pounders. Digital Applications in Archaeology and Cultural Heritage 30, e00284.](https://doi.org/10.1016/j.daach.2023.e00284) *secondary*. Cited by `quarry-granite`, `shape-by-pounding`.
- [Mohs scale of mineral hardness: table of common materials. Wikipedia.](https://en.wikipedia.org/wiki/Mohs_scale) *secondary*. Cited by `bloom-iron`, `hardened-steel`, `steel`.
- [Nasseri, M. H. B., Mohanty, B. & Young, R. P. (2006). Fracture toughness measurements and acoustic emission activity in brittle rocks. In: Rock Damage and Fluid Transport, Part I (Pageoph Topical Volumes), 917–945. Birkhäuser.](https://doi.org/10.1007/3-7643-7712-7_2) *secondary*. Cited by `granite`.
- Nicholson, P. T. & Shaw, I. (eds.) (2000). Ancient Egyptian Materials and Technology. Cambridge University Press. *unverified*. Cited by `knap-flint-blade`, `make-blowpipe`, `make-dolerite-pounder`, `make-rope`, `make-sledge`, `make-wooden-rollers`, `middle-kingdom-egypt`, `move-on-rollers`.
- [Oldowan. Wikipedia.](https://en.wikipedia.org/wiki/Oldowan) *unverified*. Cited by `knap-stone-chopper`.
- Penhallurick, R. D. (1986). Tin in Antiquity: Its Mining and Trade Throughout the Ancient World with Particular Reference to Cornwall. Institute of Metals. *unverified*. Cited by `stream-tin`.
- Pleiner, R. (2000). Iron in Archaeology: The European Bloomery Smelters. Archeologický ústav AV ČR. *unverified*. Cited by `bloomery-smelting`, `build-bloomery-furnace`, `dig-bog-iron`.
- Rothenberg, B. (1972). Timna: Valley of the Biblical Copper Mines. Thames and Hudson. *unverified*. Cited by `mine-malachite`.
- [Ruiliang Liu et al. (2021). Two Sides of the Same Coin: A Combination of Archaeometallurgy and Environmental Archaeology to Re-Examine the Hypothesis of Yunnan as the Source of Highly Radiogenic Lead in Early Dynastic China. Frontiers in Earth Science.](https://www.frontiersin.org/articles/10.3389/feart.2021.662172/pdf) *unverified*. Cited by `tetrahedrite`.
- [Sabine Klein et al. (2009). The lead and copper isotopic composition of copper ores from the Sierra Morena (Spain). Journal of Iberian Geology.](https://revistas.ucm.es/index.php/JIGE/article/download/JIGE0909120059A/32737) *unverified*. Cited by `chrysocolla`.
- [Saraydar, S. & Shimada, I. (1971). A quantitative comparison of efficiency between a stone axe and a steel axe. American Antiquity 36(2), 216–217.](https://doi.org/10.2307/278680) *unverified*. Cited by `cut-by-chopping`, `fell-timber`.
- [Stocks, D. A. (1988). Industrial technology at Kahun and Gurob (MA thesis, University of Manchester), as summarized in 'Ancient Egyptian Copper Slabbing Saws', Hall of Ma'at.](https://www.hallofmaat.com/unforbiddengeology/ancient-egyptian-copper-slabbing-saws/) *secondary*. Cited by `cast-copper-saw`.
- [Stocks, D. A. (1999). Stone sarcophagus manufacture in ancient Egypt. Antiquity 73, 918–922, as summarized in 'Ancient Egyptian Copper Coring Drills', Hall of Ma'at.](https://www.hallofmaat.com/unforbiddengeology/ancient-egyptian-copper-coring-drills/) *secondary*. Cited by `cast-copper-tube-drill`.
- [Stocks, D. A. (1999). Stone sarcophagus manufacture in ancient Egypt. Antiquity 73, 918–922.](https://www.hallofmaat.com/unforbiddengeology/ancient-egyptian-copper-slabbing-saws/) *secondary*. Cited by `cut-abrasive-saw`, `drill-abrasive-tube`.
- [Stocks, D. A. (2001). Testing ancient Egyptian granite-working methods in Aswan, Upper Egypt. Antiquity 75, 89–94.](https://doi.org/10.1017/S0003598X00052777) *secondary*. Cited by `cut-abrasive-saw`, `drill-abrasive-tube`.
- Stocks, D. A. (2003). Experiments in Egyptian Archaeology: Stoneworking Technology in Ancient Egypt. Routledge. *unverified*. Cited by `cut-by-chiseling`, `finish-abrasive-grinding`, `make-bow-drill`, `make-copper-chisel`, `middle-kingdom-egypt`.
- [Tim Young & Sean Taylor (2021). ‘Wolf rahm’: archaeological evidence for the veracity of an old term. Historical Metallurgy.](https://hmsjournal.org/index.php/home/article/download/66/64) *unverified*. Cited by `scheelite`.
- Tylecote, R. F. (1992). A History of Metallurgy, 2nd ed. Institute of Materials. *unverified*. Cited by `bronze-by-alloying`, `bronze-by-cementation`, `build-clay-furnace`, `charcoal-by-clamp`, `copper-from-native`, `copper-from-ore`, `heat-open-fire`, `make-bellows`, `make-casting-mold`, `make-crucible`, `tin-from-cassiterite`.
- [UNESCO World Heritage Centre. Ngwenya Mines (tentative list entry 5421).](https://whc.unesco.org/en/tentativelists/5421) *secondary*. Cited by `mine-hematite`.
- Verhoeven, J. D. (2007). Steel Metallurgy for the Non-Metallurgist. ASM International. *unverified*. Cited by `forge-steel-chisel`, `forge-steel-spear`, `hardening-by-quenching`, `steel-by-carburizing`.
- [Wealden Iron Research Group. Experimental Bloomery 4: The smelt.](https://www.wealdeniron.org.uk/?p=930) *secondary*. Cited by `bloomery-smelting`.
- [Wealden Iron Research Group. Smelting experiments (2015).](https://www.wealdeniron.org.uk/smelting-experiments-in-2015/) *secondary*. Cited by `heat-forced-draft-furnace`.
<!-- works-cited:end -->

## Software

Direct dependencies. Each brings its own dependencies, all under permissive licenses (MIT, BSD, Apache-2.0, ISC, MPL-2.0, PSF, BlueOak) as of 2026-11-22, with one exception: dbt pulls in `text-unidecode`, which is dual-licensed under the Artistic License or GPL-2.0-or-later, and which we use under the Artistic License. It is installed for local builds only and never shipped with the project. DuckDB's spatial extension (MIT) statically links GEOS (LGPL-2.1), PROJ (MIT) and GDAL (MIT-style); DuckDB downloads it on each machine that builds the graph, and the project never redistributes it. The same holds for the packages the lakehouse added on 2026-11-28 (ADR 0054), all MIT, BSD, Apache-2.0, 0BSD, Zlib or CC0, and for its container images, which Docker pulls on each machine that runs the lakehouse.

| Software | Used for | License |
|---|---|---|
| [PyYAML](https://pyyaml.org/) | Reading the data files | MIT |
| [jsonschema](https://github.com/python-jsonschema/jsonschema) | Validating the data | MIT |
| [FastAPI](https://fastapi.tiangolo.com/) and [Starlette](https://starlette.dev/) | The local API | MIT, BSD-3-Clause |
| [Uvicorn](https://uvicorn.dev/) | Serving the API | BSD-3-Clause |
| [Pydantic](https://docs.pydantic.dev/) | API models | MIT |
| [DuckDB](https://duckdb.org/) | The build's warehouse, and reading the built graph | MIT |
| [DuckDB spatial extension](https://github.com/duckdb/duckdb-spatial), with [GEOS](https://libgeos.org/), [PROJ](https://proj.org/) and [GDAL](https://gdal.org/) | Point geometries for where sources are found, written as GeoParquet (ADR 0041); reading Cliopatria's borders, profiles' areas and which places are inside them (ADR 0052) | MIT; GEOS LGPL-2.1, PROJ MIT, GDAL MIT-style |
| [dbt Core](https://github.com/dbt-labs/dbt-core) and [dbt-duckdb](https://github.com/duckdb/dbt-duckdb) | Building the graph from its inputs (ADR 0038) | Apache-2.0 |
| [Dagster](https://github.com/dagster-io/dagster), with dagster-dbt, dagster-webserver and the `dg` CLI | Orchestrating the build as assets (ADR 0040) | Apache-2.0 |
| [React](https://react.dev/) | The web app | MIT |
| [Cytoscape.js](https://js.cytoscape.org/) | Drawing the graph | MIT |
| [MapLibre GL JS](https://maplibre.org/) | The map of where things are found (ADR 0042) | BSD-3-Clause |
| [Vite](https://vite.dev/), [Vitest](https://vitest.dev/), [TypeScript](https://www.typescriptlang.org/), [ESLint](https://eslint.org/) | Building and testing the web app | MIT, Apache-2.0 |
| [LikeC4](https://likec4.dev/) | Architecture diagrams (ADR 0039) | MIT |
| [pypdf](https://github.com/py-pdf/pypdf) | Reading the text of a PDF an agent cites, to find its quote (ADR 0048) | BSD-3-Clause |
| [python-dotenv](https://github.com/theskumar/python-dotenv) | Reading the pipeline's keys from `pipeline/.env`, kept out of git | BSD-3-Clause |
| [truststore](https://github.com/sethmlarson/truststore) | Checking a cited site's certificate against the operating system's trusted roots (ADR 0048) | MIT |
| [PyIceberg](https://py.iceberg.apache.org/) and [PyArrow](https://arrow.apache.org/docs/python/) | Writing the raw tables to Iceberg and reading them back; S3 access (ADR 0054) | Apache-2.0 |
| [Requests](https://requests.readthedocs.io/) | Polaris's management API, setting the lakehouse up (ADR 0054) | Apache-2.0 |
| [pyspark-client](https://pypi.org/project/pyspark-client/) | Talking to Spark Connect, for the lakehouse's second engine (ADR 0054) | Apache-2.0 |
| DuckDB's [Iceberg](https://github.com/duckdb/duckdb-iceberg) and [httpfs](https://github.com/duckdb/duckdb-httpfs) extensions | Reading the lakehouse's tables through Polaris, from S3 (ADR 0054) | MIT |
| [Apache Polaris](https://polaris.apache.org/) (`apache/polaris`, `apache/polaris-admin-tool` 1.9.0) | The lakehouse's Iceberg catalog (ADR 0054) | Apache-2.0 |
| [SeaweedFS](https://github.com/seaweedfs/seaweedfs) (`chrislusf/seaweedfs` 4.55) | The lakehouse's S3 storage (ADR 0054) | Apache-2.0 |
| [PostgreSQL](https://www.postgresql.org/) (`postgres` 17.10) | Polaris's entities (ADR 0054) | PostgreSQL License |
| [Apache Spark](https://spark.apache.org/) (`apache/spark` 4.1.4) and [Apache Iceberg](https://iceberg.apache.org/)'s Spark runtime and AWS bundle (1.12.0) | The lakehouse's second engine, through Spark Connect (ADR 0054) | Apache-2.0 |
| [Trino](https://trino.io/) (`trinodb/trino` 484) | The lakehouse's third engine (ADR 0055) | Apache-2.0 |
| [Docker Compose](https://github.com/docker/compose) and [gum](https://github.com/charmbracelet/gum) | Running the lakehouse locally, and its script (ADR 0054) | Apache-2.0, MIT |
| [kind](https://kind.sigs.k8s.io/) (0.33.0, `kindest/node` 1.37.0) and [Kubernetes](https://kubernetes.io/) | The local Kubernetes cluster (ADR 0057) | Apache-2.0 |
| [Helm](https://helm.sh/) and the official charts of [Apache Polaris](https://polaris.apache.org/) (1.9.1) and [SeaweedFS](https://github.com/seaweedfs/seaweedfs) (4.56.0, `chrislusf/seaweedfs` 4.56) | Installing the lakehouse on the cluster (ADR 0057) | Apache-2.0 |
| [CloudNativePG](https://cloudnative-pg.io/) (chart 0.29.2, operator 1.30.2, `ghcr.io/cloudnative-pg/postgresql` 17.10) | Running Postgres on the cluster (ADR 0057) | Apache-2.0 (operator), PostgreSQL License (Postgres) |
| [Distribution](https://github.com/distribution/distribution) (`registry` 3.0.0) | The cluster's local image registry (ADR 0057) | Apache-2.0 |
| [pytest](https://pytest.org/), [uv](https://docs.astral.sh/uv/) | Testing and packaging | MIT, MIT or Apache-2.0 |

## Map tiles

The map's background ([ADR 0042](docs/adr/0042-show-where-things-are-found-on-a-maplibre-map.md)) is drawn from vector tiles served by [OpenFreeMap](https://openfreemap.org/) (free public instance; its code is MIT), using the [OpenMapTiles](https://openmaptiles.org/) schema. The map data is © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), available under the Open Database License (ODbL). The map shows this attribution in its corner. Tiles are fetched by the viewer's browser and never stored in the project.

## Design

- Type colours are based on the colour-blind-safe palette in Okabe, M. & Ito, K. (2008), [Color Universal Design (CUD): How to make figures and presentations that are friendly to colorblind people](https://jfly.uni-koeln.de/color/).

## Tools

- Much of the code, documentation and research for this project was written with [Claude Code](https://claude.com/claude-code) (Anthropic). Facts proposed by AI agents, which run through Claude Code too, are labelled as such in the app, with the run that produced them ([ADR 0035](docs/adr/0035-propose-curated-facts-with-audited-agents.md), [ADR 0048](docs/adr/0048-run-agents-through-claude-code-on-a-claude-subscription.md)).
