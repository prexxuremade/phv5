"""SportsDataIO v3 adapter. Trial responses are always tagged TEST_SCRAMBLED."""
from __future__ import annotations
import os, time, requests
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

BASE_URL = "https://api.sportsdata.io/v3"
SPORTS = ("NBA", "CBB", "NFL", "CFB", "NHL")
# SportsDataIO documents sport-specific resources. NFL's live/final score feed is ScoresByDate;
# the other defaults use GamesByDate. Paths remain editable in the UI because entitlements vary.
DEFAULT_PATHS = {
    "NFL": "scores/json/ScoresByDate/{date}",
    "NBA": "scores/json/GamesByDate/{date}",
    "CBB": "scores/json/GamesByDate/{date}",
    "CFB": "scores/json/GamesByDate/{date}",
    "NHL": "scores/json/GamesByDate/{date}",
}

class SportsDataIOError(RuntimeError):
    pass

@dataclass
class FeedResult:
    sport: str
    endpoint: str
    fetched_at: str
    data_mode: str
    records: Any
    status_code: int
    elapsed_ms: int
    request_id: str | None = None

class SportsDataIOClient:
    def __init__(self, api_key: str | None = None, timeout: int = 20, session=None):
        self.api_key = (api_key or os.getenv("SPORTSDATAIO_API_KEY", "")).strip()
        self.timeout = timeout
        self.session = session or requests.Session()

    @property
    def configured(self):
        return bool(self.api_key)

    def get(self, sport: str, path: str, *, params: dict | None = None) -> FeedResult:
        sport = sport.upper()
        if sport not in SPORTS:
            raise SportsDataIOError(f"Unsupported sport: {sport}")
        if not self.api_key:
            raise SportsDataIOError("Missing SPORTSDATAIO_API_KEY. Add it to Streamlit secrets or the environment.")
        path = path.strip().lstrip('/')
        if not path or '..' in path:
            raise SportsDataIOError("Invalid endpoint path.")
        url = f"{BASE_URL}/{sport.lower()}/{path}"
        start = time.monotonic()
        try:
            response = self.session.get(url, headers={"Ocp-Apim-Subscription-Key": self.api_key,
                                                       "Accept": "application/json"},
                                        params=params or {}, timeout=self.timeout)
        except requests.RequestException as exc:
            raise SportsDataIOError(f"Network error calling SportsDataIO: {exc.__class__.__name__}") from exc
        elapsed = int((time.monotonic() - start) * 1000)
        if response.status_code in (401, 403):
            raise SportsDataIOError(f"SportsDataIO rejected the key or this feed is not enabled (HTTP {response.status_code}).")
        if response.status_code == 429:
            raise SportsDataIOError("SportsDataIO rate limit reached (HTTP 429). Wait before retrying.")
        if response.status_code >= 400:
            body = (response.text or "")[:240].replace('\n', ' ')
            raise SportsDataIOError(f"SportsDataIO HTTP {response.status_code}: {body}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise SportsDataIOError("SportsDataIO returned a non-JSON response.") from exc
        return FeedResult(sport=sport, endpoint=url.replace(self.api_key, "[REDACTED]"),
                          fetched_at=datetime.now(timezone.utc).isoformat(),
                          data_mode="TEST_SCRAMBLED", records=payload,
                          status_code=response.status_code, elapsed_ms=elapsed,
                          request_id=response.headers.get("x-ms-request-id") or response.headers.get("request-id"))

    def fetch_slate(self, sport: str, date_iso: str, endpoint_template: str | None = None) -> FeedResult:
        from datetime import date
        date.fromisoformat(date_iso)
        template = endpoint_template or DEFAULT_PATHS[sport.upper()]
        return self.get(sport, template.format(date=date_iso))

    def test_connection(self, sport: str = "NFL", path: str = "scores/json/CurrentSeason") -> FeedResult:
        return self.get(sport, path)


def is_scrambled_mode(result: FeedResult | dict) -> bool:
    mode = result.data_mode if isinstance(result, FeedResult) else result.get("data_mode")
    return mode == "TEST_SCRAMBLED"
