"""Nightscout API v1, read-only: readings, treatments, the latest device status and the site's thresholds.

The token goes in the `token` query parameter; it is never put in an error message.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

import requests

TIMEOUT = 30
MAX = 20000  # a month of 5-minute readings is about 8,900


class NightscoutError(Exception):
    pass


@dataclass(frozen=True)
class Reading:
    ts: float  # epoch seconds
    sgv: int  # mg/dL
    direction: str = ""


@dataclass(frozen=True)
class Thresholds:
    very_low: int = 55  # bgLow
    low: int = 70  # bgTargetBottom
    high: int = 180  # bgTargetTop
    very_high: int = 260  # bgHigh


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class Nightscout:
    def __init__(self, url: str, token: str, session=None):
        self.url, self.token = url.rstrip("/"), token
        self.session = session or requests.Session()

    def _get(self, path: str, params: dict | None = None):
        query = {**(params or {}), "token": self.token}
        try:
            r = self.session.get(self.url + path, params=query, timeout=TIMEOUT)
        except requests.RequestException as exc:
            raise NightscoutError(f"can't reach Nightscout: {type(exc).__name__}") from None
        if r.status_code == 401:
            raise NightscoutError("Nightscout answered 401: the token was refused")
        if r.status_code >= 300:
            raise NightscoutError(f"Nightscout answered HTTP {r.status_code} to {path}")
        try:
            return r.json()
        except ValueError:
            raise NightscoutError(f"Nightscout's answer to {path} isn't JSON") from None

    def _list(self, path: str, params: dict | None = None) -> list:
        out = self._get(path, params)
        if not isinstance(out, list):
            raise NightscoutError(f"Nightscout's answer to {path} isn't a list")
        return out

    @staticmethod
    def _readings(entries: list) -> list[Reading]:
        seen: dict[int, Reading] = {}
        for e in entries:
            sgv, ms = e.get("sgv"), e.get("date")
            if isinstance(sgv, int) and not isinstance(sgv, bool) and isinstance(ms, (int, float)) and ms not in seen:
                seen[int(ms)] = Reading(ms / 1000, sgv, str(e.get("direction") or ""))
        return [seen[k] for k in sorted(seen)]

    def readings(self, start: float, end: float) -> list[Reading]:
        """Readings from start (inclusive) to end (exclusive), oldest first, one per timestamp."""
        return self._readings(self._list("/api/v1/entries/sgv.json", {
            "find[date][$gte]": int(start * 1000), "find[date][$lt]": int(end * 1000), "count": MAX}))

    def latest(self) -> Reading | None:
        out = self._readings(self._list("/api/v1/entries/sgv.json", {"count": 1}))
        return out[-1] if out else None

    def treatments(self, start: float, end: float) -> list[dict]:
        return self._list("/api/v1/treatments.json", {
            "find[created_at][$gte]": _iso(start), "find[created_at][$lt]": _iso(end), "count": MAX})

    def device_status(self) -> dict:
        out = self._list("/api/v1/devicestatus.json", {"count": 1})
        return out[0] if out and isinstance(out[0], dict) else {}

    def thresholds(self) -> Thresholds:
        status = self._get("/api/v1/status.json")
        t = ((status or {}).get("settings") or {}).get("thresholds") or {} if isinstance(status, dict) else {}
        d = Thresholds()

        def pick(key: str, default: int) -> int:
            v = t.get(key)
            return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else default
        return Thresholds(pick("bgLow", d.very_low), pick("bgTargetBottom", d.low), pick("bgTargetTop", d.high),
                          pick("bgHigh", d.very_high))
