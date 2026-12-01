"""Pull MLB data and load it into Postgres.

Usage:
    python -m etl.pull                      # everything, 1871 to latest season
    python -m etl.pull --sources lahman fangraphs --start 2000
    python -m etl.pull --no-db              # download + cache only, skip Postgres
    python -m etl.pull --refresh            # ignore the local cache

A summary (rows and season range per table) is written to data/pull_report.json.
"""
from __future__ import annotations

import argparse
import json
import traceback

import pandas as pd

from . import config, load, sources

ALL_SOURCES = ["lahman", "chadwick", "fangraphs", "bref", "savant"]


def season_range(df: pd.DataFrame) -> list[int] | None:
    for col in ("yearID", "Season", "year_ID", "year", "season"):
        if col in df.columns and len(df):
            years = pd.to_numeric(df[col], errors="coerce").dropna()
            if len(years):
                return [int(years.min()), int(years.max())]
    return None


def collect(names: list[str], start: int, end: int, refresh: bool):
    """Yield (table_name, DataFrame) for each requested source."""
    if "lahman" in names:
        for table in sources.LAHMAN_TABLES:
            yield f"lahman_{table}", lambda t=table: sources.lahman(t, refresh)
    if "chadwick" in names:
        yield "chadwick_register", lambda: sources.chadwick_register(refresh)
    if "fangraphs" in names:
        yield "fangraphs_batting", lambda: sources.fangraphs("bat", start, end, refresh)
        yield "fangraphs_pitching", lambda: sources.fangraphs("pit", start, end, refresh)
    if "bref" in names:
        yield "bref_war_batting", lambda: sources.bref_war("bat", refresh)
        yield "bref_war_pitching", lambda: sources.bref_war("pitch", refresh)
    if "savant" in names:
        for board in sources.SAVANT_BOARDS:
            for ptype in ("batter", "pitcher"):
                yield (f"savant_{board}_{ptype}",
                       lambda b=board, p=ptype: sources.savant(b, p, start, end, refresh))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sources", nargs="+", choices=ALL_SOURCES, default=ALL_SOURCES)
    ap.add_argument("--start", type=int, default=config.FIRST_MLB_SEASON)
    ap.add_argument("--end", type=int, default=config.LATEST_SEASON)
    ap.add_argument("--refresh", action="store_true", help="re-download even if cached")
    ap.add_argument("--no-db", action="store_true", help="only download and cache")
    args = ap.parse_args()

    eng = None if args.no_db else load.engine()
    report: dict[str, dict] = {}

    for name, fetch in collect(args.sources, args.start, args.end, args.refresh):
        print(f"[{name}] fetching...", flush=True)
        try:
            df = fetch()
            entry = {"rows": len(df), "columns": len(df.columns), "seasons": season_range(df)}
            if eng is not None and len(df):
                load.write_table(eng, name, df)
                entry["loaded"] = True
            report[name] = entry
            print(f"[{name}] ok: {entry}", flush=True)
        except Exception as exc:  # keep going so one broken source doesn't stop the rest
            report[name] = {"error": f"{type(exc).__name__}: {exc}"}
            print(f"[{name}] FAILED: {exc}", flush=True)
            traceback.print_exc()

    if eng is not None:
        views = config.ROOT / "sql" / "views.sql"
        try:
            load.run_sql_file(eng, views)
            report["_views"] = {"ok": True}
            print("views created", flush=True)
        except Exception as exc:
            report["_views"] = {"error": f"{type(exc).__name__}: {exc}"}
            print(f"views FAILED: {exc}", flush=True)

    out = config.ROOT / "data" / "pull_report.json"
    out.write_text(json.dumps(report, indent=2))
    print(f"\nReport written to {out}")


if __name__ == "__main__":
    main()
