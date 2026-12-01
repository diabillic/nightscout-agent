from datetime import date

from nightscout_agent.__main__ import Agent
from nightscout_agent.config import Config
from nightscout_agent.nightscout import NightscoutError, Reading, Thresholds
from nightscout_agent.state import State
from tests.helpers import at, series

MON = date(2026, 11, 30)
TUE = date(2026, 12, 1)


class FakeNS:
    """Readings of 120 every 5 minutes everywhere; the newest reading is set by each test."""

    def __init__(self):
        self.latest_reading, self.status, self.fail, self.calls = None, {}, None, []

    def _maybe_fail(self, what):
        self.calls.append(what)
        if self.fail:
            raise self.fail

    def readings(self, start, end):
        self._maybe_fail("readings")
        first = start - start % 300 + (300 if start % 300 else 0)
        return series(first, [120] * int((end - first + 299) // 300))

    def latest(self):
        self._maybe_fail("latest")
        return self.latest_reading

    def treatments(self, start, end):
        self._maybe_fail("treatments")
        return []

    def device_status(self):
        self._maybe_fail("device_status")
        return self.status

    def thresholds(self):
        self._maybe_fail("thresholds")
        return Thresholds()


class FakeOutbox:
    def __init__(self):
        self.sent = []

    def __len__(self):
        return 1

    def send(self, msg):
        self.sent.append(msg)
        return True


def make(tmp_path, state=None):
    cfg = Config("https://ns.example", "reader-0123456789abcdef", ["json://x"], state_dir=str(tmp_path))
    return Agent(cfg, state or State(cfg.state_path), FakeOutbox(), FakeNS())


def titles(agent):
    return [m.title for m in agent.outbox.sent]


def text(msg):
    return msg.title + "\n" + msg.markdown()


# --- The stale alert ---

def test_stale_alert_once_then_back(tmp_path):
    a = make(tmp_path)
    now = at(MON, 14)
    a.ns.latest_reading = Reading(now - 40 * 60, 132, "FortyFiveDown")
    a.check_stale(now)
    a.check_stale(now + 300)
    assert len(a.outbox.sent) == 1
    msg = a.outbox.sent[0]
    assert msg.title == "⚠️ No new glucose readings for 40 minutes" and msg.level == "warning"
    assert "Last reading 132 ↘ at 1:20 PM" in text(msg)
    a.ns.latest_reading = Reading(now + 300, 128, "Flat")
    a.check_stale(now + 360)
    assert titles(a)[-1] == "✅ Glucose readings are back after 45 m"
    a.check_stale(now + 600)
    assert len(a.outbox.sent) == 2


def test_fresh_reading_says_nothing(tmp_path):
    a = make(tmp_path)
    now = at(MON, 14)
    a.ns.latest_reading = Reading(now - 29 * 60, 120)
    a.check_stale(now)
    assert a.outbox.sent == []


def test_stale_reason_lines(tmp_path):
    a = make(tmp_path)
    now = at(MON, 14)
    a.ns.latest_reading = Reading(now - 3600, 120)
    a.ns.status = {"pump": {"suspended": True}, "connect": {"conduitInRange": False, "conduitSensorInRange": False}}
    a.check_stale(now)
    body = text(a.outbox.sent[0])
    assert "pump is suspended" in body and "phone app" in body and "sensor" not in body.lower()


def test_sensor_flag_alone_gives_no_reason(tmp_path):
    a = make(tmp_path)
    now = at(MON, 14)
    a.ns.latest_reading = Reading(now - 3600, 120)
    a.ns.status = {"pump": {"suspended": False}, "connect": {"conduitInRange": True, "conduitSensorInRange": False,
                                                             "conduitMedicalDeviceInRange": True}}
    a.check_stale(now)
    assert len(a.outbox.sent[0].sections[0].lines) == 1


def test_unreachable_is_not_stale(tmp_path):
    a = make(tmp_path)
    now = at(MON, 14)
    a.ns.fail = NightscoutError("can't reach Nightscout: ConnectionError")
    a.check_stale(now)
    a.check_stale(now + 300)
    assert titles(a) == ["❌ Can't reach Nightscout"]
    a.ns.fail, a.ns.latest_reading = None, Reading(now, 120)
    a.check_stale(now + 600)
    assert titles(a)[-1] == "✅ Resolved: Can't reach Nightscout"


def test_stale_survives_restart(tmp_path):
    a = make(tmp_path)
    now = at(MON, 14)
    a.ns.latest_reading = Reading(now - 3600, 120)
    a.check_stale(now)
    b = make(tmp_path, State(a.cfg.state_path))
    b.ns.latest_reading = a.ns.latest_reading
    b.check_stale(now + 300)
    assert b.outbox.sent == []


# --- The schedule ---

def reports(agent):
    return [t for t in titles(agent) if t.startswith("🩸")]


def fresh(agent, now):
    agent.ns.latest_reading = Reading(now - 60, 120)


def test_daily_at_report_hour(tmp_path):
    a = make(tmp_path)
    a.start(at(TUE, 6))
    for hour, minute in ((6, 55), (7, 0), (8, 0)):
        fresh(a, at(TUE, hour, minute))
        a.tick(at(TUE, hour, minute))
    assert [t for t in reports(a) if not t.startswith("🩸 November")] == ["🩸 Mon Nov 30 · 100% in range (7-day avg 100%)"]


def test_monday_sends_daily_and_weekly(tmp_path):
    a = make(tmp_path)
    a.start(at(MON, 6))
    fresh(a, at(MON, 7))
    a.tick(at(MON, 7))
    assert reports(a) == ["🩸 Sun Nov 29 · 100% in range (7-day avg 100%)",
                          "🩸 Week of Nov 23 · 100% in range (prior week 100%)"]


def test_first_sends_monthly(tmp_path):
    a = make(tmp_path)
    a.start(at(TUE, 6))
    fresh(a, at(TUE, 7))
    a.tick(at(TUE, 7))
    assert reports(a)[1] == "🩸 November · 100% in range (October 100%)"


def test_report_retried_when_down(tmp_path):
    a = make(tmp_path)
    a.start(at(MON, 6))
    a.ns.fail = NightscoutError("down")
    a.tick(at(MON, 7))
    assert reports(a) == [] and "❌ Can't reach Nightscout" in titles(a)
    a.ns.fail = None
    fresh(a, at(MON, 7, 5))
    a.tick(at(MON, 7, 5))
    a.tick(at(MON, 7, 10))
    assert len(reports(a)) == 2


def test_start_after_hour_skips_today(tmp_path):
    a = make(tmp_path)
    a.start(at(MON, 10))
    fresh(a, at(MON, 10, 1))
    a.tick(at(MON, 10, 1))
    assert reports(a) == []


def test_restart_after_hour_sends_missed_report(tmp_path):
    a = make(tmp_path)
    a.start(at(MON, 6))
    b = make(tmp_path, State(a.cfg.state_path))
    b.start(at(MON, 9))
    fresh(b, at(MON, 9))
    b.tick(at(MON, 9))
    assert len(reports(b)) == 2


def test_wake_sends_daily_now(tmp_path):
    a = make(tmp_path)
    a.start(at(MON, 10))
    a.runtime.request_check()
    fresh(a, at(MON, 15))
    a.tick(at(MON, 15))
    assert reports(a) == ["🩸 Sun Nov 29 · 100% in range (7-day avg 100%)"]


# --- The bus ---

def test_status_fields(tmp_path):
    import time
    a = make(tmp_path)
    now = time.time()
    a.ns.latest_reading = Reading(now - 600, 142, "SingleUp")
    s = a.status()
    assert s["latest"]["value"] == 142 and s["latest"]["arrow"] == "↑" and 9 <= s["latest"]["age_minutes"] <= 11
    assert s["stale"] is False and s["stale_since"] is None
    assert s["thresholds"] == {"very_low": 55, "low": 70, "high": 180, "very_high": 260}
    assert s["reports"] == {}


def test_status_when_stale(tmp_path):
    import time
    a = make(tmp_path)
    a.ns.latest_reading = Reading(time.time() - 3600, 120)
    assert a.status()["stale"] is True


def test_tools_read_only(tmp_path):
    tools = make(tmp_path).tools()
    assert "nightscout_status" in {t.name for t in tools}
    assert all(t.read_only for t in tools)


def test_report_failure_doesnt_flap(tmp_path):
    """Readings work but treatments fail: one error, not an error/resolved pair every check."""
    a = make(tmp_path)
    a.start(at(MON, 6))

    def broken(start, end):
        raise NightscoutError("Nightscout answered HTTP 500 to /api/v1/treatments.json")
    a.ns.treatments = broken
    for minute in (0, 5, 10, 15):
        fresh(a, at(MON, 7, minute))
        a.tick(at(MON, 7, minute))
    assert [t for t in titles(a) if t.startswith(("❌", "✅"))] == ["❌ Can't build the daily report"]
