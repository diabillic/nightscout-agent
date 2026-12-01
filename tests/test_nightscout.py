from datetime import datetime, timezone

import pytest
import requests

from nightscout_agent.nightscout import Nightscout, NightscoutError, Reading, Thresholds

BASE, TOKEN = "https://ns.example", "reader-0123456789abcdef"


class Resp:
    def __init__(self, body=None, status=200, text=""):
        self.status_code, self.body, self.text = status, body, text

    def json(self):
        if self.body is None:
            raise ValueError("no JSON")
        return self.body


class FakeSession:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url[len(BASE):], dict(params or {})))
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def ns(*responses):
    s = FakeSession(*responses)
    return Nightscout(BASE, TOKEN, session=s), s


def test_readings_query_and_dedupe():
    entries = [{"date": 3_000_000, "sgv": 120, "direction": "Flat"}, {"date": 1_000_000, "sgv": 100},
               {"date": 3_000_000, "sgv": 120}, {"date": 2_000_000, "sgv": None}, {"date": 2_500_000, "sgv": 110}]
    client, s = ns(Resp(entries))
    out = client.readings(1000.0, 4000.0)
    assert out == [Reading(1000.0, 100, ""), Reading(2500.0, 110, ""), Reading(3000.0, 120, "Flat")]
    path, params = s.calls[0]
    assert path == "/api/v1/entries/sgv.json"
    assert params["find[date][$gte]"] == 1_000_000 and params["find[date][$lt]"] == 4_000_000
    assert params["token"] == TOKEN and params["count"] == 20000


def test_latest():
    client, _ = ns(Resp([{"date": 5_000_000, "sgv": 140, "direction": "SingleUp"}]))
    assert client.latest() == Reading(5000.0, 140, "SingleUp")
    client, _ = ns(Resp([]))
    assert client.latest() is None


def test_treatments_iso_bounds():
    client, s = ns(Resp([{"eventType": "Bolus", "insulin": 1}]))
    start = datetime(2026, 11, 30, 5, tzinfo=timezone.utc).timestamp()
    assert client.treatments(start, start + 86400) == [{"eventType": "Bolus", "insulin": 1}]
    params = s.calls[0][1]
    assert params["find[created_at][$gte]"] == "2026-11-30T05:00:00.000Z"
    assert params["find[created_at][$lt]"] == "2026-12-01T05:00:00.000Z"


def test_device_status():
    client, _ = ns(Resp([{"pump": {"suspended": False}}]))
    assert client.device_status() == {"pump": {"suspended": False}}
    client, _ = ns(Resp([]))
    assert client.device_status() == {}


def test_thresholds_mapping_and_defaults():
    client, _ = ns(Resp({"settings": {"thresholds": {"bgLow": 54, "bgTargetBottom": 72}}}))
    assert client.thresholds() == Thresholds(54, 72, 180, 260)


@pytest.mark.parametrize("resp", [requests.ConnectionError(f"failed {BASE}?token={TOKEN}"), Resp(status=401),
                                  Resp(status=500, text=f"boom {TOKEN}"), Resp({"not": "a list"})])
def test_errors_hide_token(resp):
    client, _ = ns(resp)
    with pytest.raises(NightscoutError) as exc:
        client.readings(0, 1)
    assert TOKEN not in str(exc.value)
    if isinstance(resp, Resp) and resp.status_code == 401:
        assert "token was refused" in str(exc.value)
