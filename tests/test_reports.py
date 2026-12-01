from datetime import date, timedelta

from nightscout_agent.nightscout import Thresholds
from nightscout_agent.reports import daily, monthly, weekly
from nightscout_agent.stats import Stats
from tests.helpers import NY, at, flat_day, series

TH = Thresholds()
D = date(2026, 11, 30)  # a Monday
WEEK = date(2026, 11, 23)


def section(msg, heading):
    return next(s for s in msg.sections if s.heading == heading)


def prior(in_range):
    return Stats(n=2000, minutes=10080, in_range=in_range, average=150, cv=30, gmi=6.9, coverage=95)


def day_values(lows=(), highs=()):
    """288 readings at 120, with low runs (index, values) and high runs (index, values) dropped in."""
    values = [120] * 288
    for start, run in list(lows) + list(highs):
        values[start:start + len(run)] = run
    return values


def sample_day():
    low = (38, [65, 63, 61, 62, 64, 66])  # 03:10-03:35
    high = (236, [200] * 15 + [284] + [210] * 15)  # 19:40-22:10
    return series(at(D), day_values([low], [high]))


def test_daily_title_and_blocks():
    msg = daily(D, sample_day(), prior(74), [], TH, NY)
    assert msg.title == "🩸 Mon Nov 30 · 87% in range (7-day avg 74%)"
    overnight = section(msg, "⏰ When it happened").lines[0]
    assert overnight.startswith("Overnight 12–6 AM · avg ") and overnight.endswith(" · low 3:10–3:40 AM (lowest 61)")
    evening = section(msg, "⏰ When it happened").lines[-1]
    assert evening.startswith("Evening 6 PM–12 AM") and evening.endswith(" · high 7:40–10:15 PM (peak 284)")
    assert section(msg, "📉 Lows").lines == ["3:10–3:40 AM · 30 min · lowest 61"]
    assert section(msg, "📈 Highs").lines == ["7:40–10:15 PM · 2 h 35 min · peak 284"]
    card = section(msg, "📊 Scorecard").lines
    assert card[0] == "In range 87% · below 70 2% (under 55 0%) · above 180 11% (over 260 0%)"
    assert card[1].startswith("Average ") and "estimated A1c" in card[1] and card[1].endswith("sensor data 100%")


def test_daily_without_prior_or_episodes():
    msg = daily(D, flat_day(D), None, [], TH, NY)
    assert msg.title == "🩸 Mon Nov 30 · 100% in range"
    assert [s.heading for s in msg.sections] == ["⏰ When it happened", "📊 Scorecard", "💉 Insulin"]


def test_daily_insulin_line():
    treatments = [{"eventType": "Correction Bolus", "insulin": 0.2, "notes": "AUTOCORRECTION"},
                  {"eventType": "Correction Bolus", "insulin": 0.3, "notes": "AUTOCORRECTION"},
                  {"eventType": "Bolus", "insulin": 1.5}, {"eventType": "Carb Correction", "carbs": 30}]
    msg = daily(D, flat_day(D), None, treatments, TH, NY)
    assert section(msg, "💉 Insulin").lines == ["2 auto-corrections, 0.5 U · 1 bolus, 1.5 U · 1 carb entry, 30 g"]


def pattern_week():
    days = []
    for i in range(7):
        d = WEEK + timedelta(days=i)
        lows = [(36, [62, 62, 62, 62])] if i in (0, 2, 4) else []  # 03:00-03:20 Mon, Wed, Fri
        highs = [(234, [200] * 30)] if i in (1, 3, 5, 6) else []  # 19:30-22:00 Tue, Thu, Sat, Sun
        days.append((d, series(at(d), day_values(lows, highs))))
    return days


def test_weekly_patterns():
    lines = section(weekly(WEEK, pattern_week(), None, [], TH, NY), "🔁 Patterns").lines
    assert "Lows overnight on 3 of 7 nights" in lines
    assert "Highs in the evening on 4 of 7 days" in lines
    assert any(line.startswith("Time in range in the evening was 17 points below the week's") for line in lines)
    assert len(lines) == 3


def test_weekly_no_patterns():
    days = [(WEEK + timedelta(days=i), flat_day(WEEK + timedelta(days=i))) for i in range(7)]
    assert section(weekly(WEEK, days, None, [], TH, NY), "🔁 Patterns").lines == ["No repeating patterns."]


def test_weekly_best_worst_and_changes():
    runs = [40, 10, 50, 60, 70, 112, 80]
    days = [(WEEK + timedelta(days=i), series(at(WEEK + timedelta(days=i)), day_values(highs=[(150, [200] * n)])))
            for i, n in enumerate(runs)]
    msg = weekly(WEEK, days, prior(73), [], TH, NY)
    assert msg.title == "🩸 Week of Nov 23 · 79% in range (prior week 73%)"
    assert section(msg, "📊 Scorecard").lines[0].startswith("In range 79% (+6) · below 70 0% (+0)")
    assert section(msg, "🏆 Best and worst").lines == ["Best Tue (97%) · worst Sat (61%)"]
    each = section(msg, "📅 Each day").lines
    assert len(each) == 7 and each[0].startswith("Mon · 86% · avg ")


def test_monthly_weeks_clipped():
    first = date(2026, 11, 1)
    days = [(first + timedelta(days=i), flat_day(first + timedelta(days=i))) for i in range(30)]
    msg = monthly(first, days, prior(72), [], TH, NY)
    assert msg.title == "🩸 November · 100% in range (October 72%)"
    weeks = section(msg, "📅 Week by week").lines
    assert weeks[0] == "Nov 1–Nov 1 · 100%" and weeks[1] == "Nov 2–Nov 8 · 100%" and weeks[-1] == "Nov 30–Nov 30 · 100%"


def test_no_readings():
    assert daily(D, [], None, [], TH, NY).title == "🩸 Mon Nov 30 · no readings"
    empty_week = [(WEEK + timedelta(days=i), []) for i in range(7)]
    assert weekly(WEEK, empty_week, None, [], TH, NY).title == "🩸 Week of Nov 23 · no readings"
    first = date(2026, 11, 1)
    assert monthly(first, [(first + timedelta(days=i), []) for i in range(30)], None, [], TH, NY).title == \
        "🩸 November · no readings"


def test_no_advice_words():
    first = date(2026, 11, 1)
    msgs = [daily(D, sample_day(), prior(74), [], TH, NY), weekly(WEEK, pattern_week(), prior(70), [], TH, NY),
            monthly(first, [(first + timedelta(days=i), flat_day(first + timedelta(days=i))) for i in range(30)],
                    None, [], TH, NY)]
    for msg in msgs:
        text = (msg.title + " " + msg.markdown()).lower()
        for word in ("should", "consider", " try", "recommend"):
            assert word not in text


def test_span_across_midnight_and_noon():
    from nightscout_agent.reports import span
    from nightscout_agent.stats import Episode
    assert span(Episode("high", at(D, 23, 40), at(D, 23, 40) + 35 * 60, 250), NY) == "11:40 PM–12:15 AM"
    assert span(Episode("high", at(D, 11, 30), at(D, 12, 45), 250), NY) == "11:30 AM–12:45 PM"
    assert span(Episode("low", at(D, 0, 5), at(D, 0, 25), 60), NY) == "12:05–12:25 AM"
