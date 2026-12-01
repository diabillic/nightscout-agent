"""Synthetic readings for tests: never real data."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from nightscout_agent.nightscout import Reading

NY = ZoneInfo("America/New_York")


def at(d: date, hour: int = 0, minute: int = 0) -> float:
    return datetime(d.year, d.month, d.day, hour, minute, tzinfo=NY).timestamp()


def series(start: float, values, step: int = 300) -> list[Reading]:
    return [Reading(start + i * step, int(v)) for i, v in enumerate(values)]


def flat_day(d: date, value: int = 120) -> list[Reading]:
    return series(at(d), [value] * 288)
