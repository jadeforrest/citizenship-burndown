#!/usr/bin/env python3
"""
When each citizenship cohort is likely to be processed.

    python3 burndown.py [COHORT]

reads the history flpt_watch.py records (flpt_history.csv) and prints, for
every settled cohort from 2025-01, when an oldest-first sweep (on top of a
steady age-blind trickle) reaches it, when it finishes with it, and when half
of those it leaves are processed, each with your chance of having been
processed by then. COHORT (default 2025-07) is then shown in detail: its
50/75/90% times with and without the sweep, and how close to oldest-first
the processing has been. Times are the month (YYYY-MM) they come to;
--durations shows how long from the latest period instead (1y 5m), and
--short prints only the estimates table (--json: as data). The report fits itself to the
terminal; set BURNDOWN_WIDTH to override the detected width.
"""

import argparse
import contextlib
import csv
import datetime
import json
import math
import os
import re
import shutil
import statistics
import sys
import textwrap
import tempfile
from pathlib import Path
from typing import NamedTuple


# The narrowest and widest terminal the report lays itself out for; wider
# terminals get this much and the tables don't need more.
MIN_WIDTH = 40
MAX_WIDTH = 117

# Tables use the whole terminal, but prose stops being readable long before
# that, so paragraphs wrap at the narrower of the two.
PROSE_WIDTH = 78


# Written by flpt_watch.py; DEFAULT_COHORT is the one shown in detail.
HISTORY_PATH = Path(__file__).with_name("flpt_history.csv")
DEFAULT_COHORT = "2025-07"


def month_key(text: str) -> str | None:
    """
    "2026-9", " 2026-09 " or "2026/09" as "2026-09"; None if it isn't a month.

    History periods and cohorts sort as strings, so a hand-edited "2026-9"
    left unpadded would sort after "2026-10" and silently reverse the series.
    """
    match = re.fullmatch(r"\s*(\d{4})[-/](\d{1,2})\s*", text or "")
    if not match or not 1 <= int(match.group(2)) <= 12:
        return None
    return f"{match.group(1)}-{int(match.group(2)):02d}"


def history_count(raw: str) -> float | None:
    """A people-ahead cell as a count: "9,700" -> 9700.0; None unless finite and >= 0."""
    try:
        count = float(raw.replace(",", ""))
    except ValueError:
        return None
    return count if math.isfinite(count) and count >= 0 else None


def load_cohorts(path: Path, rejected: list[int] | None = None
                 ) -> dict[str, list[tuple[str, float]]]:
    """
    Each cohort's (period, people ahead) series from the watcher's history,
    newest period first.

    A period recorded more than once (IRCC revising a month) keeps the row
    written last. Rows with a blank count (the feed had no figure) are
    skipped quietly; rows that look hand-mangled — a period or cohort that
    isn't a month, a count that isn't a finite number >= 0 — are skipped and
    their line numbers appended to `rejected`.
    """
    by_cohort: dict[str, dict[str, float]] = {}
    try:
        with path.open(newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                raw = (row.get("people_ahead") or "").strip()
                if not raw:
                    continue
                period = month_key(row.get("period"))
                cohort = month_key(row.get("cohort"))
                count = history_count(raw)
                if period and cohort and count is not None:
                    by_cohort.setdefault(cohort, {})[period] = count
                elif rejected is not None:
                    rejected.append(reader.line_num)
    except FileNotFoundError:
        return {}
    return {
        cohort: sorted(periods.items(), reverse=True)
        for cohort, periods in sorted(by_cohort.items())
    }


def month_index(period: str) -> int:
    """A YYYY-MM month as a count of months, so months subtract."""
    year, month = period.split("-")
    return int(year) * 12 + int(month) - 1


def month_label(index: int) -> str:
    """The inverse of month_index."""
    return f"{index // 12}-{index % 12 + 1:02d}"


class OwnCohort(NamedTuple):
    """A cohort's own still-waiting count beside its people-ahead count."""
    cohort: str
    waiting: dict[str, float]   # period -> applicants from this month still waiting
    ahead: dict[str, float]     # period -> people ahead of them


def own_cohort(cohorts: dict[str, list[tuple[str, float]]],
               cohort: str) -> OwnCohort:
    """
    The applicants from `cohort` itself still waiting, period by period.

    The next month's cohort counts everyone who applied before it, so its
    people-ahead minus this cohort's is this cohort's own pending files. Only
    periods where both cohorts have a figure are included.
    """
    ahead = dict(cohorts.get(cohort, []))
    after = dict(cohorts.get(month_label(month_index(cohort) + 1), []))
    waiting = {p: after[p] - count for p, count in ahead.items() if p in after}
    return OwnCohort(cohort, waiting, ahead)


def shrink_rate(start: float, end: float, months: int) -> float | None:
    """
    Average share cleared per month, compounded, going from `start` to `end`
    over `months`: 2,500 -> 2,200 over 9 months is 1.4% a month. Negative
    when the count grew; None when there's nothing to measure.
    """
    if start <= 0 or end < 0 or months <= 0:
        return None
    return 1 - (end / start) ** (1 / months)


# Trailing windows (in months) for the own-cohort rates, shown alongside the
# full span of the data. Published counts are rounded to the nearest 100, so a
# single month of a cohort a couple of thousand strong is mostly rounding.
OWN_WINDOWS = (3, 6)


# ANSI styling. Off unless main() finds a terminal that wants it, so anything
# capturing the output (tests, a pipe, a file) gets plain text. Layout is always
# measured on the plain text and painted afterwards, so colour never moves a
# column.
COLOR = False
STYLES = {
    "bold": "1", "dim": "2",
    "red": "31", "green": "32", "yellow": "33", "cyan": "36",
}


def color_enabled(stream=None, environ=None) -> bool:
    """
    Whether to emit ANSI styling: a TTY that isn't TERM=dumb.

    NO_COLOR (no-color.org) turns it off and FORCE_COLOR turns it on regardless
    of the stream, each only when set to something non-empty; NO_COLOR wins.
    """
    env = os.environ if environ is None else environ
    if env.get("NO_COLOR"):
        return False
    if env.get("FORCE_COLOR", "0") not in ("", "0"):
        return True
    if env.get("TERM") == "dumb":
        return False
    isatty = getattr(sys.stdout if stream is None else stream, "isatty", None)
    return bool(isatty and isatty())


def paint(text: str, *styles: str) -> str:
    """Wrap each line of `text` in the named STYLES, when COLOR is on."""
    if not COLOR or not styles:
        return text
    start = "\033[" + ";".join(STYLES[s] for s in styles) + "m"
    return "\n".join(f"{start}{line}\033[0m" if line else line
                     for line in text.split("\n"))


def output_width() -> int:
    """Terminal width to render into, clamped to what the report can use."""
    raw = os.environ.get("BURNDOWN_WIDTH", "").strip()
    cols = 0
    if raw:
        try:
            cols = int(raw)
        except ValueError:
            cols = 0
    else:
        cols = shutil.get_terminal_size((80, 24)).columns
    if cols <= 0:
        cols = 80
    return max(MIN_WIDTH, min(cols, MAX_WIDTH))


def wrap(text: str, width: int, indent: str = "", hanging: str | None = None) -> str:
    """Fill prose to the terminal, without splitting numbers or hyphenated words."""
    return textwrap.fill(
        text,
        width=min(width, PROSE_WIDTH),
        initial_indent=indent,
        subsequent_indent=indent if hanging is None else hanging,
        break_long_words=False,
        break_on_hyphens=False,
    )


def stat_line(label: str, value: str, width: int, indent: str = "",
              pad: int = 26, style: tuple[str, ...] = ("bold",)) -> str:
    """A 'Label:        value' row, tightened then wrapped if it won't fit."""
    head = f"{indent}{label + ':':<{pad}}"
    if len(head + value) <= width:
        return head + paint(value, *style)
    head = f"{indent}{label}: "
    if len(head + value.strip()) <= width:
        return head + paint(value.strip(), *style)
    return wrap(f"{label}: {value.strip()}", width, indent=indent,
                hanging=indent + "  ")


def fmt_pct(fraction: float) -> str:
    """Render a 0..1 probability as a percentage."""
    return f"{fraction * 100:.1f}%"


def rate_cell(rate: float | None) -> tuple[str, tuple[str, ...]]:
    """Text and tone for a shrink_rate() result."""
    if rate is None:
        return "n/a", ()
    if rate < 0:
        return "grew", ("yellow",)
    return fmt_pct(rate), ()


def processed_per_month(entered: list[float]) -> list[float]:
    """People cleared each month, oldest first, from counts given newest first."""
    chrono = list(reversed(entered))
    return [chrono[i] - chrono[i + 1] for i in range(len(chrono) - 1)]


# The "recent" pace averages this many of the latest months (fewer if that's
# all the data there is).
RECENT_MONTHS = 3


def recent_pace(processed: list[float]) -> tuple[float, int]:
    """Average throughput over the latest RECENT_MONTHS months, and how many."""
    n = min(RECENT_MONTHS, len(processed))
    return statistics.mean(processed[-n:]), n


# --summarize and --fifo cover every tracked cohort from this application month on.
SUMMARY_FROM = "2025-01"

# Widest a summary count or month cell gets; fmt_count / fmt_duration
# degrade to e-notation rather than grow past it.
SUMMARY_CELL = 7


def fmt_count(value: float) -> str:
    """A count with thousands separators, in at most SUMMARY_CELL characters."""
    text = f"{value:,.0f}"
    return text if len(text) <= SUMMARY_CELL else f"{value:.0e}"


def fmt_duration(months: float) -> str:
    """
    Whole months as years and months, in at most SUMMARY_CELL characters:
    "5m", "1y", "1y 5m", "<1m" under a month, "never" for inf. The inputs
    are too rough for tenths of a month to mean anything. Past "99y 11m"
    the months are dropped, and past what fits the years go to e-notation.
    """
    if months == float("inf"):
        return "never"
    if months < 1:
        return "<1m"
    years, rest = divmod(round(months), 12)
    if not years:
        return f"{rest}m"
    text = f"{years:,}y" + (f" {rest}m" if rest else "")
    if len(text) <= SUMMARY_CELL:
        return text
    text = f"{years:,}y"
    return text if len(text) <= SUMMARY_CELL else f"{years:.0e}y"


# The period --summarize and --fifo count their times from, so fmt_when()
# shows the month a time comes to; None (--durations, and code called
# directly) shows how long from now.
DATES_FROM: str | None = None


@contextlib.contextmanager
def dates_from(period: str | None):
    """Set DATES_FROM to `period` for the block, then put back what it was."""
    global DATES_FROM
    saved, DATES_FROM = DATES_FROM, period
    try:
        yield
    finally:
        DATES_FROM = saved


def fmt_when(months: float) -> str:
    """
    fmt_duration(), or with DATES_FROM set the YYYY-MM month that many
    (rounded) months after it: "2028-04". Past what fits in SUMMARY_CELL
    (the year 10000) it falls back to a duration, and inf is "never" either way.
    """
    if DATES_FROM is None or not math.isfinite(months):
        return fmt_duration(months)
    text = month_label(month_index(DATES_FROM) + round(max(months, 0.0)))
    return text if len(text) <= SUMMARY_CELL else fmt_duration(months)


def times_note(last: str) -> str:
    """How the estimate times read: a month, or (--durations) how long from `last`."""
    if DATES_FROM is None:
        return f"All times are how long from {last}, in years and months"
    return (f"All times are shown as the month (YYYY-MM) they come to, counted "
            f"from {last}")


def print_banner(title: str, width: int) -> None:
    """A report's title between two rules."""
    banner = paint("=" * min(width, 60), "cyan")
    print("\n" + banner)
    print(paint(title, "bold", "cyan"))
    print(banner)


# The bulge: a new cohort's own count first shows about 2,000, then swings up,
# sometimes 10-30x, and falls back before settling, within about 3-7 months so
# far (2026-03 went 2,300 -> 68,500 -> 7,400). --fifo only reads a cohort once
# its bulge has settled: BULGE_MONTHS steady months in a row, where a month is
# steady if the count rose by no more than BULGE_RISE (two counts rounded to
# the nearest 100 can differ by 200 on rounding alone) and fell by no more than
# BULGE_DROP (the sweep's fastest months took 2025-01 down 40%, but by then it
# had settled).
BULGE_MONTHS = 3
BULGE_RISE = 200
BULGE_DROP = 0.15

# Share of a cohort an oldest-first sweep leaves behind for later. Measured
# where the sweep has finished with a cohort (backtest.py's measured_passes):
# the early-2026 sweep left 2024-07 to 2024-12 at 10-25% each, 18% pooled
# (14-22% for the rounding alone; 2024-07..09 fell across the C-3 break, and
# 2024-10..12 alone give about 21%). It was 50% until 2026-11-27, read from
# 2024-12 and 2025-01 partway through their passes. backtest.py's 1-4 month
# horizons still prefer 50% (4.0% vs 4.6% from 2026-07; where the sweep
# reaches the cohort, 20% is about 8 points too optimistic): the slower sweep
# since (2025-01 on) clears the front more slowly. Watch it in that table.
STRAGGLERS = 0.2

# A cohort's size, for how much of it the sweep will take, is its largest own
# still-waiting count from this period on. IRCC moved to the C-3 process in
# December 2025 with a surge of applications, and the counts jump around until
# it settled (2025-11 reads 12,600-14,100 in 2026-01/02, about 2,500 after).
SIZE_FROM = "2026-03"

# The chances --fifo times: months until you're this likely to have been
# processed, after the months until the sweep arrives. Which of them come
# before the sweep finishes with your cohort depends on STRAGGLERS: at 50%
# that was about the 50%, at 20% it's about 80-90%.
ESTIMATE_ODDS = (0.50, 0.75, 0.90)

# The leftovers' rate is measured over the longest window of up to this many
# months (and at least RECENT_MONTHS) that opens after the sweep had passed
# them. The tail is one series of about 1,500 rounded to 100, so over 3 months
# a single rounding step swung it 2.0-4.1%.
LEFTOVER_MONTHS = 6

# A cohort counts as passed once the sweep has had nothing left to take from
# it for this many periods in a row, so one rounding step in its own count
# doesn't flip it between "now" and "passed".
PASSED_MONTHS = 2

# Furthest out months_to_chance() looks before calling it "never".
ESTIMATE_CAP = 1200.0


def latest_period(cohorts: dict[str, list[tuple[str, float]]]) -> str:
    """The newest period any cohort has a figure for."""
    return max(series[0][0] for series in cohorts.values() if series)


def steady(before: float, after: float) -> bool:
    """One month's change in an own count that's within the bulge bounds."""
    return (after - before <= BULGE_RISE
            and after >= before * (1 - BULGE_DROP))


def settled_from(waiting: dict[str, float]) -> str | None:
    """
    The first period of a cohort's first run of BULGE_MONTHS steady months
    in a row (consecutive periods, all with figures): where its bulge had
    settled. None if it hasn't yet. Once settled, a cohort stays settled.
    """
    for start in sorted(waiting):
        months = [month_label(month_index(start) + k)
                  for k in range(BULGE_MONTHS + 1)]
        if all(m in waiting for m in months) and all(
                steady(waiting[a], waiting[b]) for a, b in zip(months, months[1:])):
            return start
    return None


def settled_waiting(waiting: dict[str, float]) -> dict[str, float]:
    """A cohort's own counts from when its bulge settled; {} while it's bulging."""
    start = settled_from(waiting)
    if start is None:
        return {}
    return {p: n for p, n in waiting.items() if p >= start}


def settled_cohorts(cohorts: dict[str, list[tuple[str, float]]],
                    start: str = SUMMARY_FROM) -> list[str]:
    """
    The run of consecutive cohorts from the first one on or after `start`
    whose bulge has settled (settled_from), stopping at the first that
    hasn't: the ones --fifo reads.
    """
    present = [c for c, series in cohorts.items() if c >= start and series]
    if not present:
        return []
    names = []
    index = month_index(min(present))
    while settled_from(own_cohort(cohorts, month_label(index)).waiting):
        names.append(month_label(index))
        index += 1
    return names


def window_rate(series: dict[str, float], last: str, months: int) -> float | None:
    """shrink_rate() of `series` over the `months` ending at `last`, if both ends exist."""
    first = month_label(month_index(last) - months)
    if first in series and last in series:
        return shrink_rate(series[first], series[last], months)
    return None


class CohortRates(NamedTuple):
    """One --fifo table row: a cohort (or the tail before them) and its rates."""
    label: str
    waiting: float | None              # still waiting in the latest period
    rates: tuple[float | None, ...]    # window_rate() for each OWN_WINDOWS


def cohort_rates(cohorts: dict[str, list[tuple[str, float]]],
                 names: list[str], last: str) -> list[CohortRates]:
    """
    The table rows: everyone before the first of `names` ("earlier", read
    straight from its people-ahead count), then each cohort's own count.
    """
    tail = dict(cohorts[names[0]])
    rows = [CohortRates("earlier", tail.get(last),
                        tuple(window_rate(tail, last, n) for n in OWN_WINDOWS))]
    for name in names:
        waiting = settled_waiting(own_cohort(cohorts, name).waiting)
        rows.append(CohortRates(name, waiting.get(last),
                                tuple(window_rate(waiting, last, n)
                                      for n in OWN_WINDOWS)))
    return rows


def window_totals(series: list[dict[str, float]], last: str,
                  months: int) -> tuple[float, float] | None:
    """
    The summed counts at the start and end of the `months` ending at `last`,
    over the series with figures at both ends; None if none has.
    """
    first = month_label(month_index(last) - months)
    kept = [s for s in series if first in s and last in s]
    if not kept:
        return None
    return sum(s[first] for s in kept), sum(s[last] for s in kept)


# Cohorts just behind the sweep that trickle_rate() leaves out. Once the
# data shows the sweep in one (being_swept), position() puts it in the sweep
# and it leaves the trickle anyway; the skip covers the months before its
# fall is plain. With being_swept the skip changed little in 2026-11 (pace
# 171 without it, 184 with), and at earlier cutoffs it raised the trickle a
# little (2026-07: 2.0% -> 2.2%).
TRICKLE_SKIP = 1


def trickle_rate(cohorts: dict[str, list[tuple[str, float]]], names: list[str],
                 last: str, months: int = RECENT_MONTHS) -> float | None:
    """
    The background trickle: the compounded monthly clearance, over the
    `months` ending at `last`, of the settled cohorts the sweep hasn't
    reached yet (position().work > 0), pooled as a ratio of sums so the
    rounding to 100 in each count mostly averages out. The cohorts at the
    front are left out: they clear at the sweep's speed, not the trickle's.
    So are the first TRICKLE_SKIP behind them, unless that leaves nothing
    to measure, since the sweep may be into those already. Whether it is
    turns on STRAGGLERS: at 20% in 2026-11, 2025-02 (swept at 8% a month)
    counted as trickle, which put the trickle at 1.7% instead of 1.4% and
    took its clearance out of sweep_pace (171 -> 87 a month). The cohorts
    the trickle is measured on add nothing to the pace, by construction, so
    which group a front cohort lands in is all that moves it; the pace's
    month-to-month swings (32-184 a month over 2026-08..11) are the front
    cohorts' own clearance, not the trickle.
    """
    behind = [settled_waiting(own_cohort(cohorts, name).waiting) for name in names
              if (pos := position(cohorts, name, last)) and pos.work > 0]
    totals = (window_totals(behind[TRICKLE_SKIP:], last, months)
              or window_totals(behind, last, months))
    return None if totals is None else shrink_rate(*totals, months)


def passed_by(cohorts: dict[str, list[tuple[str, float]]], name: str,
              period: str) -> bool:
    """
    Whether the sweep had finished with `name` by `period`: only leftovers
    left in it, there and in the PASSED_MONTHS - 1 periods before (a period
    without its figure doesn't count against it).
    """
    for k in range(PASSED_MONTHS):
        pos = position(cohorts, name, month_label(month_index(period) - k))
        if pos is None and k > 0:
            continue
        if pos is None or pos.work > 0 or pos.take > 0:
            return False
    return True


def tail_passed(cohorts: dict[str, list[tuple[str, float]]], names: list[str],
                period: str) -> bool:
    """
    Whether the sweep had left the tail before `names[0]` by `period`: it had
    started on `names[0]`, whose own count was more than rounding
    (BULGE_RISE) below its size. Until then the tail is what it's sweeping
    (the early-2026 sweep took it from 5,800 to about 1,500).
    """
    own = own_cohort(cohorts, names[0]).waiting
    size = cohort_size(own)
    return size is not None and period in own and size - own[period] >= BULGE_RISE


def window_groups(cohorts: dict[str, list[tuple[str, float]]], names: list[str],
                  first: str) -> tuple[list[dict[str, float]], list[dict[str, float]]]:
    """
    The series a window opening at `first` splits into: the leftovers the
    sweep had passed by then (the tail once tail_passed, and any passed_by
    cohort), and everyone else (the tail until then, and every other
    settled cohort's own counts).
    """
    tail = dict(cohorts[names[0]])
    left, rest = ([tail], []) if tail_passed(cohorts, names, first) else ([], [tail])
    for name in names:
        group = left if passed_by(cohorts, name, first) else rest
        group.append(settled_waiting(own_cohort(cohorts, name).waiting))
    return left, rest


def leftover_months(cohorts: dict[str, list[tuple[str, float]]], names: list[str],
                    last: str) -> int | None:
    """
    The window leftover_rate() measures over at `last`: the longest from
    LEFTOVER_MONTHS down to RECENT_MONTHS that opens with leftovers the
    sweep had already passed, with figures at both ends. None if none does.
    """
    for months in range(LEFTOVER_MONTHS, RECENT_MONTHS - 1, -1):
        first = month_label(month_index(last) - months)
        if window_totals(window_groups(cohorts, names, first)[0], last, months):
            return months
    return None


def leftover_rate(cohorts: dict[str, list[tuple[str, float]]], names: list[str],
                  last: str, months: int | None = None) -> float | None:
    """
    How fast the leftovers clear: the compounded monthly clearance, over the
    `months` ending at `last` (default leftover_months()), of the leftovers
    the sweep had passed when the window opened (window_groups), pooled as a
    ratio of sums like trickle_rate(). None if it hadn't passed anyone
    measurable then.
    """
    months = leftover_months(cohorts, names, last) if months is None else months
    if months is None:
        return None
    first = month_label(month_index(last) - months)
    totals = window_totals(window_groups(cohorts, names, first)[0], last, months)
    return None if totals is None else shrink_rate(*totals, months)


def sweep_pace(cohorts: dict[str, list[tuple[str, float]]], names: list[str],
               last: str, background: float,
               months: int = RECENT_MONTHS) -> float | None:
    """
    The sweep's files a month over the `months` ending at `last`: the
    clearance of everyone it hadn't passed when the window opened
    (window_groups, with figures at both ends), less what a `background`
    trickle would have taken of them. The leftovers it had passed clear at
    their own leftover_rate(), so their clearance isn't the sweep's:
    counting it here as well would spend it twice. One pace for every
    cohort, since there is one sweep. None without figures.
    """
    first = month_label(month_index(last) - months)
    totals = window_totals(window_groups(cohorts, names, first)[1], last, months)
    if totals is None:
        return None
    start, end = totals
    trickle = start * (1 - (1 - min(max(background, 0.0), 1.0)) ** months)
    return (start - end - trickle) / months


class OrderScore(NamedTuple):
    """Who cleared over a window: the people ahead of a cohort, or it and newer."""
    months: int
    ahead_start: float
    ahead_cleared: float
    newer_start: float
    newer_cleared: float
    newest: str = ""    # the newest cohort compared, if not just the target

    def observed(self) -> float | None:
        """Share of the clearance that came from the people ahead."""
        total = self.ahead_cleared + self.newer_cleared
        return self.ahead_cleared / total if total > 0 else None

    def random(self) -> float:
        """That share if every file were equally likely: their share of the files."""
        return self.ahead_start / (self.ahead_start + self.newer_start)

    def score(self) -> float | None:
        """0 for random order, 1 for strict oldest-first (all of it from ahead)."""
        seen = self.observed()
        if seen is None or self.random() >= 1:
            return None
        return (seen - self.random()) / (1 - self.random())


def compared(cohorts: dict[str, list[tuple[str, float]]], newer: list[str],
             first: str) -> list[tuple[str, dict[str, float]]]:
    """
    (cohort, settled own counts) for each of `newer` that had settled by
    `first`.
    """
    settled = [settled_waiting(own_cohort(cohorts, c).waiting) for c in newer]
    return [(c, w) for c, w in zip(newer, settled) if first in w]


def order_score(cohorts: dict[str, list[tuple[str, float]]], target: str,
                newer: list[str], last: str, months: int) -> OrderScore | None:
    """
    Clearance over the `months` ending at `last` among the people ahead of
    `target` and among `newer` (the settled cohorts after it; the target
    itself is in neither, so a cohort at the front of a sweep doesn't count
    against its own score). Each cohort's own counts are read from when its
    bulge settled (settled_waiting), so a newer cohort that was still
    bulging when the window opened is left out. None unless the people ahead
    and every cohort compared have figures at both ends, and at least one
    newer cohort is compared.
    """
    first = month_label(month_index(last) - months)
    kept = compared(cohorts, newer, first)
    series = [dict(cohorts.get(target, []))] + [w for _, w in kept]
    if not kept or any(first not in s or last not in s for s in series):
        return None
    ahead, *own = series
    newer_start = sum(s[first] for s in own)
    if ahead[first] + newer_start <= 0:
        return None
    return OrderScore(months, ahead[first], ahead[first] - ahead[last],
                      newer_start, newer_start - sum(s[last] for s in own),
                      kept[-1][0])


def describe_score(score: float | None) -> str:
    """Plain words for an OrderScore.score()."""
    if score is None:
        return "nothing cleared"
    if score >= 0.75:
        return "close to oldest-first"
    if score >= 0.25:
        return "between random and oldest-first"
    if score > -0.25:
        return "close to random"
    return "newer files first"


class Position(NamedTuple):
    """Where a cohort stands for the sweep."""
    work: float      # files the sweep still has to clear ahead of it
    waiting: float   # its own applicants still waiting
    take: float      # how many of those the sweep will clear before moving on


def cohort_size(waiting: dict[str, float]) -> float | None:
    """
    A cohort's size: its largest own still-waiting count from SIZE_FROM, or
    from when its bulge settled if that's later. None while it's bulging, or
    with no count from then on.
    """
    settled = settled_from(waiting)
    if settled is None:
        return None
    return max((n for period, n in waiting.items()
                if period >= max(SIZE_FROM, settled)), default=None)


def sweep_left(waiting: dict[str, float], last: str,
               share: float | None = None, behind: bool = False,
               level: float | None = None) -> float:
    """
    How much of a cohort the sweep has still to clear in `last`. If it's
    working through the cohort now: what's waiting above `level`, the
    leftovers it leaves behind (sweep_level(); `share` of its size without
    one), 0 once it's down to that. If it's `behind` (unswept work ahead of
    it): all but `share` (default STRAGGLERS) of whoever is still waiting
    when the sweep gets there, and since the trickle thins the cohort and
    its take alike, that's (1 - share) of what's waiting now. 0 without the
    figures to tell.
    """
    size = cohort_size(waiting)
    if size is None or last not in waiting:
        return 0.0
    share = STRAGGLERS if share is None else share
    if behind:
        return max((1 - share) * waiting[last], 0.0)
    return max(waiting[last] - (share * size if level is None else level), 0.0)


def counted_from(waiting: dict[str, float]) -> str | None:
    """The first period cohort_size() reads: SIZE_FROM or settled_from(), if later."""
    settled = settled_from(waiting)
    return None if settled is None else max(SIZE_FROM, settled)


def first_down_to(waiting: dict[str, float], level: float | None,
                  last: str) -> str | None:
    """The first counted period up to `last` with the count at or below `level`."""
    start = counted_from(waiting)
    if start is None or level is None:
        return None
    return next((p for p in sorted(waiting)
                 if start <= p <= last and waiting[p] <= level), None)


def sweep_level(waiting: dict[str, float], ahead: dict[str, float] | None,
                ahead_level: float | None, last: str, share: float) -> float | None:
    """
    The count the sweep leaves a cohort at: `share` of whoever was waiting
    when it got there, the same rule sweep_left() applies to a cohort behind
    it. It got there once the cohort `ahead` was first down to its own
    `ahead_level` by `last`, so this is `share` of the cohort's count the
    period before. With no cohort ahead (the first), or no count then, it's
    `share` of its size. None if the sweep hasn't left the cohort ahead.
    """
    if ahead is not None:
        reached = first_down_to(ahead, ahead_level, last)
        if reached is None:
            return None
        before = month_label(month_index(reached) - 1)
        start = counted_from(waiting)
        if start and before >= start and before in waiting:
            return share * waiting[before]
    size = cohort_size(waiting)
    return None if size is None else share * size


# A cohort right behind the sweep counts as in it too once its own count has
# fallen by more than this share (and more than two rounding steps) over the
# last RECENT_MONTHS: far beyond the trickle (1-2% a month). Then the sweep
# is in two cohorts at once, as the slow sweep since early 2026 has been: in
# 2026-11, 2025-02 (1,300 -> 1,000) while 2025-01 still had some to take.
# Added 2026-11-27; it fires at no earlier cutoff, so the backtest can't
# score it yet.
SWEPT_DROP = 0.15


def being_swept(waiting: dict[str, float], last: str) -> bool:
    """Whether a cohort's own count shows the sweep in it by `last`."""
    first = month_label(month_index(last) - RECENT_MONTHS)
    if first not in waiting or last not in waiting:
        return False
    drop = waiting[first] - waiting[last]
    return drop > BULGE_RISE and drop > SWEPT_DROP * waiting[first]


def position(cohorts: dict[str, list[tuple[str, float]]], target: str,
             last: str, share: float | None = None) -> Position | None:
    """
    `target`'s Position in `last`, None without its own count then. The work
    ahead is sweep_left() of each cohort from SUMMARY_FROM up to `target`,
    each one `behind` once there's work ahead of it, unless it and every
    cohort between it and the sweep are being_swept(): then the sweep is in
    it, with no work ahead (though the cohorts behind it still wait for
    what the sweep has left in each). Everyone before
    SUMMARY_FROM is a straggler the early-2026 sweep passed, and so is
    `target` itself if it's before SUMMARY_FROM.
    """
    own = own_cohort(cohorts, target).waiting
    if last not in own:
        return None
    first = max(month_index(SUMMARY_FROM), month_index(min(cohorts)))
    portion = STRAGGLERS if share is None else share
    work, take = 0.0, 0.0
    ahead, level = None, None
    front = True    # the sweep is in every cohort so far
    for i in range(first, month_index(target) + 1):
        waiting = own if i == month_index(target) else own_cohort(
            cohorts, month_label(i)).waiting
        front = front and (work == 0 or being_swept(waiting, last))
        level = sweep_level(waiting, ahead, level, last, portion)
        left = sweep_left(waiting, last, share, not front, level)
        if i == month_index(target):
            take = left
        else:
            work += left
        ahead = waiting
    return Position(0.0 if front else work, own[last], take)


def arrival(background: float, pos: Position, pace: float) -> float:
    """
    Months until the sweep reaches the cohort: 0 with nothing ahead, inf
    with no sweep. The trickle keeps thinning the work ahead while the sweep
    clears `pace` a month, so with a monthly log-rate L the work runs out at
    ln(1 + work * L / pace) / L rather than work / pace.
    """
    work = max(pos.work, 0.0)
    if work <= 0 or background >= 1:
        return 0.0
    if pace <= 0:
        return float("inf")
    rate = -math.log1p(-max(background, 0.0))
    return math.log1p(work * rate / pace) / rate if rate > 0 else work / pace


def unit(rate: float) -> float:
    """A monthly rate held to 0..1."""
    return min(max(rate, 0.0), 1.0)


def sweep_chance(months: float, background: float, pos: Position,
                 pace: float, leftover: float | None = None) -> float:
    """
    Your chance of having been processed `months` from now, under a sweep plus
    background model. Every month a share `background` of every cohort clears
    whatever its age. Meanwhile an oldest-first sweep clears `pace` files a
    month: first the `pos.work` ahead of your cohort (arrival()), then
    `pos.take` / `pos.waiting` of whoever in your cohort the trickle has left
    by then, and moves on. Whoever it leaves (all of a cohort it has passed)
    clears at `leftover` a month from then on (the background if None, and
    never slower). Files within a month are taken in random order.
    """
    base = unit(background)
    rest = max(unit(base if leftover is None else leftover), base)
    cap = unit(max(pos.take, 0.0) / pos.waiting) if pos.waiting > 0 else 0.0
    if pos.waiting > 0 and cap <= 0 and pos.work <= 0:
        return 1 - (1 - rest) ** months
    arrive = arrival(base, pos, pace) if pace > 0 and pos.waiting > 0 else months
    there = pos.waiting * (1 - base) ** arrive
    if months <= arrive or there <= 0:
        return 1 - (1 - base) ** months
    done = arrive + cap * there / pace
    if months <= done:
        return 1 - (1 - base) ** months * (1 - (months - arrive) * pace / there)
    return 1 - (1 - base) ** done * (1 - cap) * (1 - rest) ** (months - done)


def months_to_chance(chance: float, background: float, pos: Position,
                     pace: float, leftover: float | None = None) -> float:
    """Months until sweep_chance() reaches `chance`; inf past ESTIMATE_CAP."""
    def reached(m: float) -> bool:
        return sweep_chance(m, background, pos, pace, leftover) >= chance
    if not reached(ESTIMATE_CAP):
        return float("inf")
    lo, hi = 0.0, ESTIMATE_CAP
    for _ in range(60):     # sweep_chance only rises with time, so bisect
        mid = (lo + hi) / 2
        lo, hi = (lo, mid) if reached(mid) else (mid, hi)
    return hi


def fifo_paces(cohorts: dict[str, list[tuple[str, float]]], names: list[str],
               last: str, background: float) -> list[tuple[str, float | None]]:
    """
    The --fifo estimate rows: (label, sweep pace); None for no sweep at all,
    the only row when there's no RECENT_MONTHS window to measure a pace in.
    The sweep row is sweep_pace() over the RECENT_MONTHS ending at `last`.
    """
    recent = sweep_pace(cohorts, names, last, background)
    if recent is None:
        return [("no sweep", None)]
    return [("no sweep", None), (f"sweep, recent {RECENT_MONTHS} mo", recent)]


def print_fifo_table(rows: list[CohortRates], target: str, width: int) -> None:
    """Each settled cohort's own monthly clearance over the OWN_WINDOWS."""
    heads = [f"last {n} mo" for n in OWN_WINDOWS]
    if 2 + 7 + 2 + 7 + sum(2 + len(h) for h in heads) > width:
        heads = [f"{n} mo" for n in OWN_WINDOWS]
    print(paint(f"  {'cohort':<7}  {'waiting':>7}"
                + "".join(f"  {h}" for h in heads), "dim"))
    for row in rows:
        emph = ("bold",) if row.label == target else ()
        waiting = "n/a" if row.waiting is None else fmt_count(row.waiting)
        cells = ""
        for head, rate in zip(heads, row.rates):
            text, tone = rate_cell(rate)
            cells += "  " + paint(f"{text:>{len(head)}}", *emph, *tone)
        print(paint(f"  {row.label:<7}  {waiting:>7}", *emph) + cells)


def print_order(scores: list[OrderScore], target: str, newer: list[str],
                width: int) -> None:
    """The oldest-first score for each window, with the shares behind it."""
    if not newer:
        print(wrap(f"No settled cohort is newer than {target}, so there's "
                   "nothing behind it to compare with.",
                   width, indent="  ", hanging="  "))
        return
    span = newer[0] if len(newer) == 1 else f"{newer[0]} to {newer[-1]}"
    print(wrap(f"Of the files cleared, the share that were ahead of {target}, "
               f"against those behind it from {span}. Strict oldest-first "
               "would make it 100%; random order would match their share of "
               "the files.", width, indent="  ", hanging="  "))
    for s in scores:
        seen, score = s.observed(), s.score()
        seen_t = "n/a" if seen is None else f"{seen * 100:.0f}%"
        score_t = "n/a" if score is None else f"{score:.2f}"
        line_span = (newer[0] if s.newest in ("", newer[0])
                     else f"{newer[0]} to {s.newest}")
        print(wrap(f"Last {s.months} months: {fmt_count(s.ahead_cleared)} "
                   f"ahead and {fmt_count(s.newer_cleared)} from {line_span} "
                   f"cleared, {seen_t} ahead against {s.random() * 100:.0f}% "
                   f"at random. Score {score_t} (0 random, 1 oldest-first): "
                   f"{describe_score(score)}.",
                   width, indent="    ", hanging="      "))


def odds_heads(odds: tuple[float, ...]) -> tuple[str, ...]:
    """Estimate column headings: arrives, then each chance."""
    return ("arrives",) + tuple(f"{q:.0%}" for q in odds)


ESTIMATE_HEADS = odds_heads(ESTIMATE_ODDS)


def estimate_cells(background: float, pos: Position, pace: float | None,
                   leftover: float | None = None,
                   passed: bool | None = None) -> list[str]:
    """
    One estimate row as text: when the sweep arrives (arrival_text), then
    whole months to each of ESTIMATE_ODDS.
    """
    return [arrival_text(background, pos, pace, passed)] + [
        fmt_when(months_to_chance(q, background, pos, pace or 0.0,
                                          leftover))
        for q in ESTIMATE_ODDS]


def fmt_share(fraction: float) -> str:
    """A 0..1 chance in whole percent: "61%"."""
    return f"{100 * fraction:.0f}%"


class Split(NamedTuple):
    """A cohort's two outcomes: the sweep (or trickle) gets you, or you're left."""
    ends: float     # months until the sweep finishes with the cohort (0 if it has)
    done: float     # chance of having been processed by then
    half: float     # months until half of those it leaves have been processed


class Phases(NamedTuple):
    """When the sweep is in a cohort, as months from now (inf: never)."""
    arrive: float    # it reaches the cohort
    ends: float      # it has finished with it
    cap: float       # the share of whoever is there when it arrives it takes
    there: float     # how many are there then


def sweep_phases(background: float, pos: Position, pace: float) -> Phases:
    """
    sweep_chance()'s phases for `pos`: a cohort the sweep has finished with
    ends now; without a sweep (or anyone waiting) it never arrives.
    """
    base = unit(background)
    if pos.work <= 0 and pos.take <= 0:
        return Phases(0.0, 0.0, 0.0, 0.0)
    if pace <= 0 or pos.waiting <= 0:
        return Phases(math.inf, math.inf, 0.0, 0.0)
    arrive = arrival(base, pos, pace)
    there = pos.waiting * (1 - base) ** arrive
    cap = unit(max(pos.take, 0.0) / pos.waiting)
    return Phases(arrive, arrive + cap * there / pace, cap, there)


def sweep_split(background: float, pos: Position, pace: float,
                leftover: float | None = None) -> Split:
    """
    sweep_chance() split at the sweep's end: when that is, how likely you
    are to have been processed by then (by the trickle or the sweep), and
    when half of whoever it leaves are processed, at `leftover` (the
    background if None, never slower). A cohort the sweep has finished with
    ends now, with no chance yet; without a sweep it never ends.
    """
    rest = max(unit(background if leftover is None else leftover), unit(background))
    ends = sweep_phases(background, pos, pace).ends
    if not math.isfinite(ends):
        return Split(float("inf"), 0.0, float("inf"))
    # At `ends` itself the leftover rate hasn't started: any value is the same.
    done = sweep_chance(ends, background, pos, pace, leftover)   # pragma: no mutate
    if rest >= 1:
        return Split(ends, done, ends)
    return Split(ends, done, ends + (math.log(0.5) / math.log1p(-rest)
                                     if rest > 0 else float("inf")))


SPLIT_HEADS = ("arrives", "sweep ends", "leftovers half")


class Odds(NamedTuple):
    """A SPLIT_HEADS time, and your chance of having been processed by it."""
    when: str       # fmt_when(), or a word: now, passed, -, never
    chance: str     # fmt_share(), "" where there's no time to read it at


def split_cells(rates: Rates, pos: Position,
                passed: bool | None = None) -> list[Odds]:
    """
    One cohort's SPLIT_HEADS at `rates`, each with sweep_chance() by then:
    when the sweep arrives, when it finishes with the cohort (sweep_split()),
    and when half of whoever it leaves have been processed. Where the
    arrival is a word (now, passed, -, never) it has no chance; a cohort the
    sweep has passed keeps only its leftovers' time.
    """
    word = arrival_text(rates.background, pos, rates.pace, passed)
    if word in ("-", "never"):
        return [Odds(word, ""), Odds(word, ""), Odds("-", "")]
    pace = rates.pace or 0.0
    split = sweep_split(rates.background, pos, pace, rates.leftover)
    def odds(months: float, chance: float | None = None) -> Odds:
        if not math.isfinite(months):
            return Odds(fmt_when(months), "")
        if chance is None:
            chance = sweep_chance(months, rates.background, pos, pace, rates.leftover)
        return Odds(fmt_when(months), fmt_share(chance))
    half = odds(split.half)
    if word == "passed":
        return [Odds(word, ""), Odds("-", ""), half]
    arrive = Odds(word, "") if word == "now" else odds(arrival_months(rates, pos))
    return [arrive, odds(split.ends, split.done), half]


def odds_text(odds: Odds) -> str:
    """An Odds as one table cell: "2028-04  22%", or the time alone."""
    return f"{odds.when}  {odds.chance:>3}" if odds.chance else odds.when


def arrival_months(rates: Rates, pos: Position) -> float:
    """arrival() at `rates`' pace; inf with no sweep."""
    if rates.pace is None or rates.pace <= 0:
        return float("inf")
    return arrival(rates.background, pos, rates.pace)


def arrival_text(background: float, pos: Position, pace: float | None,
                 passed: bool | None = None) -> str:
    """
    Months until the sweep reaches the cohort: "-" for no sweep, "now" if
    it's working through the cohort, "passed" if it has finished with it
    (`passed`, from passed_by(); without it, nothing left to take now),
    "never" if it isn't moving.
    """
    if pace is None:
        return "-"
    if (pos.work <= 0 and pos.take <= 0) if passed is None else passed:
        return "passed"
    if pace <= 0:
        return "never"
    if pos.work <= 0:
        return "now"
    return fmt_when(arrival(background, pos, pace))


def pace_text(pace: float | None) -> str:
    """A sweep pace for an estimate row: "-" for no sweep, never below 0."""
    return "-" if pace is None else fmt_count(max(pace, 0))


def estimate_widths(rows: list[list[str]], heads: tuple[str, ...]) -> list[int]:
    """Each estimate column as wide as its heading or its widest cell."""
    return [max(len(h), *(len(r[i]) for r in rows)) for i, h in enumerate(heads)]


def estimate_group(cells: list[str], widths: list[int]) -> str:
    """Estimate cells right-aligned to `widths`, any that never clear in red."""
    return "  ".join(paint(f"{t:>{w}}", *(("red",) if "never" in t else ()))
                     for t, w in zip(cells, widths))


def print_estimates(paces: list[tuple[str, float | None]], background: float,
                    pos: Position, width: int,
                    leftover: float | None = None,
                    passed: bool | None = None) -> None:
    """
    Months until your chance reaches ESTIMATE_ODDS, one row per pace. When
    a row doesn't fit on one line, its label and pace go on a line above.
    """
    rows = [(label, pace_text(pace),
             estimate_cells(background, pos, pace, leftover, passed))
            for label, pace in paces]
    label_w = max(len(label) for label, _, _ in rows)
    widths = estimate_widths([cells for *_, cells in rows], ESTIMATE_HEADS)
    heads = "".join(f"  {h:>{w}}" for h, w in zip(ESTIMATE_HEADS, widths))
    if 2 + label_w + 2 + SUMMARY_CELL + len(heads) > width:
        print(paint(f"  {heads}", "dim"))
        for label, pace_t, cells in rows:
            print(f"  {label}" + ("" if pace_t == "-" else f", {pace_t} a month")
                  + f"\n    {estimate_group(cells, widths)}")
        return
    print(paint(f"  {'':{label_w}}  {'pace/mo':>{SUMMARY_CELL}}{heads}", "dim"))
    for label, pace_t, cells in rows:
        print(f"  {label:<{label_w}}  {pace_t:>{SUMMARY_CELL}}  "
              f"{estimate_group(cells, widths)}")


def fifo_start(cohorts: dict[str, list[tuple[str, float]]], title: str,
               width: int) -> list[str]:
    """The banner, then the settled cohorts, or a note and [] if there are none."""
    print_banner(title, width)
    return settled_or_note(cohorts, width)


def settled_or_note(cohorts: dict[str, list[tuple[str, float]]],
                    width: int) -> list[str]:
    """The settled cohorts, or a note and [] if there are none."""
    names = settled_cohorts(cohorts)
    if not names:
        print(wrap(f"No cohort from {SUMMARY_FROM} on in {HISTORY_PATH.name} "
                   "has settled after its bulge yet.", width))
    return names


def unsettled_note(names: list[str]) -> str:
    """Why the cohorts after the last settled one are left out."""
    return (f"Cohorts newer than {names[-1]} are left out because of the "
            "bulge: a new cohort's count swings up, sometimes many times over, "
            "then falls back over its first few months. A cohort is used once "
            f"it has held steady for {BULGE_MONTHS} months (no rise beyond "
            f"rounding, no fall over {BULGE_DROP:.0%}).")


def fifo_background(cohorts: dict[str, list[tuple[str, float]]], names: list[str],
                    last: str) -> tuple[float | None, float]:
    """
    The trickle_rate() at `last`, and the background the model uses from it:
    a growing set of cohorts clears nothing.
    """
    trickle = trickle_rate(cohorts, names, last)
    return trickle, 0.0 if trickle is None else max(trickle, 0.0)


class Rates(NamedTuple):
    """The model's inputs, measured over one window."""
    background: float      # the trickle, never below 0
    leftover: float        # how fast the leftovers clear, never below the trickle
    pace: float | None     # the sweep's files a month; None with no window
    leftover_months: int | None = None   # leftover's window; None: the trickle's


def model_rates(cohorts: dict[str, list[tuple[str, float]]], names: list[str],
                end: str) -> Rates:
    """The trickle, leftover rate and sweep pace over the windows ending at `end`."""
    _, background = fifo_background(cohorts, names, end)
    months = leftover_months(cohorts, names, end)
    leftover = None if months is None else leftover_rate(cohorts, names, end, months)
    return Rates(background, max(leftover or 0.0, background),
                 sweep_pace(cohorts, names, end, background), months)


def half_life_months(rate: float) -> float:
    """Months until half of a group clearing at `rate` (> 0) a month is left."""
    return math.log(0.5) / math.log1p(-min(rate, 0.999))


def half_life(rate: float) -> str:
    """half_life_months() as text: "19 months"."""
    return f"{half_life_months(rate):.0f} months"


def bullets(items: list[str], width: int) -> str:
    """`items` as a list, one "- " bullet each, wrapped with a hanging indent."""
    return "\n".join(wrap(f"- {item}", width, hanging="  ") for item in items)


def estimate_items(odds: tuple[float, ...]) -> list[str]:
    """What the estimate columns mean, for the chances shown: one item each."""
    shown = [f"{q:.0%}" for q in odds]
    listed = ", ".join(shown[:-1]) + f" and {shown[-1]}" if len(shown) > 1 else shown[0]
    return [f"{listed}: months until your chance of having been processed "
            "reaches that. The estimates table gives your chance by the time "
            "the sweep finishes with your cohort; any of these times later than "
            "that is set by the leftover rate, not your place in the queue."]


def leftover_prose(background: float, leftover: float, first: str,
                   months: int | None = None) -> str:
    """How fast the leftovers clear, and so how long they wait."""
    if leftover <= 0:
        return ("With no trickle and nothing it has passed clearing, its "
                "leftovers never clear.")
    if leftover <= background:
        rate = ("Leftovers the sweep has passed clear at the trickle (they "
                "haven't lately cleared faster)")
    else:
        rate = (f"Leftovers clear at {fmt_pct(leftover)} a month (pooled over "
                f"the last {months or RECENT_MONTHS} months: everyone before "
                f"{first}, plus any cohort the sweep had passed when the window "
                "opened)")
    return (f"{rate}: half are still waiting after {half_life(leftover)}. So "
            "once the sweep has passed you, this rate, not your place in the "
            "queue, sets how long you wait.")


def sweep_items(rates: Rates, pace_words: str, first: str) -> list[str]:
    """How the estimate model works, one item per part, for both reports."""
    return [f"A trickle clears {fmt_pct(rates.background)} of every cohort a "
            "month, old or new: the pooled rate over the last "
            f"{RECENT_MONTHS} months of the cohorts the sweep hasn't reached"
            + (", less the one next in line, which it may already be into."
               if TRICKLE_SKIP else "."),
            f"An oldest-first sweep clears {pace_words} on top of the trickle. "
            "It works through one cohort at a time until "
            f"{STRAGGLERS:.0%} of those waiting when it got there are left, "
            "then moves on. Within a cohort, who it takes is random.",
            f"For the cohort it's in now, that {STRAGGLERS:.0%} is of its count "
            "the month before the cohort ahead got down to its leftovers "
            f"({first}, the first cohort counted: of its largest count "
            f"since {SIZE_FROM}, after the C-3 change). A cohort counts as "
            f"passed after {PASSED_MONTHS} months in a row with nothing left "
            "for the sweep to take.",
            "The trickle thins the files ahead too, so the sweep arrives "
            "sooner than its pace alone suggests.",
            leftover_prose(rates.background, rates.leftover, first,
                           rates.leftover_months)]


BACKTEST_NOTE = ("The backtest only checks 1-6 months ahead, and the sweep "
                 "reaches few cohorts that soon, so arrival times and "
                 "everything after them are extrapolation.")


def print_fifo(cohorts: dict[str, list[tuple[str, float]]], width: int,
               target: str = DEFAULT_COHORT) -> None:
    """
    The report: every settled cohort's estimates, then `target`'s in detail,
    then how close to oldest-first processing is, then how the model works.
    """
    names = fifo_start(cohorts, "WHEN EACH COHORT IS PROCESSED", width)
    if not names:
        return
    last = latest_period(cohorts)
    rates = model_rates(cohorts, names, last)
    print_every_cohort(cohorts, names, last, rates, width, target)
    known = target in cohorts and last in own_cohort(cohorts, target).waiting
    if known:
        print_target(cohorts, names, last, rates, target, width)
    else:
        print()
        print(wrap(f"No {target} own-cohort figure for {last}, so there's no "
                   "order score or estimate for it.", width))
    print_order_section(cohorts, names, last, rates, target if known else None,
                        width)
    print("\n" + paint("How the model works", "bold", "cyan"))
    pace_words = ("files at a pace too new to measure" if rates.pace is None else
                  f"{fmt_count(max(rates.pace, 0))} files a month (last "
                  f"{RECENT_MONTHS} months)")
    print(bullets(sweep_items(rates, pace_words, names[0])
                  + [unsettled_note(names), BACKTEST_NOTE], width))
    print(paint("=" * width, "cyan") + "\n")


def print_target(cohorts: dict[str, list[tuple[str, float]]], names: list[str],
                 last: str, rates: Rates, target: str, width: int) -> None:
    """When `target` is likely to be processed: 50/75/90% with and without the sweep."""
    pos = position(cohorts, target, last)
    ahead = dict(cohorts[target])[last]
    print("\n" + paint(f"When will {target} be processed?", "bold", "cyan"))
    print(bullets(estimate_items(ESTIMATE_ODDS), width))
    print()
    print(wrap(f"Of the {fmt_count(ahead)} ahead, "
               f"{fmt_count(pos.work)} are still to be swept, then the sweep "
               f"takes {fmt_count(pos.take)} of its {fmt_count(pos.waiting)} "
               "(fewer by then, as the trickle thins both). The rows: no sweep "
               f"is the trickle alone, recent the latest {RECENT_MONTHS}-month "
               "pace.",
               width))
    print()
    print_estimates(fifo_paces(cohorts, names, last, rates.background),
                    rates.background, pos, width, rates.leftover,
                    passed_by(cohorts, target, last))


def print_order_section(cohorts: dict[str, list[tuple[str, float]]],
                        names: list[str], last: str, rates: Rates,
                        target: str | None, width: int) -> None:
    """
    Each cohort's own clearance, the trickle and leftover rates, and (with a
    `target` that has figures) its oldest-first score.
    """
    print("\n" + paint("Processing order", "bold", "cyan"))
    print(wrap(f"Each cohort's own applicants still waiting in {last}, and the "
               "share of them cleared per month (compounded) over the last "
               f"{' and '.join(map(str, OWN_WINDOWS))} months. 'earlier' is "
               f"everyone who applied before {names[0]}.", width))
    print()
    print_fifo_table(cohort_rates(cohorts, names, last), target or "", width)
    trickle, _ = fifo_background(cohorts, names, last)
    leftover = (None if rates.leftover_months is None
                else leftover_rate(cohorts, names, last, rates.leftover_months))
    print()
    labels = [f"Trickle, last {RECENT_MONTHS} mo",
              f"Leftovers, last {rates.leftover_months or RECENT_MONTHS} mo"]
    for label, rate in zip(labels, (trickle, leftover)):
        print(stat_line(label, "n/a" if rate is None else f"{fmt_pct(rate)} a month",
                        width, pad=max(map(len, labels)) + 2))
    if target is None:
        return
    newer = [c for c in names if c > target]
    scores = [s for n in OWN_WINDOWS
              if (s := order_score(cohorts, target, newer, last, n))]
    print("\n" + paint("Oldest-first or random?", "bold", "cyan"))
    print_order(scores, target, newer, width)


# --summarize shows each cohort's estimates at the recent RECENT_MONTHS pace
# only, which backtested closest (median and best ran far too fast).
def fifo_percent(score: float | None) -> str:
    """An OrderScore.score() as "% fifo"; clamped to +-999% for degenerate data."""
    return "n/a" if score is None else f"{max(min(score, 9.99), -9.99):.0%}"


class FifoSummaryRow(NamedTuple):
    """One cohort of the --summarize report, as text."""
    cohort: str
    ahead: str
    work: str
    waiting: str
    leftover: str
    fifo: str
    split: tuple[Odds, ...] = ()          # split_cells(), under SPLIT_HEADS


def leftover_percent(pos: Position) -> str:
    """The share of `pos.waiting` the sweep won't take, as "leftover %"."""
    if pos.waiting <= 0:
        return "n/a"
    return f"{1 - min(max(pos.take, 0.0), pos.waiting) / pos.waiting:.0%}"


def fifo_summary_rows(cohorts: dict[str, list[tuple[str, float]]],
                      names: list[str], last: str,
                      rates: Rates) -> list[FifoSummaryRow]:
    """
    Each settled cohort's people ahead, files still to be swept ahead of it
    and own still waiting in `last`, its leftover share if the sweep is in
    it or has passed it (behind the sweep it's always STRAGGLERS), its
    OrderScore over the last RECENT_MONTHS against the settled cohorts after
    it, and its split_cells() at `rates` (model_rates() at `last`).
    """
    rows = []
    for name in names:
        pos = position(cohorts, name, last)
        if pos is None:
            continue
        newer = [c for c in names if c > name]
        score = order_score(cohorts, name, newer, last, RECENT_MONTHS)
        rows.append(FifoSummaryRow(
            name, fmt_count(dict(cohorts[name])[last]), fmt_count(pos.work),
            fmt_count(pos.waiting),
            leftover_percent(pos) if pos.work <= 0 else "",
            fifo_percent(score and score.score()),
            tuple(split_cells(rates, pos, passed_by(cohorts, name, last)))))
    return rows


COUNT_FIELDS = (("ahead", "ahead"), ("to sweep", "work"), ("waiting", "waiting"),
                ("leftover", "leftover"), ("% fifo", "fifo"))


def print_columns(rows: list[tuple[str, tuple[str, ...]]], heads: tuple[str, ...],
                  width: int, target: str = "") -> bool:
    """
    (cohort, cells) rows as a table under `heads`, `target`'s row bold, if
    it fits in `width`; False, printing nothing, if it doesn't.
    """
    widths = [max(len(h), *(len(cells[i]) for _, cells in rows))
              for i, h in enumerate(heads)]
    if 2 + 7 + sum(2 + w for w in widths) > width:
        return False
    print(paint(f"  {'cohort':<7}" + "".join(
        f"  {h:>{w}}" for h, w in zip(heads, widths)), "dim"))
    for cohort, cells in rows:
        emph = ("bold",) if cohort == target else ()
        print(paint(f"  {cohort:<7}", *emph) + "".join(
            "  " + paint(f"{c:>{w}}", *emph, *(("red",) if "never" in c else ()))
            for c, w in zip(cells, widths)))
    return True


def summary_lead_text(r: FifoSummaryRow) -> str:
    """A cohort's counts as a sentence, for terminals too narrow for the table."""
    return (f"{r.cohort}  {r.ahead} ahead ({r.work} to sweep), {r.waiting} "
            "waiting, " + (f"{r.leftover} leftover, " if r.leftover else "")
            + f"{r.fifo} fifo")


def print_counts(rows: list[FifoSummaryRow], width: int, target: str) -> None:
    """The counts table; narrower than that, a sentence per cohort."""
    table = [(r.cohort, tuple(getattr(r, f) for _, f in COUNT_FIELDS)) for r in rows]
    if not print_columns(table, tuple(h for h, _ in COUNT_FIELDS), width, target):
        for r in rows:
            print(paint(wrap(summary_lead_text(r), width, indent="  ",
                             hanging="    "), "bold"))


def print_split(rows: list[FifoSummaryRow], width: int, target: str) -> None:
    """The estimates table; narrower than that, one line per cell per cohort."""
    table = [(r.cohort, tuple(map(odds_text, r.split))) for r in rows]
    if print_columns(table, SPLIT_HEADS, width, target):
        return
    head_w = max(map(len, SPLIT_HEADS))
    for cohort, cells in table:
        print(paint(f"  {cohort}", "bold"))
        for head, cell in zip(SPLIT_HEADS, cells):
            print(f"    {head:>{head_w}}  {estimate_group([cell], [len(cell)])}")


def summary_items(names: list[str], last: str) -> list[str]:
    """What each --summarize column means."""
    return [
        "Ahead: people ahead of the cohort. To sweep: those the sweep still "
        "has to clear before it gets to the cohort. Waiting: the cohort's own "
        "applicants still waiting.",
        "Leftover: the share of those waiting that the sweep will leave "
        f"behind. Blank for cohorts it hasn't reached, where it's "
        f"{STRAGGLERS:.0%} by assumption.",
        f"% fifo: how close to oldest-first processing has been over the last "
        f"{RECENT_MONTHS} months, against the cohorts newer than it. 0% is "
        "random order, 100% strictly oldest first, below 0% the newer files "
        "went first. For the newest cohorts it's mostly rounding.",
        "Estimates: your chance of having been processed by when the sweep "
        "arrives ('now' if it's in the cohort, 'passed' if it's done with "
        "it), by when it ends (after that you're a leftover), and by when "
        "half the leftovers have been processed. 'never' means the sweep "
        "or the leftovers aren't moving, '-' that there's no estimate.",
        f"{times_note(last)}, at the rates over the last {RECENT_MONTHS} "
        "months."]


def print_every_cohort(cohorts: dict[str, list[tuple[str, float]]],
                       names: list[str], last: str, rates: Rates, width: int,
                       target: str) -> None:
    """Every settled cohort's counts and estimates, `target`'s row bold."""
    rows = fifo_summary_rows(cohorts, names, last, rates)
    print(wrap(f"For each cohort from {names[0]}, in {last}:", width))
    print(bullets(summary_items(names, last), width))
    print()
    if not rows:
        print(wrap(f"No settled cohort has figures for {last}.", width))
        return
    print_counts(rows, width, target)
    print()
    print(paint("Estimates:", "bold"))
    print_split(rows, width, target)


def print_short(cohorts: dict[str, list[tuple[str, float]]], width: int,
                target: str = DEFAULT_COHORT) -> None:
    """--short: only the report's estimates table, `target`'s row bold."""
    names = settled_or_note(cohorts, width)
    if not names:
        return
    last = latest_period(cohorts)
    rows = fifo_summary_rows(cohorts, names, last, model_rates(cohorts, names, last))
    if rows:
        print_split(rows, width, target)
    else:
        print(wrap(f"No settled cohort has figures for {last}.", width))


# The iPhone widget (scriptable/citizenship.js) reads this; flpt_watch writes it
# hourly, but only once Scriptable's iCloud folder exists.
WIDGET_PATH = Path("~/Library/Mobile Documents/iCloud~dk~simonbs~Scriptable/"
                   "Documents/citizenship.json").expanduser()
# The SPLIT_HEADS the widget shows, and what it calls them.
WIDGET_FIELDS = (("arrives", "Sweep arrives"), ("sweep ends", "Sweep done"),
                 ("leftovers half", "Leftovers half"))


def widget_feed(cohorts: dict[str, list[tuple[str, float]]],
                cohort: str = DEFAULT_COHORT,
                updated: str | None = None) -> dict | None:
    """
    `cohort`'s --summarize estimates as the widgets' JSON: a title, the period
    they're from, and one row per WIDGET_FIELDS: your chance of having been
    processed by then (value; the time itself where it's a word with no
    chance, such as now or passed) and "by" its month as short_month()
    (detail, "" with no chance). scriptable/citizenship.js draws
    `cohort`, `updated` (IRCC's own date) and `urgent`, target_feed()'s. None
    if the cohort isn't settled or has no figure for the latest period.
    """
    names = settled_cohorts(cohorts)
    if cohort not in names:
        return None
    last = latest_period(cohorts)
    cells = widget_cells(cohorts, names, last, cohort)
    if cells is None:
        return None
    target = target_feed(cohorts, cohort)
    return {"version": 3, "title": f"Citizenship {cohort}", "period": last,
            "cohort": cohort, "updated": updated,
            "urgent": target and target["urgent"],
            "rows": [widget_row(label, cells[head]) for head, label in WIDGET_FIELDS]}


def widget_row(label: str, odds: Odds) -> dict:
    """One widget column: the chance, and "by" the month it's at."""
    if not odds.chance:
        return {"label": label, "value": short_month(odds.when), "detail": ""}
    return {"label": label, "value": odds.chance,
            "detail": f"by {short_month(odds.when)}"}


def short_month(text: str) -> str:
    """A YYYY-MM month as the widget's M'YY (2028-01 -> 1'28); anything else as is."""
    if not re.fullmatch(r"\d{4}-\d{2}", text):
        return text
    year, month = text.split("-")
    return f"{int(month)}'{year[2:]}"


def dated_rows(cohorts: dict[str, list[tuple[str, float]]], names: list[str],
               last: str) -> list[FifoSummaryRow]:
    """fifo_summary_rows() at `last`'s rates, its times as the months they come to."""
    with dates_from(last):
        return fifo_summary_rows(cohorts, names, last,
                                 model_rates(cohorts, names, last))


def widget_cells(cohorts: dict[str, list[tuple[str, float]]], names: list[str],
                 last: str, cohort: str) -> dict[str, Odds] | None:
    """`cohort`'s summary Odds by SPLIT_HEADS, as months from `last`; None if absent."""
    row = next((r for r in dated_rows(cohorts, names, last) if r.cohort == cohort), None)
    return None if row is None else dict(zip(SPLIT_HEADS, row.split))


def feed_updated(path: Path) -> str | None:
    """The last flpt_lastupdated in the history (IRCC's own date, as it
    writes it: "November 17, 2026"); None without one or without the file."""
    try:
        with path.open(newline="") as f:
            dates = [d for row in csv.DictReader(f)
                     if (d := (row.get("flpt_lastupdated") or "").strip())]
    except FileNotFoundError:
        return None
    return dates[-1] if dates else None


# The cohort simulation (the page's stacked chart and its slider): each
# cohort's remaining people split into estimated groups, month by month from
# the first period on record through SIM_THROUGH (at least SIM_MONTHS past
# the latest).
SIM_MONTHS = 24
SIM_THROUGH = "2035-12"
SIM_GROUPS = ("urgent", "not_urgent", "difficult")


def sim_months(last: str) -> int:
    """How many months the simulation projects past `last`."""
    return max(SIM_MONTHS, month_index(SIM_THROUGH) - month_index(last))


def sim_axis(first: str, last: str) -> list[dict]:
    """The slider's months: `first` to `last` historical, then sim_months() projected."""
    return [{"month": month_label(i),
             "kind": "historical" if i <= month_index(last) else "projected"}
            for i in range(month_index(first), month_index(last) + sim_months(last) + 1)]


def split_counts(total: float, bulge: float,
                 shares: tuple[float, float, float]) -> dict[str, float]:
    """
    `total` as urgent, bulge, normal and difficult counts that sum to it.
    The bulge comes out first (at most `total`); the rest splits by
    `shares`, the (urgent, normal, difficult) fractions from group_shares().
    Normal takes the rounding, so the four always add up.
    """
    urgent, _, difficult = shares
    bulge = min(max(bulge, 0.0), total)
    base = total - bulge
    urgent_n = min(round(base * unit(urgent)), base)
    difficult_n = min(round(base * unit(difficult)), base - urgent_n)
    return {"urgent": urgent_n, "bulge": bulge,
            "normal": base - urgent_n - difficult_n, "difficult": difficult_n}


def bulge_amount(waiting: dict[str, float], period: str) -> float:
    """
    How much of a cohort's count in `period` is the bulge: what it showed
    above its settled cohort_size() before settled_from(). A cohort still
    bulging is taken to have settled at its latest count. 0 once settled,
    and for a settled cohort without a size. Any cohort can have one,
    whatever its year.
    """
    size, settled = cohort_size(waiting), settled_from(waiting)
    if settled is None:
        settled = max(waiting)
        size = waiting[settled]
    if size is None or period >= settled:
        return 0.0
    return max(waiting[period] - size, 0.0)


def pct(chance: float) -> float:
    """A chance as percent, to a tenth."""
    return round(100 * unit(chance), 1)


def group_shares(months: float, background: float, pos: Position | None,
                 pace: float) -> tuple[float, float, float]:
    """
    Of a cohort's people still waiting `months` from now (back in its
    history if negative), the (urgent, normal, difficult) fractions: urgent
    the trickle will process before the sweep arrives (all of them if it
    never does), normal the sweep will take, difficult it will leave behind
    (all of them once it has passed). Without a Position, no urgent and the
    sweep leaving STRAGGLERS.
    """
    if pos is None:
        return 0.0, 1 - STRAGGLERS, STRAGGLERS
    phases = sweep_phases(background, pos, pace)
    if months < phases.arrive:
        if not math.isfinite(phases.arrive):
            return 1.0, 0.0, 0.0
        rest = (1 - unit(background)) ** (phases.arrive - months)
        return 1 - rest, rest * phases.cap, rest * (1 - phases.cap)
    if months >= phases.ends:
        return 0.0, 0.0, 1.0
    # In the sweep: its leftovers are (1 - cap) of whoever was there when it
    # arrived, of the (1 - gone) not yet processed.
    gone = (months - phases.arrive) * pace / phases.there
    difficult = (1 - phases.cap) / (1 - gone)
    return 0.0, 1 - difficult, difficult


def sweep_hazard(rates: Rates, hazard: float, month: int,
                 arrives: float, ends: float) -> float:
    """
    The chance the sweep, not the trickle, processes someone in `month` (1 =
    the next) given the overall `hazard` of someone still waiting: 0 before
    it arrives and once it has finished with the cohort.
    """
    trickle = unit(rates.background)
    if month <= arrives or month - 1 >= ends or trickle >= 1:
        return 0.0
    return unit((hazard - trickle) / (1 - trickle))


def has_urgent(trickle: float, arrive: float) -> bool:
    """Whether the trickle has anyone to process before the sweep arrives."""
    return 0 < trickle < 1 and arrive > 0


def urgent_hazard(trickle: float, month: int, arrive: float) -> float:
    """
    The chance the trickle processes an urgent case still waiting in `month`
    (1 = the next). Urgent are only those it processes before the sweep
    arrives at `arrive`, so the chance climbs to 1 as the sweep gets there;
    it's the trickle itself if the sweep never does.
    """
    if month > arrive:
        return 1.0
    # Of those left at the month's start, all go by `arrive`, a trickle's worth now.
    return unit(trickle / -math.expm1((arrive - month + 1) * math.log1p(-trickle)))


def group_hazards(rates: Rates, month: int, phases: Phases,
                  hazard: float) -> dict[str, float | None]:
    """
    The chance of being processed in projected `month` (1 = the next) for
    someone still waiting in each group, given the overall `hazard`. Before
    the sweep arrives only the urgent are (urgent_hazard(), so they're all gone
    as it gets there); while it's in the cohort the not urgent go at the
    sweep's rate (sweep_hazard()); once it has finished, whoever is still
    waiting is a leftover and goes at the leftover rate. A cohort the sweep
    has already reached has no urgent cases left by that definition, so there
    the urgent go at the overall rate, then the leftovers'. None where the model has no
    basis: no sweep pace (not urgent), or no measured leftover rate
    (difficult).
    """
    done = month - 1 >= phases.ends
    leftover = unit(rates.leftover)
    trickle = unit(rates.background)
    if has_urgent(trickle, phases.arrive):
        urgent = urgent_hazard(trickle, month, phases.arrive)
    else:
        urgent = leftover if done else hazard
    not_urgent = None if rates.pace is None else (
        leftover if done else
        sweep_hazard(rates, hazard, month, phases.arrive, phases.ends))
    difficult = None if rates.leftover_months is None else leftover if done else 0.0
    return {"urgent": urgent, "not_urgent": not_urgent, "difficult": difficult}


def urgent_half(trickle: float, arrive: float) -> tuple[float, float]:
    """
    The share of those waiting who are urgent (the trickle processes them
    before the sweep arrives) and the months until half of those have gone.
    """
    share = -math.expm1(arrive * math.log1p(-trickle))
    return share, math.log1p(-share / 2) / math.log1p(-trickle)


def leftover_time(chance: float, ends: float, cap: float, leftover: float) -> float:
    """
    Months until `chance` of having been processed, for someone who had `cap`
    of it when the sweep ended and clears at `leftover` a month from then on.
    """
    if chance <= cap or leftover >= 1:
        return ends
    if leftover <= 0:
        return math.inf
    return ends + math.log((1 - chance) / (1 - cap)) / math.log1p(-leftover)


# The page's two headline chances per group; an urgent case's second is 100%.
GROUP_ODDS = (0.5, 0.9)


def group_times(rates: Rates, pos: Position) -> dict[str, list[tuple[float, float]] | None]:
    """
    Per SIM_GROUPS group, the (chance, months until it) pairs the page leads
    with, on the same model as group_hazards(). Urgent: half of them gone,
    then all of them, as the sweep arrives; GROUP_ODDS of the overall chance
    where it already has or never does. The others: GROUP_ODDS. None where
    the model has no basis, as in group_hazards().
    """
    trickle, leftover, pace = unit(rates.background), unit(rates.leftover), rates.pace or 0.0
    phases = sweep_phases(trickle, pos, pace)
    if has_urgent(trickle, phases.arrive) and math.isfinite(phases.arrive):
        urgent = [(0.5, urgent_half(trickle, phases.arrive)[1]), (1.0, phases.arrive)]
    else:
        urgent = [(q, months_to_chance(q, trickle, pos, pace, rates.leftover))
                  for q in GROUP_ODDS]

    def not_urgent(q: float) -> float:
        if q <= phases.cap:
            return phases.arrive + q * phases.there / pace
        return leftover_time(q, phases.ends, phases.cap, leftover)

    return {"urgent": urgent,
            "not_urgent": None if rates.pace is None else
            [(q, not_urgent(q)) for q in GROUP_ODDS],
            "difficult": None if rates.leftover_months is None else
            [(q, leftover_time(q, phases.ends, 0.0, leftover)) for q in GROUP_ODDS]}


def group_odds(last: str, rates: Rates, pos: Position) -> dict[str, list[dict] | None]:
    """group_times() for the feed: `chance` in whole percent, `when` by fmt_when()."""
    with dates_from(last):
        return {group: times and [{"chance": round(q * 100), "when": fmt_when(m)}
                                  for q, m in times]
                for group, times in group_times(rates, pos).items()}


def history_row(waiting: dict[str, float], period: str, last: str,
                rates: Rates, pos: Position | None) -> dict:
    """One observed month of a cohort: its count and the modelled split."""
    total = max(waiting[period], 0.0)
    shares = group_shares(month_index(period) - month_index(last),
                          rates.background, pos, rates.pace or 0.0)
    return {"month": period, "kind": "historical", "total": total,
            **split_counts(total, bulge_amount(waiting, period), shares)}


def projected_rows(last: str, rates: Rates, pos: Position) -> list[dict]:
    """
    A cohort's sim_months() after `last`: what's left is its count then
    times what sweep_chance() hasn't processed (never rising), split by
    group_shares(). `chance` is each group's group_hazards() that month and
    `by` the chance of having been processed by the end of it, both percent.
    """
    pace = rates.pace or 0.0
    phases = sweep_phases(rates.background, pos, pace)
    rows, before, left = [], 1.0, max(pos.waiting, 0.0)
    stays = dict.fromkeys(SIM_GROUPS, 1.0)
    for k in range(1, sim_months(last) + 1):
        chance = sweep_chance(k, rates.background, pos, pace, rates.leftover)
        after = min(1 - unit(chance), before)
        total = min(round(left * after), math.floor(left))   # never above the count
        # Equivalent if 1.0: nobody is left only after a month that cleared
        # them all, so every group's `by` is already 100.
        hazard = 1 - after / before if before > 0 else 0.0   # pragma: no mutate
        hazards = group_hazards(rates, k, phases, hazard)
        for group, h in hazards.items():
            stays[group] *= 1 - (h or 0.0)
        rows.append({"month": month_label(month_index(last) + k), "kind": "projected",
                     "total": total,
                     **split_counts(total, 0.0, group_shares(k, rates.background, pos, pace)),
                     "chance": {g: None if h is None else pct(h) for g, h in hazards.items()},
                     "by": {g: None if h is None else pct(1 - stays[g])
                            for g, h in hazards.items()}})
        before = after
    return rows


def finite_or_none(months: float) -> float | None:
    """A time in months to a tenth; None if it never comes."""
    return round(months, 1) if math.isfinite(months) else None


def cohort_simulation(cohorts: dict[str, list[tuple[str, float]]], name: str,
                      last: str, rates: Rates, pos: Position | None) -> dict:
    """
    One cohort's months: every period it has an own count (historical), then,
    with a Position in `last`, the projection. `arrives` and `ends` are the
    months until the sweep reaches and leaves it (None: never); `settled`
    is False for a cohort still bulging, whose latest count is taken as its
    size (bulge_amount()). `odds` is group_odds(), None without a Position.
    """
    waiting = own_cohort(cohorts, name).waiting
    rows = [history_row(waiting, p, last, rates, pos) for p in sorted(waiting)]
    arrives = ends = math.inf
    odds = None
    if pos is not None:
        odds = group_odds(last, rates, pos)
        # The leftover rate only moves the half-life, never `ends`.
        phases = sweep_phases(rates.background, pos, rates.pace or 0.0)
        arrives, ends = phases.arrive, phases.ends
        rows += projected_rows(last, rates, pos)
    return {"cohort": name, "settled": settled_from(waiting) is not None, "arrives": finite_or_none(arrives),
            "ends": finite_or_none(ends), "odds": odds, "months": rows}


def later_cohorts(cohorts: dict[str, list[tuple[str, float]]],
                  names: list[str]) -> list[str]:
    """The cohorts after the settled run `names` with an own count, oldest first."""
    if not names:
        return []
    return [c for c in sorted(cohorts)
            if c > names[-1] and own_cohort(cohorts, c).waiting]


def sim_positions(cohorts: dict[str, list[tuple[str, float]]], names: list[str],
                  later: list[str], last: str) -> dict[str, Position | None]:
    """
    Each cohort's Position in `last`: position() for the settled `names`.
    The `later` ones are all behind the sweep, so each takes all but
    STRAGGLERS of its count, and the work ahead of each is the first one's
    plus what the sweep takes of those in between (position() leaves out a
    cohort still bulging, having no size for it).
    """
    out: dict[str, Position | None] = {n: position(cohorts, n, last) for n in names}
    base, extra = None, 0.0
    for name in later:
        pos = position(cohorts, name, last)
        if pos is not None:
            base = pos.work if base is None else base
            take = (1 - STRAGGLERS) * pos.waiting
            pos = Position(base + extra, pos.waiting, take)
            extra += take
        out[name] = pos
    return out


def simulation_feed(cohorts: dict[str, list[tuple[str, float]]], names: list[str],
                    last: str, rates: Rates | None = None) -> dict:
    """
    The cohort simulation for the page: the slider's `months` (historical,
    then projected) and, per cohort from the first settled one on (those
    after the settled run too; `settled` False while bulging), a count for each of its months:
    `total` and its estimated urgent (the trickle's, until the sweep
    arrives), bulge (above its settled size, historical only), normal (the
    sweep's) and difficult (what the sweep leaves behind) parts, which add
    up to it. Only the total is observed; the split is modelled. Projected
    months also give, in percent, each group's (urgent, not_urgent,
    difficult) `chance` of being processed in that month and `by` the end
    of it, null where the model has no basis. Each cohort's `odds` has the
    months the page leads with (group_odds()).
    """
    rates = rates or model_rates(cohorts, names, last)
    later = later_cohorts(cohorts, names)
    positions = sim_positions(cohorts, names, later, last)
    sims = [cohort_simulation(cohorts, name, last, rates, positions[name])
            for name in names + later]
    first = min(row["month"] for sim in sims for row in sim["months"])
    return {"months": sim_axis(first, last), "counts": list(SIM_COUNTS),
            "groups": list(SIM_GROUPS), "cohorts": [packed(sim) for sim in sims]}


SIM_COUNTS = ("total", "urgent", "bulge", "normal", "difficult")


def compact(n: float | None) -> float | None:
    """A figure for the feed: whole numbers without the `.0`."""
    return int(n) if n is not None and float(n).is_integer() else n


def packed(sim: dict) -> dict:
    """
    cohort_simulation() as the feed carries it, about a fifth the size:
    `counts` has one SIM_COUNTS list per month from `from` (null for a month
    without a figure), and `chance` and `by` one SIM_GROUPS list per
    projected month, from the first.
    """
    rows = {r["month"]: r for r in sim["months"]}
    start = min(rows)
    span = range(month_index(start), month_index(max(rows)) + 1)
    projected = [r for r in sim["months"] if r["kind"] == "projected"]
    return {**{k: sim[k] for k in ("cohort", "settled", "arrives", "ends", "odds")},
            "from": start,
            "counts": [[compact(rows[m][k]) for k in SIM_COUNTS] if m in rows else None
                       for m in map(month_label, span)],
            **{key: [[compact(r[key][g]) for g in SIM_GROUPS] for r in projected]
               for key in ("chance", "by")}}


def estimates_feed(cohorts: dict[str, list[tuple[str, float]]],
                   cohort: str = DEFAULT_COHORT,
                   updated: str | None = None) -> dict:
    """
    --json: the --short table as data, for the shared timeline page
    (artifact/index.html). Each settled cohort's SPLIT_HEADS cells, each a
    `when` (a YYYY-MM month, or a word: now, passed, -, never) and the
    `chance` of having been processed by then in whole percent (None where
    the time is a word). `cohort` is the one the page highlights, and
    `updated` when IRCC last updated the figures (feed_updated()).
    `simulation` is simulation_feed(), a key of its own: the rest is as it
    was before it (None without a settled cohort). `target` is
    target_feed() for `cohort`, for the iPhone widget.
    """
    names = settled_cohorts(cohorts)
    last = latest_period(cohorts) if cohorts else None
    rows = dated_rows(cohorts, names, last) if names else []
    return {"version": 2, "period": last, "updated": updated, "cohort": cohort,
            "model": model_feed(cohorts, names, last) if names else None,
            "heads": list(SPLIT_HEADS),
            "rows": [{"cohort": r.cohort,
                      "cells": [{"when": o.when,
                                 "chance": int(o.chance[:-1]) if o.chance else None}
                                for o in r.split]} for r in rows],
            "simulation": simulation_feed(cohorts, names, last) if names else None,
            "target": target_feed(cohorts, cohort)}


# How many of the latest periods the widget's trend of the cohort's 50% month covers.
TREND_PERIODS = 6


def truncate(cohorts: dict[str, list[tuple[str, float]]], cut: str) -> dict:
    """Every cohort's series up to and including `cut`; cohorts left empty go."""
    kept = {c: [(p, n) for p, n in s if p <= cut] for c, s in cohorts.items()}
    return {c: s for c, s in kept.items() if s}


def target_model(cohorts: dict[str, list[tuple[str, float]]],
                 cohort: str) -> tuple[str, Rates, Position] | None:
    """
    The latest period, its model_rates() and `cohort`'s Position then. None
    when the cohort isn't settled or has no own figure for that period.
    """
    names = settled_cohorts(cohorts)
    last = latest_period(cohorts) if names else None
    if cohort not in names or last not in own_cohort(cohorts, cohort).waiting:
        return None
    return last, model_rates(cohorts, names, last), position(cohorts, cohort, last)


def urgent_odds(cohorts: dict[str, list[tuple[str, float]]],
                cohort: str) -> dict | None:
    """
    When `cohort`'s urgent (group_shares(): those the trickle processes
    before the sweep arrives) go: `share`, the whole percent of those still
    waiting that are urgent; `half`, the month an urgent case has a 50%
    chance of having gone by; and `all`, the month they have all gone, which
    is the sweep's arrival ("never" without one). None with no target_model(),
    no trickle, or once the sweep is in the cohort.
    """
    model = target_model(cohorts, cohort)
    if model is None:
        return None
    last, rates, pos = model
    trickle = unit(rates.background)
    arrive = sweep_phases(trickle, pos, rates.pace or 0.0).arrive
    if not has_urgent(trickle, arrive):
        return None
    share, half = urgent_half(trickle, arrive)
    with dates_from(last):
        return {"share": round(share * 100),
                "half": fmt_when(half),
                "all": fmt_when(arrive)}


def target_odds(cohorts: dict[str, list[tuple[str, float]]],
                cohort: str) -> list[dict] | None:
    """
    `cohort`'s print_target() sweep row as data: for each ESTIMATE_ODDS its
    `chance` in whole percent and `when`, the month it's reached at the
    latest period's rates (fmt_when: a YYYY-MM month, or "never"). None
    when the cohort isn't settled or has no own figure for the latest
    period, as print_fifo() then shows no estimate either.
    """
    model = target_model(cohorts, cohort)
    if model is None:
        return None
    last, rates, pos = model
    with dates_from(last):
        return [{"chance": round(q * 100),
                 "when": fmt_when(months_to_chance(q, rates.background, pos,
                                                   rates.pace or 0.0,
                                                   rates.leftover))}
                for q in ESTIMATE_ODDS]


def target_feed(cohorts: dict[str, list[tuple[str, float]]],
                cohort: str) -> dict | None:
    """
    The widget's headline: `cohort`'s target_odds() now, and `trend`, its
    first (50%) month as the history stood at each of the latest
    TREND_PERIODS periods, oldest first (`when` None where it had no
    estimate then). `urgent` is its urgent_odds() now, with a `trend` of
    their `half` and `all` over the same periods (None once the sweep is in
    the cohort). None without an estimate now.
    """
    odds = target_odds(cohorts, cohort)
    if odds is None:
        return None
    periods = sorted({p for series in cohorts.values() for p, _ in series})
    trend, urgent_trend = [], []
    for period in periods[-TREND_PERIODS:]:
        past = truncate(cohorts, period)
        then = target_odds(past, cohort)
        trend.append({"period": period, "when": then[0]["when"] if then else None})
        went = urgent_odds(past, cohort) or {}
        urgent_trend.append({"period": period, "half": went.get("half"),
                             "all": went.get("all")})
    urgent = urgent_odds(cohorts, cohort)
    return {"cohort": cohort, "odds": odds, "trend": trend,
            "urgent": urgent and {**urgent, "trend": urgent_trend}}


def iphone_feed(feed: dict, at: str) -> dict | None:
    """
    The iPhone widget's data.json (under its 16 KB limit), cut from     estimates_feed(): its cohort's target_feed() odds, trend and urgent, when the
    sweep arrives (the cohort's first estimates cell), the period and
    IRCC's `updated`, stamped `at` (ISO 8601 UTC). None without a target.
    """
    target = feed["target"]
    if target is None:
        return None
    row = next(r for r in feed["rows"] if r["cohort"] == target["cohort"])
    return {"at": at, "cohort": target["cohort"], "period": feed["period"],
            "updated": feed["updated"], "odds": target["odds"],
            "arrives": row["cells"][0], "trend": target["trend"],
            "urgent": target["urgent"]}


def pooled_order_score(cohorts: dict[str, list[tuple[str, float]]],
                       names: list[str], last: str, months: int) -> float | None:
    """
    One order score for the whole queue: every settled cohort's OrderScore
    over the `months` ending at `last`, its four counts summed (a ratio of
    sums, so bigger groups weigh more and the rounding mostly averages out),
    then scored. None if no cohort has a score.
    """
    scores = [s for i, name in enumerate(names)
              if (s := order_score(cohorts, name, names[i + 1:], last, months))]
    if not scores:
        return None
    return OrderScore(months, *(sum(s[f] for s in scores) for f in range(1, 5))).score()


def model_feed(cohorts: dict[str, list[tuple[str, float]]], names: list[str],
               last: str) -> dict:
    """
    The figures the timeline page's notes quote, so they stay current: the
    trickle and leftover rates (percent a month, model_rates() at `last`),
    the leftovers' half-life in months, the windows they're over, the sweep's
    share, the pooled_order_score() over RECENT_MONTHS (None without one) and
    the first period in the history.
    """
    rates = model_rates(cohorts, names, last)
    fifo = pooled_order_score(cohorts, names, last, RECENT_MONTHS)
    return {"trickle": round(rates.background * 100, 1),
            "leftover": round(rates.leftover * 100, 1),
            "leftover_half": (round(half_life_months(rates.leftover))
                              if rates.leftover > 0 else None),
            "leftover_months": rates.leftover_months or RECENT_MONTHS,
            "window_months": RECENT_MONTHS,
            "sweep_share": round((1 - STRAGGLERS) * 100),
            "fifo_score": None if fifo is None else round(fifo, 2),
            "since": min(p for series in cohorts.values() for p, _ in series)}


def write_widget(history: Path = HISTORY_PATH, path: Path | None = None,
                 cohort: str = DEFAULT_COHORT) -> bool:
    """
    Write widget_feed() to `path` (WIDGET_PATH, read at call time so tests
    can patch it) atomically. False, writing nothing, when the folder
    doesn't exist (Scriptable isn't set up) or there's no feed.
    """
    path = path or WIDGET_PATH
    feed = widget_feed(load_cohorts(history), cohort, feed_updated(history))
    if feed is None or not path.parent.is_dir():
        return False
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    with os.fdopen(fd, "w") as f:
        json.dump(feed, f, indent=1)
    os.replace(tmp, path)
    return True


def warn_rejected(rejected: list[int], width: int) -> None:
    """Flag the history rows load_cohorts couldn't read, by line number."""
    if rejected:
        lines = ", ".join(map(str, rejected))
        print(paint(wrap(f"⚠  Skipped unreadable rows in {HISTORY_PATH.name} "
                         f"(line{'s' if len(rejected) > 1 else ''} {lines}).", width, hanging="    "), "yellow"))


def cohort_arg(text: str) -> str:
    """argparse type for --fifo: a month, normalised by month_key()."""
    cohort = month_key(text)
    if cohort is None:
        raise argparse.ArgumentTypeError(f"not a YYYY-MM month: {text!r}")
    return cohort


def parse_args(argv) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="When each cohort in the processing-times history is "
                    "likely to be processed.")
    parser.add_argument(
        "cohort", nargs="?", default=DEFAULT_COHORT, type=cohort_arg,
        help=f"the cohort to show in detail (default {DEFAULT_COHORT})")
    parser.add_argument(
        "--short", action="store_true",
        help="only the estimates table")
    parser.add_argument(
        "--json", action="store_true",
        help="the estimates table as JSON, for the shared timeline page")
    parser.add_argument(
        "--iphone", action="store_true",
        help="the cohort's headline estimate and trend as JSON, for the "
             "iPhone widget")
    parser.add_argument(
        "--durations", action="store_true",
        help="show each time as how long from the latest period (1y 5m) "
             "rather than the month (YYYY-MM) it comes to")
    return parser.parse_args(list(argv))


def main(argv=()) -> None:
    """
    The report (--short: its estimates table; --json: that as data;
    --iphone: the widget's cut of it, iphone_feed()).
    """
    global COLOR
    args = parse_args(argv)
    COLOR = color_enabled()
    width = output_width()
    rejected: list[int] = []
    cohorts = load_cohorts(HISTORY_PATH, rejected)
    if args.json or args.iphone:
        feed = estimates_feed(cohorts, args.cohort, feed_updated(HISTORY_PATH))
        if args.iphone:
            now = datetime.datetime.now(datetime.timezone.utc)
            feed = iphone_feed(feed, now.strftime("%Y-%m-%dT%H:%M:%SZ"))
        json.dump(feed, sys.stdout, separators=(",", ":"))   # compact: the simulation is ~120 KB
        print()
        return
    warn_rejected(rejected, width)
    with dates_from(None if args.durations or not cohorts else latest_period(cohorts)):
        (print_short if args.short else print_fifo)(cohorts, width, args.cohort)


if __name__ == "__main__":
    main(sys.argv[1:])
