"""The numbers behind the reports: time in range and friends, low and high episodes, time-of-day blocks,
insulin totals. Pure functions over Readings (oldest first, one per timestamp)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Iterable
from zoneinfo import ZoneInfo

from .nightscout import Reading, Thresholds

GAP = 15 * 60  # a longer gap between readings ends an episode
STEP = 5 * 60  # one reading every 5 minutes
LOW_MIN = 15 * 60  # a low lasts at least this long
HIGH_MIN = 120 * 60  # a high lasts this long, or goes over the very-high line
BLOCKS = (("overnight", 0, 6), ("morning", 6, 12), ("afternoon", 12, 18), ("evening", 18, 24))


def day_bounds(day: date, tz: ZoneInfo) -> tuple[float, float]:
    """Local midnight to the next local midnight (23 or 25 hours on clock-change days)."""
    start = datetime(day.year, day.month, day.day, tzinfo=tz)
    nxt = day + timedelta(days=1)
    return start.timestamp(), datetime(nxt.year, nxt.month, nxt.day, tzinfo=tz).timestamp()


def period_bounds(first: date, last: date, tz: ZoneInfo) -> tuple[float, float]:
    return day_bounds(first, tz)[0], day_bounds(last, tz)[1]


@dataclass
class Stats:
    n: int
    minutes: float
    in_range: float = 0.0  # percent of readings
    below: float = 0.0
    very_low: float = 0.0
    above: float = 0.0
    very_high: float = 0.0
    average: float | None = None
    sd: float | None = None
    cv: float | None = None  # percent
    gmi: float | None = None  # estimated A1c, percent
    coverage: float = 0.0  # percent of the readings the period could hold


def summarize(readings: Iterable[Reading], start: float, end: float, th: Thresholds) -> Stats:
    values = [r.sgv for r in readings if start <= r.ts < end]
    minutes = (end - start) / 60
    n = len(values)
    if not n:
        return Stats(0, minutes)

    def pct(k: int) -> float:
        return k * 100 / n
    average = sum(values) / n
    sd = math.sqrt(sum((v - average) ** 2 for v in values) / n)
    return Stats(
        n=n, minutes=minutes,
        in_range=pct(sum(th.low <= v <= th.high for v in values)),
        below=pct(sum(v < th.low for v in values)),
        very_low=pct(sum(v < th.very_low for v in values)),
        above=pct(sum(v > th.high for v in values)),
        very_high=pct(sum(v > th.very_high for v in values)),
        average=average, sd=sd, cv=sd * 100 / average if average else None,
        gmi=3.31 + 0.02392 * average,
        coverage=min(100.0, n * 100 / (minutes / 5)) if minutes > 0 else 0.0)


@dataclass
class Episode:
    kind: str  # low | high
    start: float  # first reading
    end: float  # last reading + 5 minutes
    extreme: int  # lowest or highest value

    @property
    def minutes(self) -> int:
        return round((self.end - self.start) / 60)


def _kind(v: int, th: Thresholds) -> str:
    return "low" if v < th.low else "high" if v > th.high else ""


def episodes(readings: list[Reading], th: Thresholds) -> list[Episode]:
    out: list[Episode] = []
    run: list[Reading] = []

    def close() -> None:
        if not run:
            return
        kind = _kind(run[0].sgv, th)
        length = run[-1].ts - run[0].ts + STEP
        values = [r.sgv for r in run]
        if kind == "low" and length >= LOW_MIN:
            out.append(Episode("low", run[0].ts, run[-1].ts + STEP, min(values)))
        elif kind == "high" and (length >= HIGH_MIN or max(values) > th.very_high):
            out.append(Episode("high", run[0].ts, run[-1].ts + STEP, max(values)))
        run.clear()

    for r in readings:
        kind = _kind(r.sgv, th)
        if run and (kind != _kind(run[0].sgv, th) or r.ts - run[-1].ts > GAP):
            close()
        if kind:
            run.append(r)
    close()
    return out


def block_of(ts: float, tz: ZoneInfo) -> str:
    hour = datetime.fromtimestamp(ts, tz).hour
    return next(name for name, lo, hi in BLOCKS if lo <= hour < hi)


def by_block(readings: Iterable[Reading], tz: ZoneInfo) -> dict[str, list[Reading]]:
    out: dict[str, list[Reading]] = {name: [] for name, _, _ in BLOCKS}
    for r in readings:
        out[block_of(r.ts, tz)].append(r)
    return out


@dataclass
class Insulin:
    auto_n: int = 0  # automatic correction boluses
    auto_u: float = 0.0
    bolus_n: int = 0  # every other bolus
    bolus_u: float = 0.0
    carb_n: int = 0
    carb_g: float = 0.0


def _num(v) -> float:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0


def insulin(treatments: Iterable[dict]) -> Insulin:
    out = Insulin()
    for t in treatments:
        if t.get("eventType") == "Temp Basal":
            continue
        units, carbs = _num(t.get("insulin")), _num(t.get("carbs"))
        if units > 0:
            if t.get("eventType") == "Correction Bolus" and "AUTOCORRECTION" in str(t.get("notes") or "").upper():
                out.auto_n, out.auto_u = out.auto_n + 1, out.auto_u + units
            else:
                out.bolus_n, out.bolus_u = out.bolus_n + 1, out.bolus_u + units
        if carbs > 0:
            out.carb_n, out.carb_g = out.carb_n + 1, out.carb_g + carbs
    return out
