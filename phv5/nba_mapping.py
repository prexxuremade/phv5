"""Explicit, auditable SportsDataIO -> PHV5 NBA metric mapping.

No provider field aliases are guessed here. The operator supplies raw JSON paths
from the selected snapshot; every mapped value retains its source path and raw value.
"""
from __future__ import annotations
import math
from typing import Any

NBA_ENGINE_FIELDS = ("ortg", "drtg", "pace", "ftr", "three_rate")


def get_path(record: dict, path: str) -> Any:
    """Read a dot-separated path from a raw provider record."""
    value: Any = record
    for part in (path or "").split("."):
        if not part:
            return None
        if isinstance(value, dict):
            value = value.get(part)
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            return None
    return value


def _numeric(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def map_nba_team_record(record: dict, *, team_path: str, field_paths: dict[str, str]) -> dict:
    """Map one raw team-stat record; report every missing or nonnumeric field."""
    raw = record.get("raw", record)
    if not isinstance(raw, dict):
        raw = {}
    team = get_path(raw, team_path)
    metrics, provenance, issues = {}, {}, []
    if team is None or str(team).strip() == "":
        issues.append(f"Team identity missing at path '{team_path}'.")
    for field in NBA_ENGINE_FIELDS:
        path = field_paths.get(field, "").strip()
        if not path:
            issues.append(f"No provider path configured for {field}.")
            continue
        value = get_path(raw, path)
        if not _numeric(value):
            issues.append(f"{field} at '{path}' is missing or nonnumeric.")
            continue
        metrics[field] = float(value)
        provenance[field] = {"path": path, "raw_value": value, "transformation": "none; direct numeric mapping"}
    return {"team": str(team).strip() if team is not None else None,
            "metrics": metrics, "provenance": provenance, "issues": issues,
            "complete": not issues, "data_mode": record.get("data_mode", "UNKNOWN")}


def build_nba_engine_input(records: list[dict], *, home_team: str, away_team: str,
                           team_path: str, field_paths: dict[str, str], league_ortg: float,
                           home_rest: float = 1, away_rest: float = 1,
                           home_b2b: bool = False, away_b2b: bool = False) -> dict:
    """Build NBA engine input only when exactly one complete record matches each team."""
    mapped = [map_nba_team_record(r, team_path=team_path, field_paths=field_paths) for r in records]
    result = {"status": "UNMAPPED", "mapped_records": mapped, "engine_input": None, "issues": []}
    for label, name in (("home", home_team), ("away", away_team)):
        matches = [r for r in mapped if r["team"] and r["team"].casefold() == name.strip().casefold()]
        if len(matches) != 1:
            result["issues"].append(f"{label.title()} team '{name}' matched {len(matches)} records; exactly one is required.")
        elif not matches[0]["complete"]:
            result["issues"].extend([f"{label.title()} ({name}): {x}" for x in matches[0]["issues"]])
    if not _numeric(league_ortg) or float(league_ortg) <= 0:
        result["issues"].append("League ORtg must be supplied as a positive numeric value; it is not inferred from team records.")
    if result["issues"]:
        return result
    h = next(r for r in mapped if r["team"].casefold() == home_team.strip().casefold())
    a = next(r for r in mapped if r["team"].casefold() == away_team.strip().casefold())
    result.update({"status": "MAPPED", "engine_input": {
        "home": h["metrics"], "away": a["metrics"], "league_ortg": float(league_ortg),
        "home_rest": float(home_rest), "away_rest": float(away_rest),
        "home_b2b": bool(home_b2b), "away_b2b": bool(away_b2b)},
        "provenance": {"home": h["provenance"], "away": a["provenance"],
                       "league_ortg": {"source": "operator supplied", "transformation": "none"}},
        "data_mode": sorted({r["data_mode"] for r in (h, a)})[0]})
    return result
