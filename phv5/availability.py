"""Structured availability costs and UNPRICED star-cluster rules.
All costs are projected points. In-averages prevents double charging absences
already represented in team ratings.
"""
from __future__ import annotations
import math

TEAM_CAP = 8.0
STATUS_MULTIPLIER = {
    "OUT": 1.0,
    "DOUBTFUL": 0.90,
    "QUESTIONABLE": 0.50,
    "PROBABLE": 0.10,
    "AVAILABLE": 0.0,
    "ACTIVE": 0.0,
    "IN": 0.0,
}
IN_AVERAGES_FACTOR = {"YES": 0.0, "NO": 1.0, "UNKNOWN": 0.5}


def calculate_availability(players, team_cap: float = TEAM_CAP):
    if not isinstance(players, list):
        raise ValueError("Availability players must be a structured list.")
    if isinstance(team_cap, bool) or not isinstance(team_cap, (int, float)) or not math.isfinite(float(team_cap)) or team_cap <= 0:
        raise ValueError("Team cap must be a positive finite number.")
    totals = {"home": 0.0, "away": 0.0}
    charges, stamps, seen = [], [], set()
    star_out = {"home": 0, "away": 0}
    star_unpriced_absence = {"home": 0, "away": 0}
    for i, p in enumerate(players):
        if not isinstance(p, dict):
            raise ValueError(f"Player row {i+1} must be an object.")
        team = str(p.get("team", "")).lower().strip()
        name = str(p.get("player", "")).strip()
        status = str(p.get("status", "")).upper().strip()
        value = p.get("value")
        if team not in totals or not name:
            raise ValueError(f"Player row {i+1} requires team=home/away and player name.")
        if status not in STATUS_MULTIPLIER:
            raise ValueError(f"Unknown status '{status}' for {name}.")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)) or value < 0:
            raise ValueError(f"Player value for {name} must be a finite non-negative number.")
        in_avg = str(p.get("in_averages", "UNKNOWN")).upper().strip()
        if in_avg in ("TRUE", "YES", "Y", "1"): in_avg = "YES"
        elif in_avg in ("FALSE", "NO", "N", "0"): in_avg = "NO"
        elif in_avg not in IN_AVERAGES_FACTOR: raise ValueError(f"Invalid in_averages value for {name}; use YES, NO, or UNKNOWN.")
        key=(team,name.casefold())
        if key in seen: raise ValueError(f"Duplicate player row: {name} ({team}).")
        seen.add(key)
        is_star = bool(p.get("star", False))
        status_weight = STATUS_MULTIPLIER[status]
        average_factor = IN_AVERAGES_FACTOR[in_avg]
        raw = float(value) * status_weight * average_factor
        room=max(0.0, float(team_cap)-totals[team])
        applied=min(raw, room)
        totals[team]+=applied
        row={"team":team,"player":name,"status":status,"player_value":float(value),
             "status_multiplier":status_weight,"in_averages":in_avg,"in_averages_factor":average_factor,
             "raw_charge":round(raw,4),"applied_charge":round(applied,4),"star":is_star,
             "capped":applied+1e-9<raw}
        if is_star and status == "QUESTIONABLE":
            row["stamp"] = "UNPRICED-DOUBT"
            stamps.append({"stamp":"UNPRICED-DOUBT","team":team,"player":name,
                           "status":status,"charge":round(applied,4),"demotes_by_itself":False})
        if is_star and status == "OUT": star_out[team] += 1
        if is_star and status in ("DOUBTFUL", "QUESTIONABLE") and in_avg in ("NO", "UNKNOWN"):
            star_unpriced_absence[team] += 1
        charges.append(row)
    unpriced_teams=[]
    for team in ("home", "away"):
        if star_out[team] >= 2 or (star_out[team] >= 1 and star_unpriced_absence[team] >= 1):
            unpriced_teams.append(team)
    return {"team_cap":float(team_cap),"home_charge":round(totals["home"],4),
            "away_charge":round(totals["away"],4),"charges":charges,
            "stamps":stamps,"unpriced":bool(unpriced_teams),"unpriced_teams":unpriced_teams,
            "star_out_counts":star_out,"star_unpriced_absence_counts":star_unpriced_absence,
            "star_unpriced_absence_includes_unknown":True,
            "source":"structured_player_inputs"}
