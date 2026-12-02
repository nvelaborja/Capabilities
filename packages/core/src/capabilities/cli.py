"""Command-line interface: `capabilities <command>`."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

from .credits import cited_works, credits_path, refreshed, works_cited_markdown
from .built import (
    FACTS_FILE,
    NODES_FILE,
    OCCURRENCES_FILE,
    QUEUE_FILE,
    build_dir_for,
    current_graph,
    graph_dir,
    load_queue,
    run_backtest,
    run_backup,
    run_build,
)
from .graph import Graph, LoadError, find_root
from .profiles import added_by_map, place_view, profile_selection
from .reasoner import Backward, Selection, assess_job, closure, explore, need_tree
from .validate import validate
from .withdraw import WithdrawError, withdraw_ore_row, withdraw_reference


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        root = Path(args.root).resolve() if args.root else find_root()
        return args.handler(args, root)
    except (LoadError, UsageError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


class UsageError(Exception):
    pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="capabilities", description="Query the Capabilities knowledge graph.")
    parser.add_argument("--root", help="Repository root holding schema/ and data/ (default: search upward from here).")
    parser.add_argument("--build-dir", help="Where the built graph lives (default: $CAPABILITIES_BUILD_DIR, then build/ in the repo).")
    commands = parser.add_subparsers(dest="command", required=True)

    cmd = commands.add_parser("validate", help="Check every data file against the schemas and cross-references.")
    cmd.add_argument("--quiet", action="store_true", help="Hide warnings; show errors only.")
    cmd.set_defaults(handler=cmd_validate)

    cmd = commands.add_parser("need", help="Q1: what would it take to make a thing or do an action (e.g. steel, cut:granite)?")
    cmd.add_argument("node")
    cmd.add_argument("--depth", type=int, default=12, help="Maximum tree depth (default 12).")
    cmd.add_argument("--json", action="store_true")
    cmd.set_defaults(handler=cmd_need)

    cmd = commands.add_parser("explore", help="Q2: given what a group made or did, what else was within reach?")
    add_selection_args(cmd)
    cmd.add_argument("--json", action="store_true")
    cmd.set_defaults(handler=cmd_explore)

    cmd = commands.add_parser("check", help="Q3: could a job be done, how long would it take, how precise could it be?")
    cmd.add_argument("job", help="A job id from examples/jobs, or a path to a job YAML file.")
    add_selection_args(cmd)
    cmd.add_argument("--json", action="store_true")
    cmd.set_defaults(handler=cmd_check)

    cmd = commands.add_parser("serve", help="Run the local API server.")
    cmd.add_argument("--host", default="127.0.0.1")
    cmd.add_argument("--port", type=int, default=8000)
    cmd.set_defaults(handler=cmd_serve)

    cmd = commands.add_parser("build", help="Build the graph the app reads, from the curated layer, with dbt.")
    cmd.add_argument("--lakehouse", action="store_true", help="Build staging and marts as Iceberg tables in the local "
                     "lakehouse (deploy/compose/lakehouse.sh up), writing the same graph (ADR 0055).")
    cmd.set_defaults(handler=cmd_build)

    cmd = commands.add_parser(
        "backtest", help="Compare the graph with history: what Seshat records polities had, against what the graph "
        "reaches from the sources worked in their areas (ADR 0053).")
    cmd.add_argument("--polity", help="Show the comparisons of polities whose name contains this, e.g. 'Middle Kingdom'.")
    cmd.add_argument("--limit", type=int, default=10, help="Gaps to show (default 10; 0 for all).")
    cmd.set_defaults(handler=cmd_backtest)

    cmd = commands.add_parser("queue", help="The curation queue: the gaps the last build found, most valuable first.")
    cmd.add_argument("--kind", help="Only this kind, such as ore_candidate or route_unverified.")
    cmd.add_argument("--limit", type=int, default=10, help="Items to show of each kind (default 10; 0 for all).")
    cmd.set_defaults(handler=cmd_queue)

    cmd = commands.add_parser(
        "backup", help="Make the latest download of each upstream dataset its cold backup in snapshots/ (commit it)."
    )
    cmd.set_defaults(handler=cmd_backup)

    cmd = commands.add_parser(
        "withdraw", help="Take a fact an agent proposed out of the data, recording why in data/withdrawals.csv (ADR 0050)."
    )
    kinds = cmd.add_subparsers(dest="kind", required=True)
    ore = kinds.add_parser("ore", help="An agent's row in the ore crosswalk, by the mineral's MRDS name.")
    ore.add_argument("mineral")
    reference = kinds.add_parser(
        "reference", help="What an agent added to a route's reference: the whole reference, or its quote.")
    reference.add_argument("route")
    reference.add_argument("--citation", required=True, help="The reference's citation, as the route's file has it.")
    for sub in (ore, reference):
        sub.add_argument("--reason", required=True, help="Why it is withdrawn: what is wrong with it.")
        sub.add_argument("--report", default="", help="The GitHub issue that reported it (its number), if one did.")
        sub.set_defaults(handler=cmd_withdraw)

    cmd = commands.add_parser(
        "lakehouse", help="The local lakehouse on Iceberg and Polaris (ADR 0054); start it with "
        "deploy/compose/lakehouse.sh up, or on Kubernetes with deploy/k8s/cluster.sh up.")
    actions = cmd.add_subparsers(dest="action", required=True)
    actions.add_parser("setup", help="Create the bucket, catalog, namespaces, principals and roles, where missing.")
    actions.add_parser("status", help="The lakehouse's tables: rows, snapshots, and when each was last written.")
    actions.add_parser("publish", help="Write the last build's raw tables to the lakehouse, a snapshot per changed table.")
    actions.add_parser("audit", help="Copy the agents' audit log into the lakehouse: the runs that ended since last time.")
    actions.add_parser("builds", help="The builds whose raw tables the lakehouse remembers, oldest first.")
    diff = actions.add_parser("diff", help="What changed in the raw tables between two builds (time travel).")
    diff.add_argument("before", help="A build: its fingerprint or the start of it, or `previous`.")
    diff.add_argument("after", help="Another build, or `latest`.")
    diff.add_argument("--table", action="append", help="Only this raw table (repeat for more), e.g. mrds_deposits.")
    diff.add_argument("--examples", type=int, default=3, help="Rows added and removed to show per table (default 3).")
    maintain = actions.add_parser("maintain", help="Expire old snapshots, compact files and remove orphans, through "
                                  "Spark Connect (deploy/compose/lakehouse.sh spark).")
    maintain.add_argument("--keep", type=int, default=10, help="Builds of history to keep (default 10): each raw table "
                          "keeps the snapshot it was in at each, and each audit table its last that many snapshots.")
    verify = actions.add_parser("verify", help="M5's done-when check: build locally and on the lakehouse, compare every "
                                "mart, copy the audit log, and count every table with each engine (ADR 0056).")
    verify.add_argument("--spark", action="store_true", help="Count with Spark too (deploy/compose/lakehouse.sh spark).")
    check = actions.add_parser("check", help="Count each table with DuckDB (as the read-only principal), and with Spark.")
    check.add_argument("--spark", action="store_true", help="Also through Spark Connect (deploy/compose/lakehouse.sh "
                       "spark): Spark counts each table, then writes one that DuckDB reads.")
    cmd.set_defaults(handler=cmd_lakehouse)

    cmd = commands.add_parser("credits", help="Regenerate the list of works cited in CREDITS.md.")
    cmd.add_argument("--check", action="store_true", help="Only report whether CREDITS.md is up to date.")
    cmd.set_defaults(handler=cmd_credits)
    return parser


def add_selection_args(cmd: argparse.ArgumentParser) -> None:
    cmd.add_argument("--profile", help="Start from a profile, e.g. middle-kingdom-egypt.")
    cmd.add_argument("--select", nargs="*", default=[], metavar="ITEM",
                     help="Things made or had, or actions done (verb:target).")
    cmd.add_argument("--deselect", nargs="*", default=[], metavar="ITEM", help="Remove items from the profile.")
    cmd.add_argument("--hypothetical", nargs="*", default=[], metavar="ITEM", help="What-if additions, shown separately.")


def build_selection(graph: Graph, profile: str | None, select: list[str], deselect: list[str], hypothetical: list[str]) -> tuple[Selection, Selection]:
    selected = Selection()
    if profile:
        if profile not in graph.profiles:
            raise UsageError(f"unknown profile {profile!r}. Known: {', '.join(sorted(graph.profiles))}")
        selected = profile_selection(graph, profile)
    selected = (selected | Selection.parse(select)) - Selection.parse(deselect)
    what_if = Selection.parse(hypothetical)
    unknown = (selected | what_if).unknown_ids(graph)
    if unknown:
        raise UsageError(f"unknown items: {', '.join(unknown)}")
    return selected, what_if


# ====================================================================== commands


def cmd_build(args, root: Path) -> int:
    if args.lakehouse:
        manifest = build_on_lakehouse(root, build_dir_for(root, args.build_dir))
    else:
        manifest = run_build(root, build_dir_for(root, args.build_dir))
    tables = manifest["tables"]
    upstream = ", ".join(f"{name} ({snapshot['copy']} of {snapshot['retrieved_at'][:10]})"
                         for name, snapshot in sorted(manifest["upstream"].items()))
    print(
        f"Built the graph: {tables[NODES_FILE]} nodes, {tables[FACTS_FILE]} quantity values, "
        f"{tables[OCCURRENCES_FILE]} source occurrences and {tables[QUEUE_FILE]} items to curate, "
        f"from inputs {manifest['fingerprint'][:12]} "
        f"(upstream datasets: {upstream})."
    )
    return 0


def cmd_queue(args, root: Path) -> int:
    build_dir = build_dir_for(root, args.build_dir)
    current_graph(root, build_dir)  # builds first if the inputs changed
    by_kind: dict[str, list[dict]] = {}
    for item in load_queue(build_dir):
        if not args.kind or item["kind"] == args.kind:
            by_kind.setdefault(item["kind"], []).append(item)
    if not by_kind:
        print("Nothing to curate." if not args.kind else f"No {args.kind} items.")
        return 0
    for kind, items in by_kind.items():
        print(f"{kind} ({len(items)})")
        for item in items[: args.limit or None]:
            print(f"  {item['label']}: {item['detail']}")
        if args.limit and len(items) > args.limit:
            print(f"  … and {len(items) - args.limit} more (--kind {kind} --limit 0 for all)")
    return 0


OUTCOME_WORDS = {
    "agree": "agree",
    "history_yes_graph_no": "Seshat records it, the graph can't reach it",
    "graph_yes_history_no": "the graph reaches it, Seshat doesn't record it",
    "unknown": "unknown (Seshat doesn't know, or the graph's answer is maybe)",
}


def cmd_backtest(args, root: Path) -> int:
    from .history import load_gaps, load_results

    build_dir = build_dir_for(root, args.build_dir)
    summary = run_backtest(root, build_dir)
    print(f"Compared {summary['polities']} polities with Seshat ({summary['comparisons']} comparisons):")
    for outcome, count in summary["outcomes"].items():
        print(f"  {count:5}  {OUTCOME_WORDS.get(outcome, outcome)}")
    rows = load_results(graph_dir(build_dir))
    if args.polity:
        print_polities([row for row in rows if args.polity.lower() in (row["label"] or "").lower()])
        return 0
    gaps = load_gaps(graph_dir(build_dir))
    print(f"\nWhat history shows that the graph can't reach ({len(gaps)} gaps, the most polities first):")
    for gap in gaps[: args.limit or None]:
        print(f"  {gap['label']}, in {gap['polities']} polities ({gap['cause']}): {gap['reason']}")
    print("\nSeshat's data is CC BY-SA 4.0: these results stay in the build, never in data/.")
    return 0


def print_polities(rows: list[dict]) -> None:
    if not rows:
        print("\nNo polity matches.")
    for label in sorted({row["label"] for row in rows}):
        mine = [row for row in rows if row["label"] == label]
        first, last = mine[0]["from_year"], mine[0]["to_year"]
        print(f"\n{label}, {year_text(first)} to {year_text(last)}; had from the map: {', '.join(mine[0]['had']) or 'nothing'}")
        for row in mine:
            print(f"  {row['variable']:22} Seshat {row['history']:8} graph {row['graph']:6} {row['outcome']}: {row['reason']}")


def cmd_backup(args, root: Path) -> int:
    for name, snapshot in run_backup(root, build_dir_for(root, args.build_dir)).items():
        if snapshot:
            print(f"Backed up {name}, retrieved {snapshot['retrieved_at']}, to snapshots/{name}/.")
        else:
            print(f"{name}: the cold backup is already the newest copy.")
    return 0


def build_on_lakehouse(root: Path, build_dir: Path) -> dict:
    """`build --lakehouse`, with the lakehouse's failures reported as the other lakehouse commands report them."""
    from capabilities_pipeline import lakehouse

    try:
        return run_build(root, build_dir, "lakehouse")
    except lakehouse.LakehouseError as exc:
        raise UsageError(str(exc)) from exc
    except OSError as exc:
        raise UsageError(f"The lakehouse isn't reachable ({exc}). Is it running? "
                         "deploy/compose/lakehouse.sh up, or deploy/k8s/cluster.sh up") from exc
    except lakehouse.engine_errors() as exc:
        raise UsageError(engine_failure("build --lakehouse", exc)) from exc


def cmd_lakehouse(args, root: Path) -> int:
    try:
        from capabilities_pipeline import lakehouse
        from capabilities_pipeline.lakehouse_history import HistoryError
    except ImportError as exc:  # the core package can be installed alone
        raise LoadError("The lakehouse needs the pipeline package. Run `uv sync` in the repository.") from exc
    try:
        if args.action == "setup":
            done = lakehouse.setup(root)
            print("Set up: " + ", ".join(done) + "." if done else "Already set up.")
        elif args.action == "publish":
            published = lakehouse.publish_build(root, build_dir_for(root, args.build_dir))
            written = sorted(name for name, table in published["tables"].items() if table["written"])
            print(f"Published the raw tables of build {published['fingerprint'][:12]}: "
                  f"{len(written)} of {len(published['tables'])} changed"
                  + (f" ({', '.join(written)})." if written else "."))
        elif args.action == "check":
            return print_check(lakehouse.check_engines(root, spark=args.spark))
        elif args.action == "audit":
            added = lakehouse.publish_audit_log(root)
            print("Copied the audit log: " + ", ".join(f"{rows} rows to audit.{table}" for table, rows in added.items())
                  + "." if added else "The audit log has no ended runs that aren't in the lakehouse already.")
        elif args.action == "builds":
            print_builds(lakehouse.build_history(root))
        elif args.action == "diff":
            print_diff(lakehouse.diff_builds(root, args.before, args.after, args.table, args.examples))
        elif args.action == "verify":
            from capabilities_pipeline.lakehouse_verify import verify

            return print_verify(verify(root, build_dir_for(root, args.build_dir), spark=args.spark))
        elif args.action == "maintain":
            print_maintenance(lakehouse.run_maintenance(root, args.keep))
        else:
            print_lakehouse(lakehouse.status(root))
    except (lakehouse.LakehouseError, HistoryError) as exc:
        raise UsageError(str(exc)) from exc
    except OSError as exc:  # requests' and PyArrow's connection errors
        raise UsageError(f"The lakehouse isn't reachable ({exc}). Is it running? "
                         "deploy/compose/lakehouse.sh up, or deploy/k8s/cluster.sh up") from exc
    except lakehouse.engine_errors() as exc:
        raise UsageError(engine_failure(f"lakehouse {args.action}", exc)) from exc
    return 0


def engine_failure(step: str, exc: Exception) -> str:
    """A refusal or failure from Polaris, DuckDB or Spark, in a line: the step, the error's kind and its first line."""
    message = str(exc).strip().splitlines()[0] if str(exc).strip() else ""
    return f"{step} failed: {type(exc).__name__}: {message[:300]}"


def print_lakehouse(tables: list[dict]) -> None:
    from datetime import datetime, timezone

    if not tables:
        print("The lakehouse has no tables yet: `capabilities lakehouse publish` after a build writes raw.")
    for table in tables:
        if "unreadable" in table:
            print(f"  {table['table']:32} can't be read by PyIceberg: {table['unreadable']}")
            continue
        when = ("last written " + datetime.fromtimestamp(table["written_at"] / 1000, timezone.utc).strftime(
            "%Y-%m-%d %H:%M UTC") if table["written_at"] else "empty, never written")
        print(f"  {table['table']:32} {table['rows']:>9,} rows  {table['snapshots']:>3} snapshots  {when}")


def print_builds(history: list) -> None:
    if not history:
        print("The lakehouse remembers no builds yet: `capabilities lakehouse publish` after a build.")
    for build in history:
        print(f"  {build.fingerprint[:12]}  loaded {build.id[:19].replace('T', ' ')} UTC")


def print_diff(result: dict) -> None:
    before, after = result["before"], result["after"]
    print(f"From build {before.fingerprint[:12]} ({before.id[:16].replace('T', ' ')}) "
          f"to {after.fingerprint[:12]} ({after.id[:16].replace('T', ' ')}):")
    if not result["tables"]:
        print("  No raw table changed.")
    for table in result["tables"]:
        print(f"  {table['table']}: {table['rows_before']:,} → {table['rows_after']:,} rows, "
              f"{table['added']:,} added, {table['removed']:,} removed")
        for kind in ("columns_added", "columns_removed"):
            if table[kind]:
                print(f"    {kind.replace('_', ' ')}: {', '.join(table[kind])}")
        for sign, rows in (("+", table["added_examples"]), ("-", table["removed_examples"])):
            for row in rows:
                print(f"    {sign} {', '.join('' if value is None else str(value) for value in row)[:150]}")


def print_maintenance(results: list[dict]) -> None:
    for table in results:
        detail = (f"snapshots {table['snapshots_before']} → {table['snapshots_after']}, "
                  f"{table.get('files_deleted', 0)} files deleted, "
                  f"{table.get('data_files_rewritten', 0)} data files compacted into {table.get('data_files_added', 0)}, "
                  f"{table['orphans_removed']} orphans removed")
        print(f"  {table['table']:36} {detail}")


def print_verify(result: dict) -> int:
    """The marts compared, the audit log copied and the engines checked; 1 if anything differs."""
    print(f"Built {result['fingerprint'][:12]} locally and on the lakehouse. The marts:")
    different = 0
    for mart in result["marts"]:
        different += not mart["same"]
        detail = mart.get("problem") or (f"{mart['rows']:,} rows, the same columns and rows" if mart["same"] else
                                         f"{mart['rows']:,} rows; columns {'same' if mart['same_columns'] else 'differ'}, "
                                         f"{mart.get('only_expected', '?')} rows only local, "
                                         f"{mart.get('only_actual', '?')} only on the lakehouse")
        print(f"  {'✓' if mart['same'] else '✗'} {mart['file']:30} {detail}")
    audit = result["audit"]
    print("The audit log: " + (", ".join(f"{rows} rows to audit.{table}" for table, rows in audit.items())
                               if audit else "nothing new to copy") + ".")
    print("The engines:")
    disagree = print_check(result["engines"])
    ok = not different and not disagree
    print("M5 holds: the same graph either way, and every engine reads the same tables." if ok else "Something differs.")
    return 0 if ok else 1


def print_check(result: dict) -> int:
    """Each table's rows as the catalog records them and as each engine reads them; 1 if any engine disagrees."""
    engines = [engine for engine in ("duckdb", "spark") if result["tables"] and engine in result["tables"][0]]
    disagree = 0
    for table in result["tables"]:
        counts = "  ".join(f"{engine} {table[engine]:>9,}" for engine in engines)
        same = all(table[engine] == table["rows"] for engine in engines)
        disagree += not same
        print(f"  {'✓' if same else '✗'} {table['table']:32} catalog {table['rows']:>9,}  {counts}")
    if "spark_to_duckdb" in result:
        both = result["spark_to_duckdb"]
        same = both["spark_wrote"] == both["duckdb_read"]
        disagree += not same
        print(f"  {'✓' if same else '✗'} Spark wrote {both['table']} ({both['spark_wrote']} rows), DuckDB read "
              f"{both['duckdb_read']}, and Spark dropped it.")
    print("Every engine reads the same tables." if not disagree else f"{disagree} disagreements.")
    return 1 if disagree else 0


def cmd_credits(args, root: Path) -> int:
    path = credits_path(root)
    current = path.read_text(encoding="utf-8")
    try:
        updated = refreshed(current, works_cited_markdown(cited_works(Graph.from_curated(root))))
    except ValueError as exc:
        raise UsageError(str(exc)) from exc
    if args.check:
        if updated != current:
            print("CREDITS.md is out of date: run `uv run capabilities credits`.")
            return 1
        print("CREDITS.md is up to date.")
        return 0
    path.write_text(updated, encoding="utf-8")
    print(f"Updated {path.relative_to(root)}.")
    return 0


def cmd_withdraw(args, root: Path) -> int:
    try:
        if args.kind == "ore":
            withdrawal = withdraw_ore_row(root, args.mineral, args.reason, args.report)
        else:
            withdrawal = withdraw_reference(root, args.route, args.citation, args.reason, args.report)
    except WithdrawError as exc:
        raise UsageError(str(exc)) from exc
    what = {"ore_row": "the ore crosswalk's row for", "reference": "the reference an agent added to",
            "quote": "the quote an agent added to a reference of"}[withdrawal.kind]
    print(f"Withdrew {what} {withdrawal.subject} (run {withdrawal.run}), recorded in data/withdrawals.csv.")
    if args.kind != "ore" and args.route != withdrawal.subject:
        print(f"{args.route} is copied from {withdrawal.subject}, so the fact is off {withdrawal.subject} and every "
              "copy of it.")
    closes = f' Its body can say "Closes #{withdrawal.report}".' if withdrawal.report else ""
    print(f"Run `uv run capabilities validate`, then open a pull request with the change.{closes}")
    return 0


def cmd_validate(args, root: Path) -> int:
    issues = validate(root)
    errors = [i for i in issues if i.severity == "error"]
    warnings = [i for i in issues if i.severity == "warning"]
    for issue in errors + ([] if args.quiet else warnings):
        print(issue)
    print(f"\n{len(errors)} errors, {len(warnings)} warnings")
    return 1 if errors else 0


def cmd_need(args, root: Path) -> int:
    graph = current_graph(root, args.build_dir)
    node = args.node
    if ":" in node:
        verb, target = node.split(":", 1)
        if verb not in graph.verbs or target not in graph.things:
            raise UsageError(f"unknown action {node!r}")
        certain = Backward(graph).of_action(verb, target)
    else:
        if graph.kind(node) not in ("material", "artifact"):
            raise UsageError(f"{node!r} is not a known material or artifact")
        certain = Backward(graph).of_thing(node)
    tree = need_tree(graph, node, args.depth)
    if args.json:
        print(json.dumps({"tree": tree, "certain": certain.to_dict(graph)}, indent=2, ensure_ascii=False))
        return 0
    print(f"What it would take: {tree['label']}\n")
    print_tree(tree)
    print("\nNeeded by every route (certain for anyone who had it):")
    print_necessity(certain.to_dict(graph))
    return 0


def print_place(place: dict) -> None:
    """Where the profile is, and the sources found there (ADR 0052): had, or only present."""
    first, last = place["years"]
    print(f"From the map: {place['cliopatria']} (Cliopatria {place['release']}), {year_text(first)} to {year_text(last)}")
    for source in place["sources"]:
        if source["availability"] == "yes":
            how = "listed" if source["listed"] else ("had" if source["from_map"] else "an ore class: add the ore's source")
            print(f"  yes    {source['label']}: {source['worked_by_then']} worked by {year_text(last)} ({how})")
        else:
            listed = " (listed)" if source["listed"] else ""
            print(f"  maybe  {source['label']}: {source['not_known_worked']} present, not known to be worked by then{listed}")
    print()


def year_text(year: int) -> str:
    """A signed year as historians write it (ADR 0051): 550 BC, AD 300, 1860."""
    if year < 0:
        return f"{-year} BC"
    return f"AD {year}" if year < 1000 else str(year)


def cmd_explore(args, root: Path) -> int:
    graph = current_graph(root, args.build_dir)
    selected, what_if = build_selection(graph, args.profile, args.select, args.deselect, args.hypothetical)
    result = explore(graph, selected, what_if).to_dict(graph)
    if args.json:
        if args.profile:
            # As the API says it: what the map found, and the sources it added that weren't deselected (ADR 0052).
            result["place"] = place_view(graph, args.profile)
            result["from_map"] = [source for source in added_by_map(graph, args.profile) if source in selected.things]
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    section("Selected (confirmed made or done)", result["selected"])
    if args.profile and (place := place_view(graph, args.profile)):
        print_place(place)
    if result["hypothetical"]:
        section("Hypothetical (what-if)", result["hypothetical"])
    print("Implied (needed by every route to something selected):")
    print_necessity(result["implied"])
    print()
    section("Reachable (within reach, not selected)", result["reachable"])
    if result["maybe"]:
        section("Maybe reachable (depends on uncertain values)", result["maybe"])
    print("Actions within reach:")
    for verb, targets in result["actions"].items():
        yes = [t for t, s in targets.items() if s == "yes"]
        maybe = [t for t, s in targets.items() if s == "maybe"]
        line = f"  {verb}: {', '.join(yes) or '-'}"
        if maybe:
            line += f"  (maybe: {', '.join(maybe)})"
        print(line)
    print()
    print("One step away (one more raw ingredient):")
    for miss in result["near_misses"] or [{"thing": "-", "route": "", "missing": ""}]:
        print(f"  {miss['thing']}" + (f" via {miss['route']}: add {miss['missing']}" if miss["route"] else ""))
    if result["warnings"]:
        print()
        section("Warnings", result["warnings"])
    return 0


def cmd_check(args, root: Path) -> int:
    graph = current_graph(root, args.build_dir)
    job = load_job(graph, args.job)
    selected, what_if = build_selection(graph, args.profile, args.select, args.deselect, args.hypothetical)
    _, reach = closure(graph, selected, what_if)
    result = assess_job(graph, job, reach).to_dict()
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    print(f"Job: {job.get('label', job.get('id'))}")
    print(f"Verdict: {result['verdict'].upper()}")
    if result["total_hours"]:
        low, high = result["total_hours"]
        print(f"Total working time: {hours_text(low, high)} ({' to '.join(dict.fromkeys(b for b in result['total_bands'] if b))})")
    for reason in result["reasons"]:
        print(f"  - {reason}")
    for step in result["steps"]:
        print(f"\n{step['label']} ({step['verb']} {step['target']}), best route: {step['best'] or 'none'}")
        for route in step["routes"]:
            line = f"  {route['route']:26} {route['verdict']}"
            if route["hours"]:
                low, high = route["hours"]
                bands = " to ".join(dict.fromkeys(b for b in route["duration_bands"] if b))
                line += f" | {hours_text(low, high)} ({bands}) with {route['units']} working at once"
            if route["precision"]:
                line += f" | precision {route['precision']}"
            print(line)
            for reason in route["reasons"]:
                print(f"      - {reason}")
    return 0


def cmd_serve(args, root: Path) -> int:
    import uvicorn

    from capabilities_api.server import create_app

    uvicorn.run(create_app(root, build_dir=args.build_dir), host=args.host, port=args.port)
    return 0


# ====================================================================== helpers


def load_job(graph: Graph, ref: str) -> dict:
    if ref in graph.jobs:
        return graph.jobs[ref]
    path = Path(ref)
    if path.is_file():
        job = yaml.safe_load(path.read_text(encoding="utf-8"))
        job.setdefault("id", path.stem)
        return job
    raise UsageError(f"unknown job {ref!r}. Known: {', '.join(sorted(graph.jobs))}")


def hours_text(low: float, high: float) -> str:
    return f"{low:,.0f} hours" if round(low) == round(high) else f"{low:,.0f}–{high:,.0f} hours"


def section(title: str, items: list[str]) -> None:
    print(f"{title}:")
    for item in items or ["-"]:
        print(f"  {item}")
    print()


def print_necessity(necessity: dict) -> None:
    rows = [
        ("Things", necessity["things"]),
        ("Any of category", necessity["categories"]),
        ("Actions", necessity["actions"]),
        ("Techniques", necessity["techniques"]),
        ("Effects", [f"{effect}: {', '.join(f'{q} {b}' for q, b in bounds.items())}" for effect, bounds in necessity["effects"].items()]),
    ]
    for title, items in rows:
        if items:
            print(f"  {title}: {', '.join(items)}")


def print_tree(node: dict, indent: int = 0) -> None:
    pad = "  " * indent
    text = f"{pad}{node.get('role', '') + ' ' if node.get('role') else ''}{node['id']}"
    if node.get("natural"):
        text += f"  [natural, {node['natural']}]"
    if node.get("members"):
        text += f"  (any of: {', '.join(node['members'])})"
    if node.get("where"):
        text += f"  [{'; '.join(node['where'])}]"
    if node.get("too_weak"):
        text += f"  (too weak: {', '.join(node['too_weak'])})"
    if node.get("repeat"):
        text += "  (see above)"
    if node.get("truncated"):
        text += "  (...)"
    print(text)
    routes = node.get("routes", [])
    for route in routes:
        techniques = f"  [{', '.join(route['techniques'])}]" if route["techniques"] else ""
        print(f"{pad}  {'OR ' if len(routes) > 1 else ''}via {route['id']}{techniques}")
        for requirement in route["requires"]:
            print_tree(requirement, indent + 2)


if __name__ == "__main__":
    sys.exit(main())
