from datetime import date

import pytest

from nightscout_agent.nightscout import Thresholds
from nightscout_agent.stats import Insulin, block_of, by_block, day_bounds, episodes, insulin, period_bounds, summarize
from tests.helpers import NY, at, series

TH = Thresholds()
D = date(2026, 11, 30)


def test_summary_numbers():
    start = at(D)
    s = summarize(series(start, [60, 100, 150, 200, 300]), start, start + 86400, TH)
    assert (s.n, s.below, s.very_low, s.in_range, s.above, s.very_high) == (5, 20, 0, 40, 40, 20)
    assert s.average == 162 and round(s.gmi, 1) == round(3.31 + 0.02392 * 162, 1)


def test_cv_and_coverage():
    start, end = day_bounds(D, NY)
    s = summarize(series(start, [100, 140] * 144), start, end, TH)
    assert s.cv == pytest.approx(16.67, abs=0.01) and s.coverage == 100


def test_empty_period():
    s = summarize([], *day_bounds(D, NY), TH)
    assert s.n == 0 and s.average is None and s.coverage == 0


def test_readings_outside_period_ignored():
    start, end = day_bounds(D, NY)
    s = summarize(series(start - 600, [300, 300, 100, 100]), start, end, TH)
    assert s.n == 2 and s.average == 100


def test_dst_day_has_25_hours():
    start, end = day_bounds(date(2026, 11, 1), NY)
    assert end - start == 25 * 3600
    assert summarize(series(start, [120] * 288), start, end, TH).coverage == 96


def test_period_bounds():
    assert period_bounds(date(2026, 11, 23), date(2026, 11, 29), NY) == (at(date(2026, 11, 23)), at(D))


def test_low_episode_needs_15_minutes():
    start = at(D, 3)
    [e] = episodes(series(start, [100, 65, 62, 64, 100]), TH)
    assert (e.kind, e.start, e.end, e.extreme) == ("low", start + 300, start + 900 + 300, 62)
    assert episodes(series(start, [100, 65, 62, 100]), TH) == []


def test_gap_splits_episode():
    start = at(D, 3)
    readings = series(start, [65, 64, 63]) + series(start + 1800, [62, 61, 60])
    assert [e.extreme for e in episodes(readings, TH)] == [63, 60]


def test_high_episode_rules():
    start = at(D, 19)
    [e] = episodes(series(start, [200] * 24), TH)
    assert (e.kind, e.extreme) == ("high", 200)
    [e] = episodes(series(start, [200, 220, 270, 240, 210, 190]), TH)
    assert (e.kind, e.extreme) == ("high", 270)
    assert episodes(series(start, [200] * 6), TH) == []


def test_blocks():
    assert block_of(at(D, 5, 59), NY) == "overnight"
    assert block_of(at(D, 6), NY) == "morning"
    assert block_of(at(D, 23, 59), NY) == "evening"
    groups = by_block(series(at(D, 11, 55), [100, 110, 120]), NY)
    assert [len(groups[b]) for b in ("overnight", "morning", "afternoon", "evening")] == [0, 1, 2, 0]


def test_insulin():
    out = insulin([{"eventType": "Correction Bolus", "insulin": 0.2, "notes": "AUTOCORRECTION"},
                   {"eventType": "Correction Bolus", "insulin": 0.3, "notes": "AUTOCORRECTION"},
                   {"eventType": "Bolus", "insulin": 1.5},
                   {"eventType": "Temp Basal", "insulin": 0.8, "rate": 1.2},
                   {"eventType": "Carb Correction", "carbs": 30}])
    assert out == Insulin(2, pytest.approx(0.5), 1, 1.5, 1, 30)
