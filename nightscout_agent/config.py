"""Environment-driven configuration."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _int(name: str, default: int, lo: int, hi: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        value = int(raw) if raw else default
    except ValueError:
        raise SystemExit(f"{name} must be a whole number, got {raw!r}") from None
    if not lo <= value <= hi:
        raise SystemExit(f"{name} must be from {lo} to {hi}, got {value}")
    return value


def _list(name: str) -> list[str]:
    raw = os.environ.get(name, "")
    return [p.strip() for p in raw.replace("\n", ",").split(",") if p.strip()]


@dataclass
class Config:
    url: str  # the Nightscout site
    token: str  # a read-only access token (Admin Tools -> Subjects, role "readable")
    notify_urls: list[str]

    report_hour: int = 7  # reports, in TIMEZONE
    stale_minutes: int = 30  # newest reading older than this: say so
    check_minutes: int = 5  # how often the newest reading is checked
    timezone: str = "America/New_York"  # days, time-of-day blocks and report times

    # Agent bus: MCP endpoint for the assistant
    bus_token: str = ""
    bus_port: int = 8765
    approval_mode: str = "code"
    approval_notify_urls: list[str] = field(default_factory=list)

    state_dir: str = "/var/lib/nightscout-agent"

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def state_path(self) -> str:
        return os.path.join(self.state_dir, "state.json")

    @property
    def run_now_path(self) -> str:
        return os.path.join(self.state_dir, "run-now")

    @classmethod
    def from_env(cls) -> "Config":
        url = os.environ.get("NIGHTSCOUT_URL", "").strip().rstrip("/")
        if not url:
            raise SystemExit("NIGHTSCOUT_URL is required")
        if not url.startswith(("http://", "https://")):
            raise SystemExit("NIGHTSCOUT_URL must start with http:// or https://")
        token = os.environ.get("NIGHTSCOUT_TOKEN", "").strip()
        if not token:
            raise SystemExit("NIGHTSCOUT_TOKEN is required (a read-only access token)")
        notify = _list("NOTIFY_URLS")
        if not notify:
            raise SystemExit("NOTIFY_URLS is required")
        zone = os.environ.get("TIMEZONE", "").strip() or "America/New_York"
        try:
            ZoneInfo(zone)
        except (ZoneInfoNotFoundError, ValueError):
            raise SystemExit(f"TIMEZONE {zone!r} isn't a known time zone") from None
        return cls(
            url=url,
            token=token,
            notify_urls=notify,
            report_hour=_int("REPORT_HOUR", 7, 0, 23),
            stale_minutes=_int("STALE_MINUTES", 30, 5, 1440),
            check_minutes=_int("CHECK_MINUTES", 5, 1, 60),
            timezone=zone,
            bus_token=os.environ.get("AGENT_BUS_TOKEN", "").strip(),
            bus_port=_int("AGENT_BUS_PORT", 8765, 1, 65535),
            approval_mode=os.environ.get("APPROVAL_MODE", "").strip().lower() or "code",
            approval_notify_urls=_list("APPROVAL_NOTIFY_URLS"),
            state_dir=os.environ.get("STATE_DIR", "").strip() or "/var/lib/nightscout-agent",
        )
