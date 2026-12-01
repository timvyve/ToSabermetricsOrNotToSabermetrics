"""Write DataFrames into Postgres.

Source tables land in the `raw` schema with snake_case column names
(e.g. FanGraphs "wRC+" -> wrc_plus, "K%" -> k_pct, "ERA-" -> era_minus).
Curated views for the website live in `public` (see sql/views.sql).
"""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from . import config


def engine() -> Engine:
    return create_engine(config.DATABASE_URL)


def snake(name: str) -> str:
    s = str(name).strip()
    s = {"1B": "singles", "2B": "doubles", "3B": "triples"}.get(s, s)
    s = re.sub(r"([a-z])ID$", r"\1_ID", s)          # Lahman: playerID -> player_id
    s = re.sub(r"\+$", "_plus", s)
    s = re.sub(r"-$", "_minus", s)
    s = s.replace("%", "_pct").replace("+", "_plus").replace("/", "_per_")
    s = re.sub(r"[^0-9a-zA-Z]+", "_", s).strip("_").lower()
    if not s or s[0].isdigit():
        s = f"c_{s}"
    return s[:63]


def normalize_columns(df: pd.DataFrame) -> pd.DataFrame:
    seen: dict[str, int] = {}
    cols = []
    for c in df.columns:
        n = snake(c)
        if n in seen:
            seen[n] += 1
            n = f"{n[:60]}_{seen[n]}"
        else:
            seen[n] = 0
        cols.append(n)
    out = df.copy()
    out.columns = cols
    return out


def write_table(eng: Engine, name: str, df: pd.DataFrame, schema: str = "raw") -> int:
    df = normalize_columns(df)
    with eng.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {schema}"))
        conn.execute(text(f'DROP TABLE IF EXISTS {schema}."{name}" CASCADE'))
    df.to_sql(name, eng, schema=schema, if_exists="replace", index=False,
              chunksize=5000, method="multi")
    return len(df)


def run_sql_file(eng: Engine, path: Path) -> None:
    sql = path.read_text()
    with eng.begin() as conn:
        conn.exec_driver_sql(sql)
