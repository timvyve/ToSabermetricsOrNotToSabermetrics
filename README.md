# ToSabermetricsOrNot
In the world of advanced statistics in nearly every sport, here I will delve into how much these stats really describe a player's value. How much does fWAR matter? Batting average? The eye test?

## Data pipeline

The website will let you pick a team or position and compare players within a season or across MLB history. This pipeline pulls the data behind it into PostgreSQL.

| Source | What | Seasons |
|---|---|---|
| [Lahman database](https://sabr.org/lahman-database/) (2025 release, read from the [Lahman R package](https://github.com/cdalzell/Lahman) copy because SABR only offers a Box click-through download) | Batting, pitching, fielding, positions, teams, awards, All-Star games, salaries, Hall of Fame | 1871 on |
| [Chadwick Bureau register](https://github.com/chadwickbureau/register) | Player id map across Lahman/BRef, FanGraphs, MLBAM and Retrosheet | all |
| [FanGraphs](https://www.fangraphs.com) leaderboards | Every player-season with fWAR, wOBA, wRC+, FIP, plate discipline and more | 1871 on |
| [Baseball-Reference](https://www.baseball-reference.com) WAR files | bWAR and its components per player-season | 1871 on |
| [Baseball Savant](https://baseballsavant.mlb.com) leaderboards | Statcast expected stats, exit velocity/barrels, percentile ranks | 2015 on |

Raw tables land in the `raw` schema; `sql/views.sql` builds the views the site uses: `player_ids`, `player_season_position`, `player_season_batting`, `player_season_pitching`, `player_career_batting`, `player_career_pitching`.

### Run it

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env              # point DATABASE_URL at your Postgres
docker compose up -d              # or use Postgres.app / Homebrew
python -m etl.pull                # everything; add --start 2015 to test quickly
```

Downloads are cached in `data/raw/` (not committed), so a rerun only fetches what is missing. Use `--refresh` to re-download. `data/pull_report.json` lists rows and season range per table.

### Data terms

- Baseball-Reference allows at most 20 requests a minute and does not allow training ML models on its data. This pipeline makes two requests to it.
- Retrosheet data, if added later, requires this notice: "The information used here was obtained free of charge from and is copyrighted by Retrosheet. Interested parties may contact Retrosheet at www.retrosheet.org."
