"""PHV5 NBA ratings construction — ported from the primary model's working code.

Provenance (primary model, read-only source):
  - Possessions, ORtg/DRtg, the 25-pass iterative opponent adjustment, the
    GP/(GP+15) blend toward the prior, and pace are ported from the primary's
    `model_v2.py` (`poss`, `adj_ratings`, `build_ratings`, `project`).
  - FTr and 3PAr (three_rate) are ported from the primary's `model_v3.py`
    totals factors: per team, the mean over games of FTA/FGA and FG3A/FGA,
    computed from the current season's logs and NOT blended.
  - The projection league center is the primary's: `build_ratings` returns
    the mean of the prior seasons' league ORtgs and `project` prices against
    it. This module therefore emits league_ortg = mean of the prior seasons'
    league ORtgs (and also exposes the current season's league ORtg).

Spec authority: model-formula-full.md Sections 1-2.
  possessions = FGA + 0.44*FTA + turnovers - 0.30*total rebounds
  ORtg = points per 100 team possessions
  DRtg = points allowed per 100 opponent possessions
  Opponent adjustment: 25 iterative passes; each pass, a team's ORtg is
    adjusted by how much better/worse than league average the defenses it
    faced were (using the opponents' CURRENT adjusted DRtg that pass), and
    its DRtg symmetrically by the offenses faced.
  Blend: rating = w*this season + (1-w)*prior, w = GP/(GP+15) computed from
    games played (never a caller-supplied parameter), prior = the average of
    the team's final adjusted ratings over the previous 5 seasons, computed
    by running this same construction on prior-season game logs.
  TOTALS-UNTRUSTED: either team in a matchup has played fewer than 5 games.

Fail-closed rules (deliberate, per the PHV5 brief's no-invention posture):
  - Prior-season logs are an INPUT, never a hand-entered number. If they are
    absent or contain no usable games, build_ratings returns status UNRATED
    with reason MISSING_PRIOR instead of blending against an invented prior.
    (The primary silently shipped unblended current-season ratings for a
    team missing from the prior; this module refuses per-team as well — a
    current-season team with no prior in any supplied season is reported in
    `unrated_teams` with reason MISSING_PRIOR and excluded from `teams`.)
  - A team with no current-season games carries its prior forward (games=0,
    w=0), exactly as the primary does; its ftr/three_rate are then unknown
    (None) and a matchup built on it fails closed rather than using the
    primary v3's silent defaults (FTr 0.24 / league 3PAr).

Input rows are team game-log dicts in the primary's nba_team_game_logs
shape: one row per team per game, both teams' rows present per game.
Accepted keys (first match wins):
  team: "team" (required)
  game id: "game_id_espn" | "gid" | "game_id" (required)
  points: "team_points" | "points" | "pts" (required)
  "fga", "fta" (required); turnovers: "turnovers" | "tov";
  rebounds: "rebounds" | "reb"; three-point attempts: "fg3a" | "three_pa"
  (fg3a is required for three_rate; if absent, three_rate is None and
  matchup building fails closed naming it).
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Any, Iterable, Mapping, Optional, Sequence

# Spec constants — copied from the primary's model_v2.py (S_REB) and formula doc.
FTA_POSSESSION_COEF = 0.44
REB_POSSESSION_COEF = 0.30
ADJUSTMENT_PASSES = 25
BLEND_GAMES_SCALE = 15
TOTALS_UNTRUSTED_MIN_GAMES = 5
PRIOR_SEASONS_EXPECTED = 5

ENGINE_TEAM_FIELDS = ("ortg", "drtg", "pace", "ftr", "three_rate")


def _pick(row: Mapping[str, Any], *keys: str) -> Any:
    for k in keys:
        if k in row and row[k] is not None:
            return row[k]
    return None


def _num(row: Mapping[str, Any], *keys: str, required: bool = True) -> Optional[float]:
    value = _pick(row, *keys)
    if value is None:
        if required:
            raise ValueError(f"game-log row is missing required field '{keys[0]}': {dict(row)!r}")
        return None
    if isinstance(value, bool):
        raise ValueError(f"game-log field '{keys[0]}' must be a finite number, got {value!r}")
    try:
        value = float(value)  # CSV-shaped rows arrive as strings; the primary coerces with float() at load
    except (TypeError, ValueError):
        raise ValueError(f"game-log field '{keys[0]}' must be a finite number, got {value!r}")
    if not math.isfinite(value):
        raise ValueError(f"game-log field '{keys[0]}' must be a finite number, got {value!r}")
    return value


def possessions(fga: float, fta: float, turnovers: float, rebounds: float) -> float:
    """Estimated possessions = FGA + 0.44*FTA + turnovers - 0.30*rebounds.

    Ported verbatim from the primary's model_v2.poss (S_REB = 0.30; ESPN logs
    carry no offensive-rebound column, and 0.30 anchors league pace to ~99).
    """
    return fga + FTA_POSSESSION_COEF * fta + turnovers - REB_POSSESSION_COEF * rebounds


def row_possessions(row: Mapping[str, Any]) -> float:
    return possessions(
        _num(row, "fga"),
        _num(row, "fta"),
        _num(row, "turnovers", "tov"),
        _num(row, "rebounds", "reb"),
    )


def _normalize(row: Mapping[str, Any]) -> dict:
    team = _pick(row, "team")
    if team is None or str(team).strip() == "":
        raise ValueError(f"game-log row is missing 'team': {dict(row)!r}")
    gid = _pick(row, "game_id_espn", "gid", "game_id")
    if gid is None:
        raise ValueError(f"game-log row is missing a game id: {dict(row)!r}")
    fga = _num(row, "fga")
    fta = _num(row, "fta")
    fg3a = _num(row, "fg3a", "three_pa", required=False)
    return {
        "team": str(team).strip(),
        "gid": gid,
        "pts": _num(row, "team_points", "points", "pts"),
        "poss": possessions(fga, fta, _num(row, "turnovers", "tov"), _num(row, "rebounds", "reb")),
        "fga": fga,
        "fta": fta,
        "fg3a": fg3a,
    }


def adjusted_ratings(records: Iterable[Mapping[str, Any]], *, passes: int = ADJUSTMENT_PASSES) -> dict:
    """One season's opponent-adjusted ratings, ported from model_v2.adj_ratings.

    Returns {"teams": {team: {ortg, drtg, pace, games, ftr, three_rate}},
             "league_ortg": float}.
    Games are paired by game id; a game without exactly two rows from two
    distinct teams is skipped, exactly as the primary skips it.
    `passes` defaults to the spec's 25 and exists only so tests can prove the
    adjustment is genuinely iterative; production callers must not pass it.
    """
    rows = [_normalize(r) for r in records]
    teams: dict[str, dict] = defaultdict(lambda: {"gp": 0, "poss": 0.0, "pts": 0.0,
                                                  "opp_poss": 0.0, "opp_pts": 0.0, "pace": 0.0})
    opp_games: dict[str, list] = defaultdict(list)
    by_gid: dict[Any, dict] = defaultdict(dict)
    for rec in rows:
        by_gid[rec["gid"]][rec["team"]] = rec
    for gid, m in by_gid.items():
        if len(m) != 2:
            continue
        (t1, r1), (t2, r2) = list(m.items())
        game_pace = 0.5 * (r1["poss"] + r2["poss"])
        for t, r, o in ((t1, r1, r2), (t2, r2, r1)):
            v = teams[t]
            v["gp"] += 1
            v["poss"] += r["poss"]
            v["pts"] += r["pts"]
            v["opp_poss"] += o["poss"]
            v["opp_pts"] += o["pts"]
            v["pace"] += game_pace
            opp_games[t].append(o["team"])
    if not teams:
        return {"teams": {}, "league_ortg": 0.0}
    lg_poss = sum(v["poss"] for v in teams.values())
    lg_pts = sum(v["pts"] for v in teams.values())
    lg = 100.0 * lg_pts / lg_poss if lg_poss else 100.0
    ortg = {t: 100.0 * v["pts"] / v["poss"] for t, v in teams.items() if v["poss"]}
    drtg = {t: 100.0 * v["opp_pts"] / v["opp_poss"] for t, v in teams.items() if v["opp_poss"]}
    adj_o, adj_d = dict(ortg), dict(drtg)
    for _ in range(passes):
        new_o, new_d = {}, {}
        for t in teams:
            cnt = Counter(opp_games[t])
            n = sum(cnt.values())
            if not n:
                new_o[t], new_d[t] = adj_o.get(t, lg), adj_d.get(t, lg)
                continue
            mean_od = sum(adj_d.get(o, lg) * c for o, c in cnt.items()) / n
            mean_oo = sum(adj_o.get(o, lg) * c for o, c in cnt.items()) / n
            new_o[t] = ortg[t] - (mean_od - lg)
            new_d[t] = drtg[t] - (mean_oo - lg)
        adj_o, adj_d = new_o, new_d
    # FTr / 3PAr factors, ported from model_v3: per team, the mean over games
    # of FTA/FGA and FG3A/FGA across that team's rows. Not blended (see
    # build_ratings). three_rate is None if any row lacks a 3PA figure.
    fac: dict[str, dict] = defaultdict(lambda: {"n": 0, "ftr": 0.0, "par3": 0.0, "par3_ok": True})
    for rec in rows:
        if rec["fga"] <= 0:
            continue
        f = fac[rec["team"]]
        f["n"] += 1
        f["ftr"] += rec["fta"] / rec["fga"]
        if rec["fg3a"] is None:
            f["par3_ok"] = False
        else:
            f["par3"] += rec["fg3a"] / rec["fga"]
    out = {}
    for t, v in teams.items():
        f = fac.get(t)
        out[t] = {
            "ortg": adj_o.get(t, lg),
            "drtg": adj_d.get(t, lg),
            "pace": v["pace"] / v["gp"] if v["gp"] else 0.0,
            "games": v["gp"],
            "ftr": (f["ftr"] / f["n"]) if f and f["n"] else None,
            "three_rate": (f["par3"] / f["n"]) if f and f["n"] and f["par3_ok"] else None,
        }
    return {"teams": out, "league_ortg": lg}


def _season_record_sets(prior_seasons_records: Any) -> list:
    """Accept prior logs as a list of per-season record lists, a
    {season_label: records} mapping, or one flat list of rows carrying a
    'season' key. Returns a list of non-empty per-season record lists."""
    if prior_seasons_records is None:
        return []
    if isinstance(prior_seasons_records, Mapping):
        return [list(recs) for recs in prior_seasons_records.values() if recs]
    seq = list(prior_seasons_records)
    if not seq:
        return []
    if all(isinstance(s, Mapping) for s in seq) and all("team" in s for s in seq):
        grouped: dict[Any, list] = defaultdict(list)
        for row in seq:
            grouped[row.get("season")].append(row)
        if len(grouped) > 1 or None not in grouped:
            return [recs for recs in grouped.values() if recs]
        return [seq]
    return [list(recs) for recs in seq if recs]


def build_ratings(current_records: Iterable[Mapping[str, Any]],
                  prior_seasons_records: Any) -> dict:
    """Production ratings: 5-season prior + GP/(GP+15) blend.

    Ported from model_v2.build_ratings, with the fail-closed prior rule
    described in the module docstring. `prior_seasons_records` is the game
    logs of the previous seasons (expected: 5; the prior is the average of
    each team's final adjusted ratings over the seasons supplied, as the
    primary averages over the seasons in which the team appears).

    Returns {
      "status": "RATED" | "UNRATED",
      "reason": str | None,
      "teams": {team: {ortg, drtg, pace, games, ftr, three_rate}},
      "league_ortg": float,          # engine center: mean of prior seasons' league ORtgs (primary behavior)
      "current_league_ortg": float,  # current season's own league ORtg, for audit
      "prior_seasons_used": int,
      "unrated_teams": {team: reason},
    }
    """
    season_sets = _season_record_sets(prior_seasons_records)
    if not season_sets:
        return {"status": "UNRATED",
                "reason": "MISSING_PRIOR: prior-season game logs were not supplied. "
                          "The prior is computed by running this construction on prior-season "
                          "logs; a hand-entered prior is never accepted.",
                "teams": {}, "league_ortg": 0.0, "current_league_ortg": 0.0,
                "prior_seasons_used": 0, "unrated_teams": {}}
    prior_vals: dict[str, list] = defaultdict(list)
    prior_lgs: list[float] = []
    for recs in season_sets:
        adj = adjusted_ratings(recs)
        if not adj["teams"]:
            continue
        prior_lgs.append(adj["league_ortg"])
        for t, v in adj["teams"].items():
            prior_vals[t].append(v)
    if not prior_lgs:
        return {"status": "UNRATED",
                "reason": "MISSING_PRIOR: prior-season logs were supplied but contained no "
                          "complete games, so no prior could be constructed.",
                "teams": {}, "league_ortg": 0.0, "current_league_ortg": 0.0,
                "prior_seasons_used": 0, "unrated_teams": {}}
    prior = {t: {k: sum(v[k] for v in vals) / len(vals) for k in ("ortg", "drtg", "pace")}
             for t, vals in prior_vals.items()}
    prior_lg = sum(prior_lgs) / len(prior_lgs)
    cur = adjusted_ratings(list(current_records))
    cur_teams = cur["teams"]
    teams: dict[str, dict] = {}
    unrated: dict[str, str] = {}
    for t in set(prior) | set(cur_teams):
        if t in cur_teams and cur_teams[t]["games"]:
            gp = cur_teams[t]["games"]
            w = gp / (gp + BLEND_GAMES_SCALE)
            p = prior.get(t)
            if p is None:
                unrated[t] = ("MISSING_PRIOR: team has current-season games but no prior in any "
                              "supplied prior season; refusing to ship an unblended rating.")
                continue
            blended = {k: w * cur_teams[t][k] + (1 - w) * p[k] for k in ("ortg", "drtg", "pace")}
            blended.update({"games": gp,
                            "ftr": cur_teams[t]["ftr"],
                            "three_rate": cur_teams[t]["three_rate"],
                            "blend_weight": w})
            teams[t] = blended
        elif t in prior:
            carried = dict(prior[t])
            carried.update({"games": 0, "ftr": None, "three_rate": None, "blend_weight": 0.0})
            teams[t] = carried
    return {"status": "RATED", "reason": None, "teams": teams,
            "league_ortg": prior_lg, "current_league_ortg": cur["league_ortg"],
            "prior_seasons_used": len(prior_lgs), "unrated_teams": unrated}


def totals_untrusted(ratings_result: Mapping[str, Any], home: str, away: str) -> bool:
    """TOTALS-UNTRUSTED: either team has played fewer than 5 games this
    season (primary: model_v2.project's min(gp) < 5 stamp)."""
    teams = ratings_result.get("teams", {})
    if home not in teams or away not in teams:
        return True
    return min(teams[home]["games"], teams[away]["games"]) < TOTALS_UNTRUSTED_MIN_GAMES


def build_matchup_input(ratings_result: Mapping[str, Any], home_team: str, away_team: str,
                        *, home_rest: float = 1, away_rest: float = 1,
                        home_b2b: bool = False, away_b2b: bool = False,
                        availability_players: Optional[Sequence[Mapping[str, Any]]] = None) -> dict:
    """Build the exact engine-input dict PHV5 engines.calculate("NBA", ...)
    consumes (same shape as nba_mapping.build_nba_engine_input's output).

    Fails closed: any missing/unrated team, or a team whose ftr/three_rate
    could not be computed from the logs, returns status UNRATED with the
    reason named and engine_input None. Nothing is defaulted.
    """
    result = {"status": "UNRATED", "engine_input": None, "reason": None,
              "totals_untrusted": True, "audit": {}}
    if ratings_result.get("status") != "RATED":
        result["reason"] = ratings_result.get("reason") or "Ratings construction is UNRATED."
        return result
    teams = ratings_result["teams"]
    unrated = ratings_result.get("unrated_teams", {})
    sides = {}
    for label, name in (("home", home_team), ("away", away_team)):
        if name in unrated:
            result["reason"] = f"{label.title()} team '{name}': {unrated[name]}"
            return result
        r = teams.get(name)
        if r is None:
            result["reason"] = f"{label.title()} team '{name}' has no constructed rating."
            return result
        missing = [k for k in ENGINE_TEAM_FIELDS
                   if not isinstance(r.get(k), (int, float)) or isinstance(r.get(k), bool)
                   or not math.isfinite(float(r[k]))]
        if missing:
            result["reason"] = (f"{label.title()} team '{name}' is missing engine fields "
                                f"{missing} (not computable from the supplied logs).")
            return result
        sides[label] = {k: float(r[k]) for k in ENGINE_TEAM_FIELDS}
    engine_input = {
        "home": sides["home"], "away": sides["away"],
        "league_ortg": float(ratings_result["league_ortg"]),
        "home_rest": float(home_rest), "away_rest": float(away_rest),
        "home_b2b": bool(home_b2b), "away_b2b": bool(away_b2b),
    }
    if availability_players is not None:
        engine_input["availability_players"] = list(availability_players)
    result.update({
        "status": "MAPPED",
        "engine_input": engine_input,
        "totals_untrusted": totals_untrusted(ratings_result, home_team, away_team),
        "audit": {
            "home": {"team": home_team, "games": teams[home_team]["games"],
                     "blend_weight": teams[home_team].get("blend_weight")},
            "away": {"team": away_team, "games": teams[away_team]["games"],
                     "blend_weight": teams[away_team].get("blend_weight")},
            "league_ortg": {"value": float(ratings_result["league_ortg"]),
                            "source": "mean of prior seasons' league ORtgs (primary model_v2 projection center)"},
            "current_league_ortg": ratings_result.get("current_league_ortg"),
            "prior_seasons_used": ratings_result.get("prior_seasons_used"),
            "construction": "possessions = FGA + 0.44*FTA + TOV - 0.30*REB; 25-pass iterative "
                            "opponent adjustment; blend w = GP/(GP+15) toward the prior-season average",
        },
    })
    return result
