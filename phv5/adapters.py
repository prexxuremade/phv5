"""Sport-specific SportsDataIO adapters and canonical PHV5 normalization.

Raw provider objects are preserved. Canonical fields are additive and deliberately
conservative: unknown provider fields are never discarded or guessed into metrics.
All records inherit TEST_SCRAMBLED while the configured free trial is in use.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Iterable
from datetime import datetime, timezone

SPORTS = ("NBA", "CBB", "NFL", "CFB", "NHL")

# Feed names are logical PHV5 concepts. Paths are configurable because API access
# varies by subscription. The documented date-schedule path is prefilled per sport.
FEED_CATALOG = {
    "NBA": {"schedule": "scores/json/GamesByDate/{date}", "teams": "", "players": "", "player_stats": "", "team_stats": "", "injuries": ""},
    "CBB": {"schedule": "scores/json/GamesByDate/{date}", "teams": "", "players": "", "player_stats": "", "team_stats": "", "injuries": ""},
    "NFL": {"schedule": "scores/json/ScoresByDate/{date}", "teams": "", "players": "", "player_stats": "", "team_stats": "", "injuries": ""},
    "CFB": {"schedule": "scores/json/GamesByDate/{date}", "teams": "", "players": "", "player_stats": "", "team_stats": "", "injuries": ""},
    "NHL": {"schedule": "scores/json/GamesByDate/{date}", "teams": "", "players": "", "player_stats": "", "team_stats": "", "injuries": ""},
}

ALIASES = {
    "game_id": ("GameID", "GameId", "game_id", "EventId", "EventID"),
    "date": ("Day", "Date", "GameDate", "StartTime", "DateTime", "date"),
    "status": ("Status", "GameStatus", "status", "InjuryStatus"),
    "home_team": ("HomeTeam", "HomeTeamName", "home_team", "HomeTeamKey"),
    "away_team": ("AwayTeam", "AwayTeamName", "away_team", "AwayTeamKey"),
    "team": ("Team", "TeamName", "TeamKey", "team"),
    "team_id": ("TeamID", "TeamId", "team_id"),
    "player_id": ("PlayerID", "PlayerId", "player_id", "ID"),
    "player": ("Name", "PlayerName", "FullName", "player", "Player"),
    "position": ("Position", "PositionCategory", "position"),
    "injury_status": ("InjuryStatus", "Status", "injury_status"),
    "injury_note": ("InjuryNotes", "Injury", "InjuryDescription", "injury_note"),
    # NHL-specific normalized goalie availability. Raw provider values remain under raw.
    "goalie_status": ("GoalieStatus", "StartingGoalieStatus", "StartingStatus", "StarterStatus", "GoalieAvailability", "GoalieDesignation", "goalie_status"),
    "goalie_confirmed": ("GoalieConfirmed", "StartingGoalieConfirmed", "IsStartingGoalieConfirmed", "goalie_confirmed"),
    "home_score": ("HomeTeamScore", "HomeScore", "home_score"),
    "away_score": ("AwayTeamScore", "AwayScore", "away_score"),
}

NESTED_LIST_KEYS = ("Games", "Players", "Teams", "PlayerStats", "TeamStats", "Scores", "Data", "Results", "Items")


def _first(obj: dict, names: Iterable[str]):
    for name in names:
        if name in obj and obj[name] is not None:
            return obj[name]
    return None


def records_from_payload(payload: Any) -> list[dict]:
    """Extract record-shaped objects from common SportsDataIO response envelopes."""
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for key in NESTED_LIST_KEYS:
            value = payload.get(key)
            if isinstance(value, list):
                return [x for x in value if isinstance(x, dict)]
        # Some endpoints return a single game/box-score object.
        return [payload]
    return []


def normalize_record(sport: str, feed: str, record: dict, *, fetched_at: str | None = None,
                     data_mode: str = "TEST_SCRAMBLED") -> dict:
    sport = sport.upper()
    if sport not in SPORTS:
        raise ValueError(f"Unsupported sport: {sport}")
    canonical = {key: _first(record, names) for key, names in ALIASES.items()}
    # A BoxScore response commonly wraps the game and player/team arrays.
    if isinstance(record.get("Game"), dict):
        game = record["Game"]
        for key in ("game_id", "date", "status", "home_team", "away_team", "home_score", "away_score"):
            canonical[key] = canonical[key] if canonical[key] is not None else _first(game, ALIASES[key])
    return {
        "sport": sport, "feed": feed, "fetched_at": fetched_at or datetime.now(timezone.utc).isoformat(),
        "data_mode": data_mode, "canonical": {k: v for k, v in canonical.items() if v is not None},
        "raw": record,
    }


@dataclass
class SportAdapter:
    sport: str
    client: Any

    def __post_init__(self):
        self.sport = self.sport.upper()
        if self.sport not in SPORTS:
            raise ValueError(f"Unsupported sport: {self.sport}")

    @property
    def feed_paths(self) -> dict:
        return dict(FEED_CATALOG[self.sport])

    def fetch(self, feed: str, *, date: str | None = None, season: str | None = None,
              week: int | None = None, path_override: str | None = None) -> dict:
        if feed not in self.feed_paths:
            raise ValueError(f"Unknown feed '{feed}' for {self.sport}")
        template = (path_override or self.feed_paths[feed]).strip()
        if not template:
            raise ValueError(f"No default {feed} endpoint for {self.sport}; enter the documented path for your subscription.")
        values = {"date": date or "", "season": season or "", "week": week if week is not None else ""}
        try:
            path = template.format(**values)
        except KeyError as exc:
            raise ValueError(f"Endpoint template uses unsupported placeholder: {exc}") from exc
        if "{" in path or "}" in path:
            raise ValueError("Endpoint template is missing a required value (date, season, or week).")
        result = self.client.get(self.sport, path)
        rows = records_from_payload(result.records)
        normalized = [normalize_record(self.sport, feed, row, fetched_at=result.fetched_at,
                                       data_mode=result.data_mode) for row in rows]
        return {
            "sport": self.sport, "feed": feed, "endpoint": result.endpoint,
            "fetched_at": result.fetched_at, "data_mode": result.data_mode,
            "status_code": result.status_code, "elapsed_ms": result.elapsed_ms,
            "record_count": len(normalized), "records": normalized,
            "raw_payload": result.records, "feed_result": result,
        }


def build_adapter_registry(client: Any) -> dict[str, SportAdapter]:
    return {sport: SportAdapter(sport, client) for sport in SPORTS}
