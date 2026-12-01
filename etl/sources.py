"""Fetchers for each data source.

Every fetcher returns a pandas DataFrame and caches it as Parquet under
data/raw/, so re-running the pull does not hit the source again unless
--refresh is passed.
"""
from __future__ import annotations

import io
import re
import time
from typing import Callable

import pandas as pd
import requests

from . import config

session = requests.Session()
session.headers["User-Agent"] = config.USER_AGENT


def _get(url: str, params: dict | None = None, retries: int = 4) -> requests.Response:
    for attempt in range(retries):
        resp = session.get(url, params=params, timeout=120)
        if resp.status_code == 200:
            return resp
        if resp.status_code in (429, 500, 502, 503, 504):
            time.sleep(10 * (attempt + 1))
            continue
        resp.raise_for_status()
    resp.raise_for_status()
    return resp


def cached(name: str, fetch: Callable[[], pd.DataFrame], refresh: bool = False) -> pd.DataFrame:
    path = config.RAW_DIR / f"{name}.parquet"
    if path.exists() and not refresh:
        return pd.read_parquet(path)
    df = fetch()
    # Parquet needs consistent column types; object columns with mixed values become strings.
    for col in df.columns[df.dtypes == object]:
        df[col] = df[col].astype("string")
    df.to_parquet(path, index=False)
    return df


# --------------------------------------------------------------------------- #
# Lahman database (seasons 1871 onward): batting, pitching, fielding,
# positions, teams, awards, All-Star games, salaries, Hall of Fame.
#
# SABR publishes the official release (https://sabr.org/lahman-database/) as a
# Box download, which needs a browser click-through, and the old
# chadwickbureau/baseballdatabank CSVs are gone (404). The Lahman R package
# (https://github.com/cdalzell/Lahman) ships the same SABR release as .RData
# files on GitHub, so we read those with pyreadr. Version 14.0 = 1871-2025.
# --------------------------------------------------------------------------- #
LAHMAN_BASE = "https://raw.githubusercontent.com/cdalzell/Lahman/master/data"
LAHMAN_TABLES = {
    "people": "People",
    "batting": "Batting",
    "pitching": "Pitching",
    "fielding": "Fielding",
    "appearances": "Appearances",
    "teams": "Teams",
    "teams_franchises": "TeamsFranchises",
    "batting_post": "BattingPost",
    "pitching_post": "PitchingPost",
    "all_star_full": "AllstarFull",
    "awards_players": "AwardsPlayers",
    "awards_share_players": "AwardsSharePlayers",
    "hall_of_fame": "HallOfFame",
    "salaries": "Salaries",
}


def lahman(table: str, refresh: bool = False) -> pd.DataFrame:
    def fetch() -> pd.DataFrame:
        import tempfile

        import pyreadr

        resp = _get(f"{LAHMAN_BASE}/{LAHMAN_TABLES[table]}.RData")
        with tempfile.NamedTemporaryFile(suffix=".RData") as tmp:
            tmp.write(resp.content)
            tmp.flush()
            result = pyreadr.read_r(tmp.name)
        df = next(iter(result.values()))
        # R prefixes names that start with a digit with "X" (2B -> X2B); undo that
        # so columns match the SABR CSVs.
        df = df.rename(columns=lambda c: c[1:] if re.fullmatch(r"X\d\w*", c) else c)
        # R factors arrive as pandas categories; store them as plain text.
        for col in df.columns[df.dtypes == "category"]:
            df[col] = df[col].astype("string")
        return df

    return cached(f"lahman_{table}", fetch, refresh)


# --------------------------------------------------------------------------- #
# Chadwick Bureau register: maps player ids across Lahman/BRef, FanGraphs,
# MLBAM (Statcast) and Retrosheet.
# --------------------------------------------------------------------------- #
CHADWICK_BASE = "https://raw.githubusercontent.com/chadwickbureau/register/master/data"


def chadwick_register(refresh: bool = False) -> pd.DataFrame:
    def fetch() -> pd.DataFrame:
        parts = []
        for suffix in "0123456789abcdef":
            resp = _get(f"{CHADWICK_BASE}/people-{suffix}.csv")
            parts.append(pd.read_csv(io.BytesIO(resp.content), low_memory=False))
        df = pd.concat(parts, ignore_index=True)
        # Keep people who have at least one major-league id.
        has_id = df[["key_bbref", "key_fangraphs", "key_mlbam", "key_retro"]].notna().any(axis=1)
        return df[has_id].reset_index(drop=True)

    return cached("chadwick_register", fetch, refresh)


# --------------------------------------------------------------------------- #
# FanGraphs leaderboards: every player-season, all columns (fWAR, wOBA, wRC+,
# plate discipline, FIP, etc.). One request per season per stat group.
# --------------------------------------------------------------------------- #
FANGRAPHS_URL = "https://www.fangraphs.com/api/leaders/major-league/data"


def _fangraphs_season(stats: str, season: int) -> pd.DataFrame:
    params = {
        "pos": "all", "stats": stats, "lg": "all", "qual": "0",
        "season": season, "season1": season, "ind": "1", "month": "0",
        "team": "0", "rost": "0", "type": "8", "pageitems": "2000000000",
        "pagenum": "1", "sortstat": "WAR", "sortdir": "default",
    }
    data = _get(FANGRAPHS_URL, params=params).json()
    rows = data.get("data", []) if isinstance(data, dict) else data
    df = pd.DataFrame(rows)
    # "Name" and "Team" hold HTML links; the plain values are in PlayerName/TeamNameAbb.
    df = df.drop(columns=[c for c in ("Name", "Team") if c in df.columns])
    return df


def fangraphs(stats: str, start: int, end: int, refresh: bool = False) -> pd.DataFrame:
    """stats is 'bat' or 'pit'. Each season is cached separately so a failed run resumes."""
    frames = []
    for season in range(start, end + 1):
        def fetch(season=season) -> pd.DataFrame:
            df = _fangraphs_season(stats, season)
            time.sleep(config.REQUEST_DELAY)
            return df

        df = cached(f"fangraphs_{stats}_{season}", fetch, refresh)
        if len(df):
            frames.append(df)
        print(f"  fangraphs {stats} {season}: {len(df)} rows", flush=True)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


# --------------------------------------------------------------------------- #
# Baseball-Reference WAR (bWAR) daily files: every player-season-stint with
# WAR and its components. Two downloads total, well under BRef's rate limit.
# Note: BRef's terms do not allow training ML models on its data.
# --------------------------------------------------------------------------- #
BREF_WAR_URL = "https://www.baseball-reference.com/data/war_daily_{kind}.txt"


def bref_war(kind: str, refresh: bool = False) -> pd.DataFrame:
    """kind is 'bat' or 'pitch'."""
    def fetch() -> pd.DataFrame:
        resp = _get(BREF_WAR_URL.format(kind=kind))
        time.sleep(4)
        return pd.read_csv(io.BytesIO(resp.content), na_values=["NULL"], low_memory=False)

    return cached(f"bref_war_{kind}", fetch, refresh)


# --------------------------------------------------------------------------- #
# Baseball Savant (Statcast) season leaderboards, 2015 onward: expected stats
# (xBA, xwOBA, xSLG), exit velocity / barrels, and percentile ranks.
# --------------------------------------------------------------------------- #
SAVANT_BOARDS = {
    "expected": "https://baseballsavant.mlb.com/leaderboard/expected_statistics?type={ptype}&year={year}&position=&team=&min=1&csv=true",
    "exitvelo": "https://baseballsavant.mlb.com/leaderboard/statcast?type={ptype}&year={year}&position=&team=&min=1&csv=true",
    "percentile": "https://baseballsavant.mlb.com/leaderboard/percentile-rankings?type={ptype}&year={year}&position=&team=&csv=true",
}


def savant(board: str, ptype: str, start: int, end: int, refresh: bool = False) -> pd.DataFrame:
    """board in SAVANT_BOARDS, ptype is 'batter' or 'pitcher'."""
    frames = []
    for year in range(max(start, config.FIRST_STATCAST_SEASON), end + 1):
        def fetch(year=year) -> pd.DataFrame:
            resp = _get(SAVANT_BOARDS[board].format(ptype=ptype, year=year))
            time.sleep(config.REQUEST_DELAY)
            df = pd.read_csv(io.BytesIO(resp.content))
            if "year" not in df.columns:
                df.insert(0, "year", year)
            return df

        df = cached(f"savant_{board}_{ptype}_{year}", fetch, refresh)
        frames.append(df)
        print(f"  savant {board} {ptype} {year}: {len(df)} rows", flush=True)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
