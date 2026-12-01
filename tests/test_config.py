import pytest

from nightscout_agent.config import Config

NAMES = ("NIGHTSCOUT_URL", "NIGHTSCOUT_TOKEN", "NOTIFY_URLS", "REPORT_HOUR", "STALE_MINUTES", "CHECK_MINUTES",
         "TIMEZONE", "AGENT_BUS_TOKEN", "AGENT_BUS_PORT", "STATE_DIR")


def env(monkeypatch, **kv):
    for n in NAMES:
        monkeypatch.delenv(n, raising=False)
    for k, v in {"NIGHTSCOUT_URL": "https://ns.example/", "NIGHTSCOUT_TOKEN": "reader-0123456789abcdef",
                 "NOTIFY_URLS": "json://x", **kv}.items():
        monkeypatch.setenv(k, v)


def test_defaults(monkeypatch):
    env(monkeypatch)
    c = Config.from_env()
    assert c.url == "https://ns.example" and c.token == "reader-0123456789abcdef"
    assert (c.report_hour, c.stale_minutes, c.check_minutes, c.timezone) == (7, 30, 5, "America/New_York")
    assert str(c.tz) == "America/New_York" and c.state_dir == "/var/lib/nightscout-agent"


@pytest.mark.parametrize("kv", [{"NIGHTSCOUT_URL": ""}, {"NIGHTSCOUT_TOKEN": ""}, {"NOTIFY_URLS": ""},
                                {"NIGHTSCOUT_URL": "ftp://x"}, {"REPORT_HOUR": "24"}, {"STALE_MINUTES": "4"},
                                {"CHECK_MINUTES": "0"}, {"TIMEZONE": "Mars/Base"}])
def test_rejects(monkeypatch, kv):
    env(monkeypatch, **kv)
    with pytest.raises(SystemExit):
        Config.from_env()
