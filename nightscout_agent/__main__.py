"""Entry point: python -m nightscout_agent [check]

At REPORT_HOUR: yesterday's daily report; on Mondays also last week's; on the 1st also last month's. Every
CHECK_MINUTES: says once when the newest reading is more than STALE_MINUTES old, and once when readings are
back. Read-only: nothing is ever written to Nightscout. `check` prints yesterday's report without sending it.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from datetime import date, datetime, timedelta

from . import health
from .bus import Approvals, BusTool, Runtime, schema, serve_mcp
from .config import Config
from .findings import Finding
from .nightscout import Nightscout, NightscoutError, Reading
from .notice import ICONS, Message, Outbox, Section
from .reports import Days, daily, monthly, weekly
from .state import State
from .stats import day_bounds, period_bounds, summarize

log = logging.getLogger("nightscout_agent")

TICK = 60
LOOP_WITHIN = 900  # a monthly report reads two months of readings
AUTHOR = "Nightscout agent"
AVATAR = ICONS.format("nightscout")
ARROWS = {"DoubleUp": "⇈", "SingleUp": "↑", "FortyFiveUp": "↗", "Flat": "→", "FortyFiveDown": "↘",
          "SingleDown": "↓", "DoubleDown": "⇊"}
KINDS = ("daily", "weekly", "monthly")
DOWN = "Can't reach Nightscout"


def gap(seconds: float) -> str:
    minutes = max(0, round(seconds / 60))
    h, m = divmod(minutes, 60)
    return f"{m} m" if not h else f"{h} h {m} m"


def split_days(readings: list[Reading], first: date, last: date, tz) -> Days:
    out: Days = []
    d = first
    while d <= last:
        start, end = day_bounds(d, tz)
        out.append((d, [r for r in readings if start <= r.ts < end]))
        d += timedelta(days=1)
    return out


def reasons(status: dict) -> list[str]:
    """What the latest device status says about missing readings. The sensor-in-range flag is left out: it
    reads false while readings arrive."""
    pump, connect = status.get("pump") or {}, status.get("connect") or {}
    out = []
    if pump.get("suspended") is True:
        out.append("The pump is suspended.")
    if connect.get("conduitInRange") is False:
        out.append("The phone app isn't connected to the pump.")
    if connect.get("conduitMedicalDeviceInRange") is False:
        out.append("The pump is out of the phone's range.")
    return out


class Agent:
    def __init__(self, cfg: Config, state: State, outbox: Outbox, ns: Nightscout, runtime: Runtime | None = None):
        self.cfg, self.state, self.outbox, self.ns = cfg, state, outbox, ns
        self.runtime = runtime or Runtime("nightscout")
        self.lock = threading.RLock()  # the loop and the bus share the state

    @property
    def run_state(self) -> dict:
        return self.state["run"]

    # --- Telling people. Messages are saved first, so a Discord outage can't lose one. ---

    def say(self, title: str, level: str, sections: list[Section]) -> None:
        self.state["pending"].setdefault("messages", []).append(
            {"title": title, "level": level,
             "sections": [{"heading": s.heading, "lines": s.lines, "note": s.note, "bullets": s.bullets} for s in sections]})
        self.state.save()

    def flush(self) -> None:
        queue = self.state["pending"].get("messages", [])
        while queue:
            m = queue[0]
            if not self.outbox.send(Message(m["title"], m["level"], [Section(**s) for s in m["sections"]], AUTHOR)):
                return
            queue.pop(0)
            self.state.save()

    def problem(self, key: str, title: str, lines: list[str]) -> None:
        """Said once, while the problem stays the same."""
        known = self.state["problems"]
        if known.get(key) != title:
            known[key] = title
            self.say(f"❌ {title}", "error", [Section("", lines, bullets=False)])
        self.record()

    def clear(self, key: str) -> None:
        title = self.state["problems"].pop(key, None)
        if title:
            self.say(f"✅ Resolved: {title}", "ok", [])
        self.record()

    def record(self) -> None:
        findings = [Finding(k, v, "error") for k, v in self.state["problems"].items()]
        if self.state["stale"].get("since"):
            findings.append(Finding("stale", "No new glucose readings", "warning"))
        self.runtime.record(findings, None)

    # --- Stale readings ---

    def check_stale(self, now: float) -> None:
        with self.lock:
            try:
                latest = self.ns.latest()
            except NightscoutError as exc:
                self.problem("nightscout", DOWN, [str(exc), "Stale readings aren't checked meanwhile."])
                self.flush()
                return
            self.clear("nightscout")
            stale = self.state["stale"]
            age = now - latest.ts if latest else None
            if age is None or age > self.cfg.stale_minutes * 60:
                if not stale.get("since"):
                    stale["since"] = latest.ts if latest else now
                    self.state.save()
                    self.say_stale(latest, age)
            elif stale.get("since"):
                back = gap(latest.ts - stale["since"])
                stale.clear()
                self.say(f"✅ Glucose readings are back after {back}", "ok", [Section("", [
                    f"Latest {self.describe(latest)}"], bullets=False)])
            self.record()
            self.state.save()
            self.flush()

    def describe(self, r: Reading) -> str:
        arrow = ARROWS.get(r.direction, "")
        when = datetime.fromtimestamp(r.ts, self.cfg.tz).strftime("%H:%M")
        return f"{r.sgv}{' ' + arrow if arrow else ''} at {when}"

    def say_stale(self, latest: Reading | None, age: float | None) -> None:
        if latest is None:
            self.say("⚠️ Nightscout has no glucose readings", "warning", [Section("", [
                "The newest reading is missing altogether."], bullets=False)])
            return
        lines = [f"Last reading {self.describe(latest)}"]
        try:
            lines += reasons(self.ns.device_status())
        except NightscoutError as exc:
            log.warning("No device status: %s", exc)
        self.say(f"⚠️ No new glucose readings for {int(age // 60)} minutes", "warning",
                 [Section("", lines, bullets=False)])

    # --- Reports ---

    def periods(self, now: float) -> dict[str, tuple[date, date]]:
        """The period each kind of report covers today (first and last day)."""
        today = datetime.fromtimestamp(now, self.cfg.tz).date()
        yesterday = today - timedelta(days=1)
        out = {"daily": (yesterday, yesterday)}
        if today.weekday() == 0:
            out["weekly"] = (today - timedelta(days=7), yesterday)
        if today.day == 1:
            out["monthly"] = (yesterday.replace(day=1), yesterday)
        return out

    def due_reports(self, now: float) -> list[str]:
        if datetime.fromtimestamp(now, self.cfg.tz).hour < self.cfg.report_hour:
            return []
        return [k for k, (first, _) in self.periods(now).items() if self.run_state.get(k) != first.isoformat()]

    def build(self, kind: str, first: date, last: date) -> Message:
        tz = self.cfg.tz
        th = self.ns.thresholds()
        start, end = period_bounds(first, last, tz)
        treatments = self.ns.treatments(start, end)
        if kind == "daily":
            before = day_bounds(first - timedelta(days=7), tz)[0]
            readings = self.ns.readings(before, end)
            prior = summarize(readings, before, start, th)
            return daily(first, readings, prior, treatments, th, tz)
        if kind == "weekly":
            p_first = first - timedelta(days=7)
        else:
            p_first = (first - timedelta(days=1)).replace(day=1)
        p_start, p_end = period_bounds(p_first, first - timedelta(days=1), tz)
        prior = summarize(self.ns.readings(p_start, p_end), p_start, p_end, th)
        days = split_days(self.ns.readings(start, end), first, last, tz)
        return (weekly if kind == "weekly" else monthly)(first, days, prior, treatments, th, tz)

    def send_report(self, kind: str, now: float) -> bool:
        first, last = self.periods(now)[kind]
        with self.lock:
            try:
                msg = self.build(kind, first, last)
            except NightscoutError as exc:  # its own problem, so the stale check can't clear it
                self.problem("report", f"Can't build the {kind} report",
                             [str(exc), "It's tried again at every check until it goes out."])
                self.flush()
                return False
            self.clear("report")
            self.say(msg.title, msg.level, msg.sections)
            self.run_state[kind] = first.isoformat()
            self.state["report"][kind] = {"period": first.isoformat(), "at": now, "title": msg.title}
            self.state.save()
            self.flush()
            return True

    # --- Scheduling ---

    def asked_to_run(self) -> bool:
        """`touch run-now` in the state folder, or the bus's agent_run_check: yesterday's daily report now."""
        if self.runtime.wake.is_set():
            self.runtime.wake.clear()
            return True
        try:
            os.unlink(self.cfg.run_now_path)
            return True
        except OSError:
            return False

    def start(self, now: float) -> None:
        """A new deployment sends its first reports at the next REPORT_HOUR."""
        if "started" not in self.run_state:
            for kind in self.due_reports(now):
                self.run_state[kind] = self.periods(now)[kind][0].isoformat()
            self.run_state["started"] = now
            self.state.save()

    def tick(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        self.flush()
        if self.asked_to_run():
            self.send_report("daily", now)
        if now - float(self.run_state.get("checked") or 0) >= self.cfg.check_minutes * 60:
            self.run_state["checked"] = now
            self.state.save()
            self.check_stale(now)
            for kind in self.due_reports(now):
                if not self.send_report(kind, now):
                    break  # Nightscout is down: the rest wait for the next check too
        self.flush()

    def run(self) -> None:
        self.start(time.time())
        while True:
            health.beat("loop", LOOP_WITHIN)
            try:
                self.tick()
            except Exception:  # keep the daemon alive; the next tick may succeed
                log.exception("Tick failed")
            self.runtime.wake.wait(TICK)

    # --- Bus tools ---

    def status(self) -> dict:
        now = time.time()
        latest = self.ns.latest()
        th = self.ns.thresholds()
        age = None if latest is None else round((now - latest.ts) / 60, 1)
        return {
            "latest": None if latest is None else {
                "value": latest.sgv, "unit": "mg/dL", "arrow": ARROWS.get(latest.direction, ""),
                "direction": latest.direction,
                "at": datetime.fromtimestamp(latest.ts, self.cfg.tz).isoformat(timespec="minutes"),
                "age_minutes": age},
            "stale": age is None or age > self.cfg.stale_minutes,
            "stale_since": self.state["stale"].get("since"),
            "thresholds": {"very_low": th.very_low, "low": th.low, "high": th.high, "very_high": th.very_high},
            "reports": dict(self.state["report"]),
        }

    def tools(self) -> list[BusTool]:
        # The agent never changes anything, so even a check is read-only.
        return self.runtime.common_tools(check_is_destructive=False) + [
            BusTool("nightscout_status", "Nightscout (CGM): the latest glucose reading in mg/dL with its trend arrow "
                    "and age, whether readings are stale, the site's low/high thresholds, and the last daily, weekly "
                    "and monthly report titles. agent_run_check posts yesterday's daily report.", schema(),
                    self.status),
        ]


def show(cfg: Config, ns: Nightscout) -> None:
    """Changes nothing: the newest reading, and yesterday's daily report as it would be posted."""
    latest = ns.latest()
    if latest:
        age = (time.time() - latest.ts) / 60
        print(f"Newest reading {latest.sgv} {ARROWS.get(latest.direction, '')} ({age:.0f} min ago)")
    else:
        print("No readings")
    agent = Agent(cfg, State(os.devnull), Outbox([]), ns)
    first, last = agent.periods(time.time())["daily"]
    msg = agent.build("daily", first, last)
    print(msg.title)
    print(msg.markdown())


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    cfg = Config.from_env()
    ns = Nightscout(cfg.url, cfg.token)
    if sys.argv[1:] == ["check"]:
        show(cfg, ns)
        return
    health.reset()
    runtime = Runtime("nightscout", revision=_revision())
    agent = Agent(cfg, State(cfg.state_path), Outbox(cfg.notify_urls, avatar=AVATAR), ns, runtime)
    if cfg.bus_token and cfg.bus_port:
        approvals = Approvals("nightscout", cfg.approval_notify_urls, mode=cfg.approval_mode)
        serve_mcp("0.0.0.0", cfg.bus_port, cfg.bus_token, agent.tools(), "nightscout-agent", approvals)
        health.endpoint("agent bus", f"http://127.0.0.1:{cfg.bus_port}/health")
    log.info("Starting: reports at %02d:00 %s, stale after %d min (checked every %d min), bus=%s",
             cfg.report_hour, cfg.timezone, cfg.stale_minutes, cfg.check_minutes, bool(cfg.bus_token))
    agent.run()


def _revision() -> str:
    try:
        with open(os.path.join(os.path.dirname(__file__), "..", "REVISION"), encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return "dev"


if __name__ == "__main__":
    main()
