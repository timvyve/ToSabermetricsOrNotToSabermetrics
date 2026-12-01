-- Curated views the website will query. Built on the raw.* tables that
-- etl/pull.py loads. Re-run safely: every view is dropped and recreated.

DROP VIEW IF EXISTS player_career_pitching CASCADE;
DROP VIEW IF EXISTS player_career_batting CASCADE;
DROP VIEW IF EXISTS player_season_pitching CASCADE;
DROP VIEW IF EXISTS player_season_batting CASCADE;
DROP VIEW IF EXISTS player_season_position CASCADE;
DROP VIEW IF EXISTS player_ids CASCADE;

-- One row per player: Lahman id plus FanGraphs / MLBAM (Statcast) / Retrosheet ids.
CREATE VIEW player_ids AS
SELECT p.player_id,
       p.namefirst AS name_first, p.namelast AS name_last,
       p.namefirst || ' ' || p.namelast AS full_name,
       p.bats, p.throws, p.debut, p.finalgame AS final_game,
       p.bbref_id,
       c.key_fangraphs::bigint AS fangraphs_id,
       c.key_mlbam::bigint     AS mlbam_id,
       COALESCE(p.retro_id, c.key_retro) AS retro_id
FROM raw.lahman_people p
LEFT JOIN raw.chadwick_register c ON c.key_bbref = p.bbref_id;

-- Primary position each season = the position with the most games played there.
CREATE VIEW player_season_position AS
SELECT player_id, year_id AS season, pos
FROM (
    SELECT a.player_id, a.year_id, v.pos,
           ROW_NUMBER() OVER (PARTITION BY a.player_id, a.year_id ORDER BY v.games DESC) AS rn
    FROM (
        SELECT player_id, year_id,
               SUM(g_p) g_p, SUM(g_c) g_c, SUM(g_1b) g_1b, SUM(g_2b) g_2b, SUM(g_3b) g_3b,
               SUM(g_ss) g_ss, SUM(g_lf) g_lf, SUM(g_cf) g_cf, SUM(g_rf) g_rf, SUM(g_dh) g_dh
        FROM raw.lahman_appearances
        GROUP BY player_id, year_id
    ) a
    CROSS JOIN LATERAL (VALUES
        ('P', a.g_p), ('C', a.g_c), ('1B', a.g_1b), ('2B', a.g_2b), ('3B', a.g_3b),
        ('SS', a.g_ss), ('LF', a.g_lf), ('CF', a.g_cf), ('RF', a.g_rf), ('DH', a.g_dh)
    ) AS v(pos, games)
    WHERE COALESCE(v.games, 0) > 0
) ranked
WHERE rn = 1;

-- Season batting: Lahman counting stats (stints combined) + traditional rates,
-- with the teams played for and primary position.
CREATE VIEW player_season_batting AS
WITH s AS (
    SELECT player_id, year_id AS season,
           STRING_AGG(team_id, '/' ORDER BY stint) AS teams,
           MIN(lg_id) AS league,
           SUM(g) g, SUM(ab) ab, SUM(r) r, SUM(h) h, SUM(doubles) doubles, SUM(triples) triples,
           SUM(hr) hr, SUM(rbi) rbi, SUM(sb) sb, SUM(cs) cs, SUM(bb) bb, SUM(so) so,
           SUM(ibb) ibb, SUM(hbp) hbp, SUM(sh) sh, SUM(sf) sf, SUM(gidp) gidp
    FROM raw.lahman_batting
    GROUP BY player_id, year_id
)
SELECT s.*,
       ids.full_name, pos.pos,
       s.ab + COALESCE(s.bb,0) + COALESCE(s.hbp,0) + COALESCE(s.sh,0) + COALESCE(s.sf,0) AS pa,
       ROUND(s.h::numeric / NULLIF(s.ab,0), 3) AS avg,
       ROUND((s.h + COALESCE(s.bb,0) + COALESCE(s.hbp,0))::numeric
             / NULLIF(s.ab + COALESCE(s.bb,0) + COALESCE(s.hbp,0) + COALESCE(s.sf,0), 0), 3) AS obp,
       ROUND((s.h + s.doubles + 2*s.triples + 3*s.hr)::numeric / NULLIF(s.ab,0), 3) AS slg
FROM s
LEFT JOIN player_ids ids USING (player_id)
LEFT JOIN player_season_position pos USING (player_id, season);

CREATE VIEW player_season_pitching AS
SELECT p.player_id, p.year_id AS season,
       STRING_AGG(p.team_id, '/' ORDER BY p.stint) AS teams,
       MIN(ids.full_name) AS full_name,
       SUM(p.w) w, SUM(p.l) l, SUM(p.g) g, SUM(p.gs) gs, SUM(p.cg) cg, SUM(p.sho) sho, SUM(p.sv) sv,
       SUM(p.ipouts) ipouts, ROUND(SUM(p.ipouts) / 3.0, 1) AS ip,
       SUM(p.h) h, SUM(p.er) er, SUM(p.hr) hr, SUM(p.bb) bb, SUM(p.so) so, SUM(p.hbp) hbp,
       ROUND(27.0 * SUM(p.er) / NULLIF(SUM(p.ipouts),0), 2) AS era,
       ROUND(3.0 * (SUM(p.bb) + SUM(p.h)) / NULLIF(SUM(p.ipouts),0), 2) AS whip
FROM raw.lahman_pitching p
LEFT JOIN player_ids ids USING (player_id)
GROUP BY p.player_id, p.year_id;

-- Careers: sums of the season views with rates recomputed from the totals.
CREATE VIEW player_career_batting AS
SELECT player_id, MIN(full_name) AS full_name,
       MIN(season) AS first_season, MAX(season) AS last_season, COUNT(*) AS seasons,
       SUM(g) g, SUM(pa) pa, SUM(ab) ab, SUM(r) r, SUM(h) h, SUM(doubles) doubles,
       SUM(triples) triples, SUM(hr) hr, SUM(rbi) rbi, SUM(sb) sb, SUM(bb) bb, SUM(so) so,
       ROUND(SUM(h)::numeric / NULLIF(SUM(ab),0), 3) AS avg,
       ROUND((SUM(h) + SUM(bb) + COALESCE(SUM(hbp),0))::numeric
             / NULLIF(SUM(ab) + SUM(bb) + COALESCE(SUM(hbp),0) + COALESCE(SUM(sf),0), 0), 3) AS obp,
       ROUND((SUM(h) + SUM(doubles) + 2*SUM(triples) + 3*SUM(hr))::numeric / NULLIF(SUM(ab),0), 3) AS slg
FROM player_season_batting
GROUP BY player_id;

CREATE VIEW player_career_pitching AS
SELECT player_id, MIN(full_name) AS full_name,
       MIN(season) AS first_season, MAX(season) AS last_season, COUNT(*) AS seasons,
       SUM(w) w, SUM(l) l, SUM(g) g, SUM(gs) gs, SUM(sv) sv,
       ROUND(SUM(ipouts) / 3.0, 1) AS ip, SUM(so) so, SUM(bb) bb,
       ROUND(27.0 * SUM(er) / NULLIF(SUM(ipouts),0), 2) AS era,
       ROUND(3.0 * (SUM(bb) + SUM(h)) / NULLIF(SUM(ipouts),0), 2) AS whip
FROM player_season_pitching
GROUP BY player_id;
