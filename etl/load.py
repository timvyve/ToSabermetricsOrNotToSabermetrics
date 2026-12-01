"""Write DataFrames into Postgres.

Source tables land in the `raw` schema with snake_case column names
(e.g. FanGraphs "wRC+" -> wrc_plus, "K%" -> k_pct, "ERA-" -> era_minus).
Curated views for the website live in `public` (see sql/views.sql).
"""
from __future__ import annotations

import io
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


def numeric_text_to_numbers(df: pd.DataFrame) -> pd.DataFrame:
    """Text columns whose every value is a number become numeric columns.

    Some sources (R factors, CSVs with blanks, the Parquet cache) hand us
    numbers as text, and SUM() in the views needs real numbers.
    """
    out = df.copy()
    for col in out.columns:
        if out[col].dtype == object or pd.api.types.is_string_dtype(out[col]):
            values = out[col].dropna()
            values = values[values.astype(str).str.strip() != ""]
            if not len(values):
                continue
            nums = pd.to_numeric(values, errors="coerce")
            if nums.notna().all():
                out[col] = pd.to_numeric(out[col].replace(r"^\s*$", None, regex=True), errors="coerce")
    return out


def write_table(eng: Engine, name: str, df: pd.DataFrame, schema: str = "raw") -> int:
    """Replace schema.name with df. Creates the table from the DataFrame's types,
    then bulk-loads rows with COPY (multi-row INSERTs hit Postgres' 65,535
    parameter limit on wide tables)."""
    df = numeric_text_to_numbers(normalize_columns(df))
    with eng.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {schema}"))
        conn.execute(text(f'DROP TABLE IF EXISTS {schema}."{name}" CASCADE'))
    df.head(0).to_sql(name, eng, schema=schema, if_exists="replace", index=False)

    buf = io.StringIO()
    df.to_csv(buf, index=False, header=False, na_rep="\\N")
    buf.seek(0)
    cols = ", ".join(f'"{c}"' for c in df.columns)
    raw = eng.raw_connection()
    try:
        with raw.cursor() as cur:
            with cur.copy(f'COPY {schema}."{name}" ({cols}) FROM STDIN '
                          "WITH (FORMAT csv, NULL '\\N')") as copy:
                while chunk := buf.read(1 << 20):
                    copy.write(chunk)
        raw.commit()
    finally:
        raw.close()
    return len(df)


def run_sql_file(eng: Engine, path: Path) -> None:
    sql = path.read_text()
    with eng.begin() as conn:
        conn.exec_driver_sql(sql)
