"""The daily, weekly and monthly reports, built by fixed rules. They describe what happened; they never
suggest changing anything."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .nightscout import Reading, Thresholds
from .notice import Message, Section
from .stats import BLOCKS, Episode, Insulin, Stats, block_of, by_block, day_bounds, episodes, insulin, \
    period_bounds, summarize

Days = list[tuple[date, list[Reading]]]


# --- Words ---

def pct(x: float) -> str:
    return f"{x:.0f}%"


def short(d: date) -> str:
    return f"{d:%b} {d.day}"


BLOCK_HOURS = {"overnight": "12–6 AM", "morning": "6 AM–12 PM", "afternoon": "12–6 PM", "evening": "6 PM–12 AM"}


def clock(ts: float, tz: ZoneInfo) -> str:
    """12-hour time: 3:10 AM."""
    t = datetime.fromtimestamp(ts, tz)
    return f"{t.hour % 12 or 12}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


def span(e: Episode, tz: ZoneInfo) -> str:
    """3:10–3:40 AM, or 11:40 PM–12:15 AM when it crosses noon or midnight."""
    a, b = clock(e.start, tz), clock(e.end, tz)
    return f"{a[:-3]}–{b}" if a[-2:] == b[-2:] else f"{a}–{b}"


def duration(minutes: int) -> str:
    h, m = divmod(minutes, 60)
    return f"{m} min" if not h else f"{h} h" if not m else f"{h} h {m} min"


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def where(block: str) -> str:
    return "overnight" if block == "overnight" else f"in the {block}"


def no_readings(label: str) -> Message:
    return Message(f"🩸 {label} · no readings", "info",
                   [Section("", ["Nightscout has no readings for this period."], bullets=False)])


def _change(cur: float, before: float | None, digits: int = 0) -> str:
    if before is None:
        return ""
    return f" ({round(cur, digits) - round(before, digits):+.{digits}f})"


def scorecard(s: Stats, th: Thresholds, prior: Stats | None = None) -> list[str]:
    p = prior if prior is not None and prior.n else None

    def c(field: str, digits: int = 0) -> str:
        return _change(getattr(s, field), getattr(p, field) if p else None, digits) if p else ""
    return [
        f"In range {pct(s.in_range)}{c('in_range')} · below {th.low} {pct(s.below)}{c('below')} "
        f"(under {th.very_low} {pct(s.very_low)}{c('very_low')}) · above {th.high} {pct(s.above)}{c('above')} "
        f"(over {th.very_high} {pct(s.very_high)}{c('very_high')})",
        f"Average {s.average:.0f}{c('average')} · estimated A1c {s.gmi:.1f}%{c('gmi', 1)} · "
        f"variability (CV) {pct(s.cv or 0)}{c('cv')} · sensor data {pct(s.coverage)}",
    ]


def insulin_lines(ins: Insulin, days: int = 1) -> list[str]:
    parts = []
    if ins.auto_n:
        parts.append(f"{plural(ins.auto_n, 'auto-correction')}, {ins.auto_u:.1f} U")
    if ins.bolus_n:
        parts.append(f"{plural(ins.bolus_n, 'bolus').replace('boluss', 'boluses')}, {ins.bolus_u:.1f} U")
    if ins.carb_n:
        parts.append(f"{plural(ins.carb_n, 'carb entry').replace('entrys', 'entries')}, {ins.carb_g:.0f} g")
    if not parts:
        return ["No insulin or carbs logged."]
    lines = [" · ".join(parts)]
    if days > 1:
        lines.append(f"Per day: {ins.auto_u / days:.1f} U auto-corrections · {ins.bolus_u / days:.1f} U boluses"
                     + (f" · {ins.carb_g / days:.0f} g carbs" if ins.carb_n else ""))
    return lines


# --- Daily ---

def daily(day: date, readings: list[Reading], prior7: Stats | None, treatments: list[dict], th: Thresholds,
          tz: ZoneInfo) -> Message:
    label = f"{day:%a} {short(day)}"
    start, end = day_bounds(day, tz)
    rs = [r for r in readings if start <= r.ts < end]
    s = summarize(rs, start, end, th)
    if not s.n:
        return no_readings(label)
    title = f"🩸 {label} · {pct(s.in_range)} in range"
    if prior7 is not None and prior7.n:
        title += f" (7-day avg {pct(prior7.in_range)})"
    eps = episodes(rs, th)
    blocks = by_block(rs, tz)
    when = []
    for name, _, _ in BLOCKS:
        if not blocks[name]:
            continue
        b = summarize(blocks[name], start, end, th)
        line = f"{name.capitalize()} {BLOCK_HOURS[name]} · avg {b.average:.0f} · {pct(b.in_range)} in range"
        for e in eps:
            if block_of(e.start, tz) == name:
                line += f" · {e.kind} {span(e, tz)} (" + ("lowest" if e.kind == "low" else "peak") + f" {e.extreme})"
        when.append(line)
    sections = [Section("⏰ When it happened", when, bullets=False)]
    lows = [f"{span(e, tz)} · {duration(e.minutes)} · lowest {e.extreme}" for e in eps if e.kind == "low"]
    highs = [f"{span(e, tz)} · {duration(e.minutes)} · peak {e.extreme}" for e in eps if e.kind == "high"]
    if lows:
        sections.append(Section("📉 Lows", lows, bullets=False))
    if highs:
        sections.append(Section("📈 Highs", highs, bullets=False))
    sections += [Section("📊 Scorecard", scorecard(s, th), bullets=False),
                 Section("💉 Insulin", insulin_lines(insulin(treatments)), bullets=False)]
    return Message(title, "info", sections)


# --- Weekly and monthly ---

def patterns(days: Days, th: Thresholds, tz: ZoneInfo, period: str) -> list[str]:
    """Repeats across days, per time-of-day block."""
    with_data = [(d, rs) for d, rs in days if rs]
    n = len(with_data)
    lows = {name: 0 for name, _, _ in BLOCKS}
    highs = {name: 0 for name, _, _ in BLOCKS}
    for d, rs in with_data:
        start, end = day_bounds(d, tz)
        eps = episodes([r for r in rs if start <= r.ts < end], th)
        for kind, counts in (("low", lows), ("high", highs)):
            for name in {block_of(e.start, tz) for e in eps if e.kind == kind}:
                counts[name] += 1
    out = []
    for name, _, _ in BLOCKS:
        unit = "nights" if name == "overnight" else "days"
        if lows[name] >= 2:
            out.append(f"Lows {where(name)} on {lows[name]} of {n} {unit}")
        if highs[name] >= 2 and highs[name] * 2 >= n:
            out.append(f"Highs {where(name)} on {highs[name]} of {n} {unit}")
    every = [r for _, rs in with_data for r in rs]
    if every:
        start, end = period_bounds(days[0][0], days[-1][0], tz)
        overall = summarize(every, start, end, th).in_range
        for name, rs in by_block(every, tz).items():
            if rs:
                b = summarize(rs, start, end, th).in_range
                if overall - b >= 15:
                    out.append(f"Time in range {where(name)} was {overall - b:.0f} points below the {period}'s "
                               f"({pct(b)} vs {pct(overall)})")
    return out or ["No repeating patterns."]


def _day_stats(d: date, rs: list[Reading], th: Thresholds, tz: ZoneInfo) -> Stats:
    return summarize(rs, *day_bounds(d, tz), th)


def _period(label: str, title: str, days: Days, prior: Stats | None, treatments: list[dict], th: Thresholds,
            tz: ZoneInfo, period: str, breakdown: Section, day_label) -> Message:
    every = [r for _, rs in days for r in rs]
    start, end = period_bounds(days[0][0], days[-1][0], tz)
    s = summarize(every, start, end, th)
    if not s.n:
        return no_readings(label)
    scored = [(d, _day_stats(d, rs, th, tz)) for d, rs in days if rs]
    best = max(scored, key=lambda x: x[1].in_range)
    worst = min(scored, key=lambda x: x[1].in_range)
    return Message(title.format(pct=pct(s.in_range)), "info", [
        Section("📊 Scorecard", scorecard(s, th, prior), bullets=False),
        breakdown,
        Section("🔁 Patterns", patterns(days, th, tz, period), bullets=False),
        Section("🏆 Best and worst", [f"Best {day_label(best[0])} ({pct(best[1].in_range)}) · "
                                     f"worst {day_label(worst[0])} ({pct(worst[1].in_range)})"], bullets=False),
        Section("💉 Insulin", insulin_lines(insulin(treatments), len(days)), bullets=False),
    ])


def weekly(first: date, days: Days, prior: Stats | None, treatments: list[dict], th: Thresholds,
           tz: ZoneInfo) -> Message:
    label = f"Week of {short(first)}"
    title = f"🩸 {label} · {{pct}} in range" + (f" (prior week {pct(prior.in_range)})" if prior and prior.n else "")
    lines = []
    for d, rs in days:
        if not rs:
            lines.append(f"{d:%a} · no readings")
            continue
        s = _day_stats(d, rs, th, tz)
        eps = episodes(rs, th)
        lows = sum(e.kind == "low" for e in eps)
        highs = sum(e.kind == "high" for e in eps)
        lines.append(f"{d:%a} · {pct(s.in_range)} · avg {s.average:.0f} · {plural(lows, 'low')} · "
                     f"{plural(highs, 'high')}")
    return _period(label, title, days, prior, treatments, th, tz, "week",
                   Section("📅 Each day", lines, bullets=False), lambda d: f"{d:%a}")


def monthly(month_first: date, days: Days, prior: Stats | None, treatments: list[dict], th: Thresholds,
            tz: ZoneInfo) -> Message:
    label = f"{month_first:%B}"
    before = (month_first - timedelta(days=1)).strftime("%B")
    title = f"🩸 {label} · {{pct}} in range" + (f" ({before} {pct(prior.in_range)})" if prior and prior.n else "")
    weeks: list[Days] = []
    for d, rs in days:
        if not weeks or d.weekday() == 0:
            weeks.append([])
        weeks[-1].append((d, rs))
    lines = []
    for week in weeks:
        rs = [r for _, day_rs in week for r in day_rs]
        name = f"{short(week[0][0])}–{short(week[-1][0])}"
        if rs:
            lines.append(f"{name} · {pct(summarize(rs, *period_bounds(week[0][0], week[-1][0], tz), th).in_range)}")
        else:
            lines.append(f"{name} · no readings")
    return _period(label, title, days, prior, treatments, th, tz, "month",
                   Section("📅 Week by week", lines, bullets=False), short)
