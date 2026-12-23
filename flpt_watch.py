#!/usr/bin/env python3
"""
FLPT feed watcher.

Polls IRCC's published processing-times JSON feed, reports the current
"citizen-proofs-2025/07" backlog figure and wait-time estimate, and beeps
and posts a macOS notification whenever flpt_lastupdated changes (i.e.
IRCC has refreshed the feed with new data).

Every citizen-proofs-202x/* cohort's people-ahead count and wait-time
estimate is also appended to flpt_history.csv whenever it changes, so
burndown.py can analyze any cohort's month-by-month backlog. The first run
against an empty history seeds it with SEED_HISTORY before recording the live
snapshot.

Usage:
    python3 flpt_watch.py            # run forever, checking hourly
    python3 flpt_watch.py --once     # check once and exit (cron/launchd)

Exit codes for --once: 0 when the feed was checked (even if the history or
widget couldn't be written, which is counted and reported here), 75 when the
check failed and was counted here, anything else for a failure nobody counted.
"""

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

URL = "https://www.canada.ca/content/dam/ircc/documents/json/flpt-en.json"
FIELD_KEY = "citizen-proofs-2025/07"
STATE_PATH = Path(__file__).with_name("flpt_state.json")
CHECK_INTERVAL_SECONDS = 3600

HISTORY_PATH = Path(__file__).with_name("flpt_history.csv")
HISTORY_FIELDS = (
    "period",            # YYYY-MM of flpt_lastupdated: the feed month a row belongs to
    "cohort",            # YYYY-MM application month, from citizen-proofs-YYYY/MM
    "people_ahead",      # leading number in people_ahead_text ("Less than 100" -> 100)
    "wait_months",       # leading number in wait_time_text, blank if there isn't one
    "people_ahead_text",
    "wait_time_text",
    "flpt_lastupdated",
    "observed_at",       # when this watcher saw it (UTC); "seed" for SEED_HISTORY
                         # rows, "wayback:<timestamp>" for the 2026-11-27 backfill
)
COHORT_KEY = re.compile(r"^citizen-proofs-(202\d)/(\d\d)$")

# Figures recorded by hand before the watcher kept history, newest first, as
# (feed period, people ahead). Written once, into an empty history file.
SEED_HISTORY = {
    "2025-07": [
        ("2026-09", 9700), ("2026-08", 10100), ("2026-07", 10200),
        ("2026-06", 10500), ("2026-05", 11300), ("2026-04", 11700),
        ("2026-03", 13000), ("2026-02", 14500), ("2026-01", 15800),
    ],
}


# pragma: no mutate start
# I/O adapters (curl fetch, state and failure files, report-error, afplay,
# osascript) are not mutated: the tests mock them, so their mutants would
# grade the mocks rather than any logic (CLAUDE.md, Mutation testing).
def fetch() -> dict:
    # Canada.ca's CDN appears to block Python's urllib TLS fingerprint but
    # allows curl, so shell out rather than use urllib.request directly.
    result = subprocess.run(
        ["curl", "-fsSL", "--max-time", "30", URL],
        capture_output=True, text=True, check=True,
    )
    return json.loads(result.stdout)


def load_state() -> dict:
    if STATE_PATH.exists():
        return json.loads(STATE_PATH.read_text())
    return {}


def save_state(state: dict) -> None:
    """Replace the state file whole or not at all: a full disk or a crash
    partway would otherwise leave a file that every later run fails to load."""
    fd, tmp = tempfile.mkstemp(dir=STATE_PATH.parent, prefix=f".{STATE_PATH.name}.")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(state, indent=2) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, STATE_PATH)
    except BaseException:
        os.unlink(tmp)
        raise


# Installed by error-reporting/install.sh.
REPORT_ERROR = os.path.expanduser("~/.local/bin/report-error")
FAILURES_PATH = Path(__file__).with_name("flpt_failures")
# Hourly, so an isolated failure is a network blip (about 1% of runs, each one
# followed by a success). Runs only happen while the Mac is awake, so N failed
# runs in a row means N awake hours without a success: report (and notify)
# only then, and record nothing for the blips.
REPORT_AFTER_FAILURES = 3
# What is counted: "check" is the fetch and anything that escapes check_once,
# the others are the steps check_once carries on past.
STEPS = ("check", "history", "widget")
# --once's exit code for a check failure counted here (sysexits' EX_TEMPFAIL):
# run_flpt_watch.sh takes it to mean "already handled, don't report it again".
EXIT_COUNTED = 75


def load_failures() -> dict[str, int]:
    """The saved counts. Raises OSError if there's a file but it can't be read."""
    try:
        return parse_failures(FAILURES_PATH.read_bytes())
    except FileNotFoundError:
        return parse_failures(b"")


def save_failures(counts: dict[str, int]) -> None:
    if any(counts.values()):
        FAILURES_PATH.write_text(json.dumps(counts) + "\n")
    else:
        FAILURES_PATH.unlink(missing_ok=True)


def report_failure(reason: str) -> None:
    """Record a failed --once run in error-reporting as a warning (notified,
    throttled). Silently skipped where that CLI isn't installed. Whoever
    redirects the output elsewhere names that log in FLPT_LOG_PATH."""
    here = Path(__file__).resolve()
    log = os.environ.get("FLPT_LOG_PATH") or here.parent / "flpt_watch.launchd.log"
    argv = [REPORT_ERROR, "report", "--job=flpt-watch", "--severity=warning",
            f"--reason={reason}", f"--script={here}",
            f"--log={log}"]
    try:
        subprocess.run(
            argv,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


def beep() -> None:
    """Play a single audible beep (macOS); fall back to the terminal bell."""
    try:
        subprocess.run(
            ["afplay", "/System/Library/Sounds/Glass.aiff"],
            check=False,
            timeout=10,
        )
    except FileNotFoundError:
        print("\a", end="", flush=True)
    except subprocess.TimeoutExpired:
        pass


def notify(title: str, message: str) -> None:
    """Post a macOS notification; silently skip if osascript isn't available."""
    # Pass the text as argv rather than splicing it into the script so quotes
    # or backslashes in the feed data can't break (or inject into) AppleScript.
    try:
        subprocess.run(
            ["osascript",
             "-e", "on run argv",
             "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
             "-e", "end run",
             title, message],
            check=False,
            timeout=10,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
# pragma: no mutate end


def section(data: dict, key: str) -> dict:
    """A top-level object from the feed, or {} if it's missing or not an object."""
    value = data.get(key)
    return value if isinstance(value, dict) else {}


def feed_text(value) -> str:
    """A feed value as text: null becomes "", anything else non-string is str()'d."""
    return "" if value is None else str(value)


def leading_number(text: str | None) -> int | None:
    """First number in a feed string: "About 9,700 people ahead" -> 9700."""
    match = re.search(r"\d[\d,]*", text or "")
    return int(match.group().replace(",", "")) if match else None


def feed_period(last_updated: str | None, fallback: datetime) -> str:
    """
    YYYY-MM for a flpt_lastupdated like "September 3, 2026".

    An unreadable date falls back to the month the watcher ran in, which can
    file a late-month update under the following month — so say so loudly
    (stderr ends up in the launchd log).
    """
    try:
        return datetime.strptime(last_updated or "", "%B %d, %Y").strftime("%Y-%m")
    except ValueError:
        period = fallback.strftime("%Y-%m")
        print(f"warning: can't read flpt_lastupdated {last_updated!r}; "
              f"recording it under {period}", file=sys.stderr)
        return period


def snapshot_rows(data: dict, observed_at: datetime) -> list[dict]:
    """One history row per citizen-proofs-202x/* cohort in the feed."""
    last_updated = feed_text(section(data, "default-update").get("flpt_lastupdated"))
    period = feed_period(last_updated, observed_at)
    ahead = {k: feed_text(v) for k, v in section(data, "people-ahead").items()}
    waits = {k: feed_text(v) for k, v in section(data, "wait-times").items()}
    rows = []
    for key in sorted(set(ahead) | set(waits)):
        match = COHORT_KEY.match(key)
        if not match:
            continue
        rows.append({
            "period": period,
            "cohort": f"{match.group(1)}-{match.group(2)}",
            "people_ahead": leading_number(ahead.get(key)),
            "wait_months": leading_number(waits.get(key)),
            "people_ahead_text": ahead.get(key, ""),
            "wait_time_text": waits.get(key, ""),
            "flpt_lastupdated": last_updated,
            "observed_at": observed_at.isoformat(timespec="seconds"),
        })
    return rows


def seed_rows(live: list[dict]) -> list[dict]:
    """
    SEED_HISTORY as history rows, oldest first.

    A seeded period the live snapshot already has a count for is skipped, so
    the live row (which also carries the wait time) is the one that's kept.
    """
    live_keys = {(r["period"], r["cohort"]) for r in live
                 if r["people_ahead"] is not None}
    rows = []
    for cohort, figures in SEED_HISTORY.items():
        for period, count in reversed(figures):
            if (period, cohort) in live_keys:
                continue
            rows.append({
                "period": period, "cohort": cohort, "people_ahead": count,
                "wait_months": "", "people_ahead_text": "", "wait_time_text": "",
                "flpt_lastupdated": "", "observed_at": "seed",
            })
    return rows


def load_history(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def changed_rows(history: list[dict], live: list[dict]) -> list[dict]:
    """
    Live rows that differ from the latest recorded row for their cohort.

    A new feed date counts as a change even when the figures didn't move, so
    each cohort gets a row for every month IRCC publishes — a flat month is
    still a data point for the burn-down.
    """
    compare = ("period", "people_ahead_text", "wait_time_text", "flpt_lastupdated")
    latest = {row["cohort"]: row for row in history}
    out = []
    for row in live:
        prev = latest.get(row["cohort"])
        if prev is None or any(str(prev[k]) != str(row[k]) for k in compare):
            out.append(row)
    return out


def append_history(rows: list[dict], path: Path) -> None:
    new_file = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=HISTORY_FIELDS)
        if new_file:
            writer.writeheader()
        writer.writerows(rows)


def record_history(data: dict, observed_at: datetime,
                   path: Path) -> list[dict]:
    """Append whatever changed (seeding an empty file first); return what was written."""
    live = snapshot_rows(data, observed_at)
    history = load_history(path)
    pending = [] if history else seed_rows(live)
    pending += changed_rows(history, live)
    if pending:
        append_history(pending, path)
    return pending


def write_widget() -> bool:
    """burndown.write_widget() on the history; imported here so a broken
    burndown can't stop the watcher loading."""
    import burndown
    return burndown.write_widget(HISTORY_PATH)


def error_reason(e: Exception, terse: bool = False) -> str:
    """
    An exception as text for a report, the same every time it recurs.

    report-error throttles by the text, so nothing that varies may get in: the
    widget's temp file has a random name. `terse`, and any OSError naming a
    file, give only the type and the system's own message.
    """
    name = type(e).__name__
    if terse or getattr(e, "filename", None) is not None:
        detail = getattr(e, "strerror", None)
        return f"{name}: {detail}" if detail else name
    return f"{name}: {e}"


def parse_failures(text: bytes) -> dict[str, int]:
    """
    flpt_failures as a count per step; anything unreadable counts as 0.

    Until 2026-12-23 it held a bare integer, the check count.
    """
    # Equivalent mutants: saved = None becomes {"check": None}, which counts as
    # 0 like {} does, and n >= 0 below still turns a 0 into 0.
    try:
        saved = json.loads(text)
    except ValueError:
        saved = {}
    if not isinstance(saved, dict):
        saved = {"check": saved}
    counts = {step: saved.get(step) for step in STEPS}
    return {step: n if type(n) is int and n > 0 else 0 for step, n in counts.items()}


def record_results(results: dict[str, str | None]) -> None:
    """
    Count a --once run's results, {step: failure reason or None}, and report
    each step that has now failed REPORT_AFTER_FAILURES or more runs in a row.

    A step missing from `results` wasn't reached, and keeps its count. If the
    counts can't be kept they'd never reach the limit, so report at once.
    """
    counts, unsaved = {}, None
    try:
        before = load_failures()
        counts = before | {step: before[step] + 1 if reason else 0
                           for step, reason in results.items()}
        if counts != before:
            save_failures(counts)
    except OSError as e:
        unsaved = error_reason(e, terse=True)
        print(f"failure counts not saved: {e!r}", file=sys.stderr)
    for step, reason in results.items():
        if reason and unsaved:
            report_failure(f"{step} failed, and the failure count can't be saved "
                           f"({unsaved}): {reason}")
        elif reason and counts[step] >= REPORT_AFTER_FAILURES:
            report_failure(f"{step} failed {REPORT_AFTER_FAILURES} or more runs "
                           f"in a row: {reason}")


def print_run(state: dict, prev_last_updated: str | None, written: list[dict],
              widget: bool, errors: dict[str, Exception]) -> None:
    """Everything about one check, a line each; errors go to stderr."""
    now, last_updated = state["last_checked"], state["flpt_lastupdated"]
    if prev_last_updated is not None and last_updated != prev_last_updated:
        print(f"[{now}] flpt_lastupdated changed: {prev_last_updated!r} -> {last_updated!r}")
    else:
        print(f"[{now}] flpt_lastupdated unchanged: {last_updated!r}")
    print(f"[{now}] {FIELD_KEY} people ahead: {state['people_ahead']!r}")
    print(f"[{now}] {FIELD_KEY} wait time:    {state['wait_time']!r}")
    if "history" in errors:
        print(f"[{now}] history: not recorded: {errors['history']!r}", file=sys.stderr)
    else:
        print(f"[{now}] history: {len(written)} row(s) appended to {HISTORY_PATH.name}")
    if "widget" in errors:
        print(f"[{now}] widget: not written: {errors['widget']!r}", file=sys.stderr)
    else:
        print(f"[{now}] widget: {'written' if widget else 'skipped'}")


def check_once(state: dict) -> dict[str, str]:
    """
    Check the feed once, updating `state` in place and saving it.

    Returns the steps that failed but didn't stop the check ("history",
    "widget"), each with its reason; {} when all is well.
    """
    data = fetch()
    observed = datetime.now(timezone.utc)
    prev_last_updated = state.get("flpt_lastupdated")
    last_updated = section(data, "default-update").get("flpt_lastupdated")

    # History is compared against the file, not the state, so a failure here
    # is retried next run on its own. Neither it nor the widget may stop the
    # state being saved, or the same update would beep and notify every hour.
    errors: dict[str, Exception] = {}
    # Equivalent mutant: widget = True. It keeps this value only when
    # write_widget raised, and then print_run looks at the error instead.
    written, widget = [], False
    try:
        written = record_history(data, observed, HISTORY_PATH)
    except Exception as e:
        errors["history"] = e
    try:
        widget = write_widget()
    except Exception as e:
        errors["widget"] = e

    state["flpt_lastupdated"] = last_updated
    state["people_ahead"] = section(data, "people-ahead").get(FIELD_KEY)
    state["wait_time"] = section(data, "wait-times").get(FIELD_KEY)
    state["last_checked"] = observed.isoformat(timespec="seconds")
    # Most runs find nothing new, so they get one line in the log. In full
    # when there's news or a failure, including failing to save the state.
    in_full = True
    try:
        save_state(state)
        in_full = bool(errors or written or last_updated != prev_last_updated)
    finally:
        if in_full:
            print_run(state, prev_last_updated, written, widget, errors)
    if not in_full:
        print(f"[{state['last_checked']}] unchanged: {last_updated!r}, "
              f"people ahead: {state['people_ahead']!r}, wait: {state['wait_time']!r}, "
              f"widget {'written' if widget else 'skipped'}")

    # Announce only once the state is saved, for the same reason.
    if prev_last_updated is not None and last_updated != prev_last_updated:
        beep()
        notify(
            "IRCC processing times updated",
            f"Last updated {last_updated} · people ahead: {state['people_ahead']} "
            f"· wait: {state['wait_time']}",
        )
    return {step: error_reason(e, terse=True) for step, e in errors.items()}


def run_once(state: dict) -> int:
    """One --once run, its failures counted and reported; returns the exit code."""
    try:
        failed = check_once(state)
    except Exception as e:
        print(f"Error checking feed: {e}", file=sys.stderr)
        record_results({"check": error_reason(e)})
        return EXIT_COUNTED
    record_results({step: failed.get(step) for step in STEPS})
    return 0


# pragma: no mutate start
# The CLI loop: argparse, sleep and the hourly retry. Its mutants mostly hang
# the loop, and a timeout counts as a kill, so they'd only inflate the score.
def main() -> None:
    parser = argparse.ArgumentParser(description="Watch the IRCC FLPT feed for updates.")
    parser.add_argument(
        "--once", action="store_true",
        help="Check once and exit instead of looping hourly.",
    )
    args = parser.parse_args()

    state = load_state()

    if args.once:
        sys.exit(run_once(state))

    print(f"Watching {URL}")
    print(f"Checking every {CHECK_INTERVAL_SECONDS // 60} minutes. Ctrl+C to stop.\n")
    while True:
        try:
            check_once(state)  # updates state in place
        except Exception as e:
            print(f"Error checking feed: {e}", file=sys.stderr)
        try:
            time.sleep(CHECK_INTERVAL_SECONDS)
        except KeyboardInterrupt:
            print("\nStopped.")
            return
# pragma: no mutate end


if __name__ == "__main__":
    main()
