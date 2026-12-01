"""Shared settings for the data pull."""
from __future__ import annotations

import datetime as dt
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

RAW_DIR = ROOT / "data" / "raw"
RAW_DIR.mkdir(parents=True, exist_ok=True)

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql+psycopg://postgres:postgres@localhost:5432/tosabermetrics",
)

FIRST_MLB_SEASON = 1871          # National Association; FanGraphs and Lahman start here
FIRST_STATCAST_SEASON = 2015     # Savant leaderboards start in 2015
# Latest completed regular season: before April, last year's season is the newest.
_today = dt.date.today()
LATEST_SEASON = _today.year if _today.month >= 11 else _today.year - 1

# Polite delay between requests to the same site (seconds).
# Baseball-Reference allows at most 20 requests/minute; we only hit it twice.
REQUEST_DELAY = float(os.environ.get("REQUEST_DELAY", "1.5"))

USER_AGENT = "ToSabermetricsOrNot data pull (personal research project)"
