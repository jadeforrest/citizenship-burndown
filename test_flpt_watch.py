#!/usr/bin/env python3
"""
Tests for flpt_watch.py's history recording.

Stdlib-only (unittest), like test_burndown.py. Nothing here touches the
network, the real flpt_history.csv, or makes a sound:

    python3 -m unittest test_flpt_watch -v

The random-snapshot case runs a small number of feed sequences by default;
raise FLPT_FUZZ_CASES for a longer campaign.
"""

import contextlib
import csv
import io
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from datetime import datetime, timezone
from pathlib import Path

import burndown
import flpt_watch as w

NOW = datetime(2026, 10, 8, 2, 0, tzinfo=timezone.utc)


def feed(last_updated="September 3, 2026", ahead=None, waits=None) -> dict:
    ahead = {"citizen-proofs-2025/07": "About 9,700 people ahead of you",
             "citizen-proofs-2025/08": "About 11,900 people ahead of you",
             "citizen-proofs-2019/12": "Less than 100 people ahead of you",
             "citizen-proofs": "ignored"} if ahead is None else ahead
    waits = {"citizen-proofs-2025/07": "2 months left",
             "citizen-proofs-2025/08": "3 months left"} if waits is None else waits
    return {"default-update": {"flpt_lastupdated": last_updated},
            "people-ahead": ahead, "wait-times": waits}


def read_csv(path: Path) -> list[dict]:
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


class Parsing(unittest.TestCase):
    def test_leading_number(self):
        self.assertEqual(w.leading_number("About 136,000 people ahead"), 136000)
        self.assertEqual(w.leading_number("Less than 100 people"), 100)
        self.assertEqual(w.leading_number("About 1 month left"), 1)
        self.assertIsNone(w.leading_number("We need more time"))
        self.assertIsNone(w.leading_number(None))

    def test_feed_period(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(w.feed_period("September 3, 2026", NOW), "2026-09")
            self.assertEqual(err.getvalue(), "")
            self.assertEqual(w.feed_period("Sept. 3, 2026", NOW), "2026-10")
            self.assertEqual(w.feed_period(None, NOW), "2026-10")
        self.assertIn("can't read flpt_lastupdated 'Sept. 3, 2026'", err.getvalue())
        self.assertIn("recording it under 2026-10", err.getvalue())

    def test_feed_text(self):
        self.assertEqual(w.feed_text(None), "")
        self.assertEqual(w.feed_text(9700), "9700")
        self.assertEqual(w.feed_text("About 1"), "About 1")

    def test_section_ignores_non_objects(self):
        self.assertEqual(w.section({"a": None, "b": [1], "c": {"x": 1}}, "a"), {})
        self.assertEqual(w.section({"b": [1]}, "b"), {})
        self.assertEqual(w.section({"c": {"x": 1}}, "c"), {"x": 1})
        self.assertEqual(w.section({}, "missing"), {})


class Snapshot(unittest.TestCase):
    def test_only_202x_cohorts(self):
        rows = w.snapshot_rows(feed(), NOW)
        self.assertEqual([r["cohort"] for r in rows], ["2025-07", "2025-08"])

    def test_fields(self):
        row = w.snapshot_rows(feed(), NOW)[0]
        self.assertEqual(row["period"], "2026-09")
        self.assertEqual(row["people_ahead"], 9700)
        self.assertEqual(row["wait_months"], 2)
        self.assertEqual(row["flpt_lastupdated"], "September 3, 2026")
        self.assertEqual(row["people_ahead_text"], "About 9,700 people ahead of you")
        self.assertEqual(row["wait_time_text"], "2 months left")
        self.assertEqual(set(row), set(w.HISTORY_FIELDS))

    def test_cohort_with_only_a_wait_time(self):
        rows = w.snapshot_rows(
            feed(ahead={}, waits={"citizen-proofs-2026/09": "33 months left"}), NOW)
        self.assertEqual(rows[0]["people_ahead"], None)
        self.assertEqual(rows[0]["people_ahead_text"], "")

    def test_cohort_with_only_a_count(self):
        rows = w.snapshot_rows(
            feed(waits={}, ahead={"citizen-proofs-2026/09": "About 10 people"}), NOW)
        self.assertEqual(rows[0]["wait_time_text"], "")
        self.assertIsNone(rows[0]["wait_months"])


    def test_null_and_non_string_values(self):
        data = feed(ahead={"citizen-proofs-2025/07": None,
                           "citizen-proofs-2025/08": 11900},
                    waits={"citizen-proofs-2025/07": None})
        rows = {r["cohort"]: r for r in w.snapshot_rows(data, NOW)}
        self.assertEqual(rows["2025-07"]["people_ahead_text"], "")
        self.assertIsNone(rows["2025-07"]["people_ahead"])
        self.assertEqual(rows["2025-07"]["wait_time_text"], "")
        self.assertEqual(rows["2025-08"]["people_ahead"], 11900)

    def test_malformed_sections(self):
        for data in ({"default-update": None, "people-ahead": None},
                     {"default-update": {"flpt_lastupdated": None},
                      "people-ahead": ["citizen-proofs-2025/07"]},
                     {}):
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(w.snapshot_rows(data, NOW), [], data)


class Seed(unittest.TestCase):
    def test_live_period_replaces_the_seeded_one(self):
        rows = w.seed_rows(w.snapshot_rows(feed(), NOW))
        periods = [r["period"] for r in rows]
        self.assertNotIn("2026-09", periods)
        self.assertEqual(periods, sorted(periods))
        self.assertEqual(rows[-1]["people_ahead"], 10100)
        for row in rows:
            self.assertEqual([row[k] for k in ("wait_months", "people_ahead_text",
                                               "wait_time_text", "flpt_lastupdated")],
                             ["", "", "", ""])

    def test_skips_only_the_live_period(self):
        # A live period in the middle of the seeded run, not just the newest.
        live = w.snapshot_rows(feed("May 4, 2026"), NOW)
        periods = [r["period"] for r in w.seed_rows(live)]
        self.assertNotIn("2026-05", periods)
        self.assertIn("2026-09", periods)
        self.assertEqual(len(periods), len(w.SEED_HISTORY["2025-07"]) - 1)

    def test_live_period_without_a_count_keeps_the_seed(self):
        live = w.snapshot_rows(feed(ahead={
            "citizen-proofs-2025/07": "No data available"}), NOW)
        periods = [r["period"] for r in w.seed_rows(live)]
        self.assertIn("2026-09", periods)

    def test_seeded_in_full_when_live_is_later(self):
        rows = w.seed_rows(w.snapshot_rows(feed("October 2, 2026"), NOW))
        self.assertEqual(len(rows), len(w.SEED_HISTORY["2025-07"]))


class ChangedRows(unittest.TestCase):
    def setUp(self):
        self.live = w.snapshot_rows(feed(), NOW)

    def test_new_cohort_is_a_change(self):
        self.assertEqual(w.changed_rows([], self.live), self.live)

    def test_identical_is_not(self):
        history = [{k: str(v) for k, v in r.items()} for r in self.live]
        self.assertEqual(w.changed_rows(history, self.live), [])

    def test_compares_against_the_latest_row(self):
        old = dict(self.live[0], wait_time_text="9 months left")
        history = [{k: str(v) for k, v in r.items()} for r in self.live] + [old]
        self.assertEqual(w.changed_rows(history, self.live), [self.live[0]])

    def test_new_feed_date_with_flat_figures_is_a_change(self):
        later = w.snapshot_rows(feed("October 2, 2026"), NOW)
        self.assertEqual(len(w.changed_rows(self.live, later)), len(later))


class RecordHistory(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "h.csv"

    def tearDown(self):
        self.dir.cleanup()

    def test_first_run_seeds_then_records_live(self):
        written = w.record_history(feed(), NOW, self.path)
        rows = read_csv(self.path)
        self.assertEqual(len(rows), len(written))
        self.assertEqual(rows[0]["observed_at"], "seed")
        self.assertEqual(sum(r["observed_at"] == "seed" for r in rows),
                         len(w.SEED_HISTORY["2025-07"]) - 1)

    def test_rerun_appends_nothing(self):
        w.record_history(feed(), NOW, self.path)
        before = self.path.read_text()
        self.assertEqual(w.record_history(feed(), NOW, self.path), [])
        self.assertEqual(self.path.read_text(), before)

    def test_null_values_dont_append_every_run(self):
        data = feed(ahead={"citizen-proofs-2025/07": None},
                    waits={"citizen-proofs-2025/07": None})
        w.record_history(data, NOW, self.path)
        self.assertEqual(w.record_history(data, NOW, self.path), [])

    def test_empty_file_is_treated_as_new(self):
        self.path.write_text("")
        w.record_history(feed(), NOW, self.path)
        self.assertEqual(self.path.read_text().splitlines()[0],
                         ",".join(w.HISTORY_FIELDS))

    def test_burndown_reads_the_seeded_series(self):
        w.record_history(feed(), NOW, self.path)
        series = burndown.load_cohorts(self.path)["2025-07"]
        self.assertEqual([c for _, c in series],
                         [9700, 10100, 10200, 10500, 11300, 11700, 13000, 14500, 15800])
        months = [burndown.month_index(p) for p, _ in series]
        self.assertEqual(months, list(range(months[0], months[0] - len(months), -1)))


def setUpModule():
    # check_once writes the widget; keep it off the real iCloud folder.
    patcher = unittest.mock.patch.object(
        burndown, "WIDGET_PATH", Path(tempfile.gettempdir()) / "no-such-dir-flpt" / "w.json")
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


class CheckOnce(unittest.TestCase):
    def _run(self, state: dict, data: dict | None = None,
             history_error: Exception | None = None):
        with tempfile.TemporaryDirectory() as d, \
                unittest.mock.patch.object(w, "HISTORY_PATH", Path(d) / "h.csv"), \
                unittest.mock.patch.object(w, "STATE_PATH", Path(d) / "s.json"), \
                unittest.mock.patch.object(w, "fetch", return_value=feed()
                                           if data is None else data), \
                unittest.mock.patch.object(w, "beep") as beep, \
                unittest.mock.patch.object(w, "notify") as notify, \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            # The state has to be on disk by the time anyone is told about
            # the update, or a crash after notifying would repeat it hourly.
            notify.side_effect = lambda *a: self.assertTrue(
                (Path(d) / "s.json").exists())
            if history_error:
                with unittest.mock.patch.object(w, "record_history",
                                                side_effect=history_error):
                    self.failed = w.check_once(state)
            else:
                self.failed = w.check_once(state)
                self.assertTrue((Path(d) / "h.csv").exists())
            self.assertEqual(w.load_state(), state)
        self.err = err.getvalue()
        return state, beep, notify

    def test_widget_failure_still_saves_state_and_notifies_once(self):
        with unittest.mock.patch.object(w, "write_widget",
                                        side_effect=OSError("full")):
            state, _, notify = self._run({"flpt_lastupdated": "August 1, 2026"})
        self.assertEqual(state["flpt_lastupdated"], "September 3, 2026")
        notify.assert_called_once()
        self.assertIn("widget: not written: OSError('full')", self.err)
        self.assertEqual(self.failed, {"widget": "OSError"})

    def test_widget_is_written_from_the_history(self):
        with tempfile.TemporaryDirectory() as d, \
                unittest.mock.patch.object(burndown, "write_widget",
                                           return_value=True) as ww, \
                unittest.mock.patch.object(w, "HISTORY_PATH", Path(d) / "h.csv"):
            self.assertTrue(w.write_widget())
        ww.assert_called_once_with(Path(d) / "h.csv")

    def test_history_failure_still_saves_state_and_notifies_once(self):
        state, beep, notify = self._run({"flpt_lastupdated": "August 1, 2026"},
                                        history_error=TypeError("boom"))
        self.assertEqual(state["flpt_lastupdated"], "September 3, 2026")
        notify.assert_called_once()
        self.assertIn("history: not recorded: TypeError('boom')", self.err)
        self.assertEqual(self.failed, {"history": "TypeError"})

    def test_malformed_feed_does_not_raise(self):
        data = {"default-update": None,
                "people-ahead": {"citizen-proofs-2025/07": 9700},
                "wait-times": {"citizen-proofs-2025/07": None}}
        state, _, notify = self._run({"flpt_lastupdated": "August 1, 2026"}, data)
        self.assertIsNone(state["flpt_lastupdated"])
        notify.assert_called_once()

    def test_feed_update_beeps_and_notifies(self):
        state, beep, notify = self._run({"flpt_lastupdated": "August 1, 2026"})
        beep.assert_called_once()
        notify.assert_called_once_with(
            "IRCC processing times updated",
            "Last updated September 3, 2026 · people ahead: About 9,700 people "
            "ahead of you · wait: 2 months left")
        self.assertEqual(state["flpt_lastupdated"], "September 3, 2026")
        self.assertEqual(self.failed, {})

    def test_state_records_the_watched_cohort(self):
        state, _, _ = self._run({})
        self.assertEqual(state["people_ahead"], "About 9,700 people ahead of you")
        self.assertEqual(state["wait_time"], "2 months left")
        self.assertEqual(datetime.fromisoformat(state["last_checked"]).tzinfo,
                         timezone.utc)

    def test_first_run_and_unchanged_stay_quiet(self):
        for state in ({}, {"flpt_lastupdated": "September 3, 2026"}):
            _, beep, notify = self._run(dict(state))
            beep.assert_not_called()
            notify.assert_not_called()


class SaveState(unittest.TestCase):
    OLD = {"flpt_lastupdated": "August 1, 2026"}

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "s.json"
        patcher = unittest.mock.patch.object(w, "STATE_PATH", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_round_trips_and_leaves_only_the_state_file(self):
        for state in (self.OLD, {}, {"wait_time": None, "people_ahead": "\u00e9 \U0001f341"}):
            with self.subTest(state):
                w.save_state(state)
                self.assertEqual(w.load_state(), state)
                self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_failure_at_any_step_keeps_the_old_state_and_no_temp_file(self):
        w.save_state(self.OLD)
        before = self.path.read_bytes()
        real_fdopen = os.fdopen

        def short_write(fd, mode):
            f = real_fdopen(fd, mode)
            real_write = f.write

            def write(text):
                real_write(text[:5])
                raise OSError(28, "No space left on device")

            wrapped = unittest.mock.MagicMock(wraps=f)
            wrapped.__enter__.return_value = wrapped
            wrapped.__exit__.side_effect = lambda *a: f.close()
            wrapped.write.side_effect = write
            return wrapped

        full = OSError(28, "No space left on device")
        for name, effect in (("fdopen", short_write), ("fsync", full), ("replace", full)):
            with self.subTest(name), \
                    unittest.mock.patch.object(w.os, name, side_effect=effect), \
                    self.assertRaises(OSError):
                w.save_state({"flpt_lastupdated": "September 3, 2026"})
            self.assertEqual(self.path.read_bytes(), before)
            self.assertEqual(list(self.path.parent.iterdir()), [self.path])


class Notifications(unittest.TestCase):
    def test_notify_passes_text_as_argv(self):
        # Pinned exactly: nothing in the suite runs osascript for real.
        with unittest.mock.patch.object(w.subprocess, "run") as run:
            w.notify('Title "q"', "msg \\ end")
        run.assert_called_once_with(
            ["osascript",
             "-e", "on run argv",
             "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
             "-e", "end run",
             'Title "q"', "msg \\ end"],
            check=False, timeout=10)

    def test_beep_plays_the_glass_sound(self):
        with unittest.mock.patch.object(w.subprocess, "run") as run:
            w.beep()
        run.assert_called_once_with(
            ["afplay", "/System/Library/Sounds/Glass.aiff"], check=False, timeout=10)

    def test_beep_falls_back_to_the_terminal_bell(self):
        with unittest.mock.patch.object(w.subprocess, "run",
                                        side_effect=FileNotFoundError), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            w.beep()
        self.assertEqual(out.getvalue(), "\a")

    def test_timeouts_and_missing_tools_are_swallowed(self):
        for error in (FileNotFoundError(),
                      w.subprocess.TimeoutExpired("x", 10)):
            with unittest.mock.patch.object(w.subprocess, "run",
                                            side_effect=error), \
                    contextlib.redirect_stdout(io.StringIO()):
                w.notify("t", "m")
                w.beep()


class Main(unittest.TestCase):
    """--once is what launchd runs: how it counts, reports and exits."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.failures = Path(self.tmp.name) / "flpt_failures"

    def tearDown(self):
        self.tmp.cleanup()

    def _main(self, check_once) -> tuple[int | None, str]:
        """Run `flpt_watch.py --once`; return its exit code and stderr."""
        with unittest.mock.patch.object(w.sys, "argv", ["flpt_watch.py", "--once"]), \
                unittest.mock.patch.object(w, "load_state", return_value={"k": 1}), \
                unittest.mock.patch.object(w, "check_once", side_effect=check_once) as co, \
                unittest.mock.patch.object(w, "report_failure") as self.reported, \
                unittest.mock.patch.object(w, "FAILURES_PATH", self.failures), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit) as exit_:
                w.main()
        co.assert_called_once_with({"k": 1})
        return exit_.exception.code, err.getvalue()

    def test_once_succeeds_quietly(self):
        self.assertEqual(self._main(lambda state: {}), (0, ""))
        self.reported.assert_not_called()

    def test_once_failure_exits_75_and_logs(self):
        self.assertEqual(self._main(RuntimeError("curl failed")),
                         (75, "Error checking feed: curl failed\n"))
        self.reported.assert_not_called()  # one blip records nothing

    def test_reports_only_from_the_third_consecutive_failure(self):
        self._main(RuntimeError("a"))
        self._main(RuntimeError("b"))
        self.reported.assert_not_called()
        self._main(RuntimeError("c"))
        self.reported.assert_called_once_with(
            "check failed 3 or more runs in a row: RuntimeError: c")
        self._main(RuntimeError("d"))
        self.reported.assert_called_once_with(
            "check failed 3 or more runs in a row: RuntimeError: d")
        self.assertEqual(self._counts(), {"check": 4, "history": 0, "widget": 0})
        self._main(lambda state: {})  # success resets the streak
        self.assertFalse(self.failures.exists())
        self._main(RuntimeError("e"))
        self._main(RuntimeError("f"))
        self.reported.assert_not_called()

    def test_corrupt_failure_count_restarts_at_one(self):
        self.failures.write_text("junk")
        self._main(RuntimeError("a"))
        self.assertEqual(self._counts(), {"check": 1, "history": 0, "widget": 0})

    def _counts(self) -> dict:
        return json.loads(self.failures.read_text())

    def test_bare_integer_is_read_as_the_check_count(self):
        self.failures.write_text("2\n")
        self._main(RuntimeError("a"))
        self.reported.assert_called_once()
        self.assertEqual(self._counts(), {"check": 3, "history": 0, "widget": 0})

    def test_steps_are_counted_separately(self):
        self._main(lambda state: {"history": "OSError", "widget": "TypeError"})
        self._main(lambda state: {"history": "OSError"})  # the widget recovers
        self.assertEqual(self._counts(), {"check": 0, "history": 2, "widget": 0})
        self._main(RuntimeError("no network"))  # neither step was reached
        self.assertEqual(self._counts(), {"check": 1, "history": 2, "widget": 0})
        self.reported.assert_not_called()
        self.assertEqual(self._main(lambda state: {"history": "OSError"})[0], 0)
        self.assertEqual(self._counts(), {"check": 0, "history": 3, "widget": 0})
        self.reported.assert_called_once_with(
            "history failed 3 or more runs in a row: OSError")

    def test_unsaved_count_reason_is_terse_for_an_error_naming_no_file(self):
        # What a full disk raises from write(), as opposed to open().
        with unittest.mock.patch.object(w, "save_failures",
                                        side_effect=OSError(28, "No space left on device")):
            self._main(lambda state: {"history": "OSError: x"})
        self.reported.assert_called_once_with(
            "history failed, and the failure count can't be saved "
            "(OSError: No space left on device): OSError: x")

    def test_failure_is_reported_at_once_when_its_count_cannot_be_saved(self):
        full = OSError(28, "No space left on device", str(self.failures))
        with unittest.mock.patch.object(w, "save_failures", side_effect=full):
            code, err = self._main(lambda state: {"history": "OSError: x"})
            self.assertEqual(code, 0)
            self.reported.assert_called_once_with(
                "history failed, and the failure count can't be saved "
                "(OSError: No space left on device): OSError: x")
            self.assertIn("failure counts not saved: OSError(28", err)
            self.assertEqual(self._main(RuntimeError("a"))[0], 75)
            self.reported.assert_called_once_with(
                "check failed, and the failure count can't be saved "
                "(OSError: No space left on device): RuntimeError: a")

    def test_unreadable_count_is_reported_at_once_but_only_with_a_failure(self):
        self.failures.mkdir()  # can be neither read nor written
        self._main(lambda state: {"widget": "OSError"})
        self.reported.assert_called_once()
        self.assertIn("widget failed, and", self.reported.call_args.args[0])
        self.assertEqual(self._main(lambda state: {})[0], 0)
        self.reported.assert_not_called()

    def test_corrupt_state_is_not_counted(self):
        # Raised outside the try, so Python exits 1 and job-wrapper reports it.
        state = Path(self.tmp.name) / "s.json"
        state.write_text("{")
        with unittest.mock.patch.object(w.sys, "argv", ["flpt_watch.py", "--once"]), \
                unittest.mock.patch.object(w, "STATE_PATH", state), \
                unittest.mock.patch.object(w, "FAILURES_PATH", self.failures), \
                self.assertRaises(json.JSONDecodeError):
            w.main()
        self.assertFalse(self.failures.exists())

    def test_report_failure_calls_error_reporting(self):
        argv = self._report_argv()
        self.assertEqual(argv[:5], [w.REPORT_ERROR, "report", "--job=flpt-watch",
                                    "--severity=warning", "--reason=boom"])
        self.assertNotIn("--no-notify", argv)

    def _report_argv(self, **env) -> list[str]:
        """report_failure's command line, with FLPT_LOG_PATH only as given."""
        with unittest.mock.patch.object(w.subprocess, "run") as run, \
                unittest.mock.patch.dict(os.environ, env):
            if not env:
                os.environ.pop("FLPT_LOG_PATH", None)
            w.report_failure("boom")
        return run.call_args.args[0]

    def test_report_names_the_callers_log(self):
        default = f"--log={Path(w.__file__).resolve().parent / 'flpt_watch.launchd.log'}"
        self.assertIn("--log=/logs/x.log", self._report_argv(FLPT_LOG_PATH="/logs/x.log"))
        self.assertIn(default, self._report_argv())
        self.assertIn(default, self._report_argv(FLPT_LOG_PATH=""))

    def test_report_failure_never_raises(self):
        for error in (FileNotFoundError(), w.subprocess.TimeoutExpired("x", 30)):
            with unittest.mock.patch.object(w.subprocess, "run", side_effect=error):
                w.report_failure("boom")


class ErrorReason(unittest.TestCase):
    def test_reasons(self):
        named = OSError(28, "No space left on device", "/tmp/.w.json.x7f3")
        bare = OSError(28, "No space left on device")
        for error, terse, expected in (
                (RuntimeError("curl failed"), False, "RuntimeError: curl failed"),
                (RuntimeError("/tmp/x7f3"), True, "RuntimeError"),
                (named, False, "OSError: No space left on device"),
                (named, True, "OSError: No space left on device"),
                (bare, False, "OSError: [Errno 28] No space left on device"),
                (bare, True, "OSError: No space left on device"),
                (OSError("/tmp/x7f3"), True, "OSError")):
            self.assertEqual(w.error_reason(error, terse=terse), expected)
        self.assertEqual(w.error_reason(RuntimeError("a")), "RuntimeError: a")


class FailureCounts(unittest.TestCase):
    def test_parse(self):
        zero = {"check": 0, "history": 0, "widget": 0}
        for text, expected in (
                (b"", {}), (b"junk", {}), (b"\xff", {}), (b"[1]", {}), (b"null", {}),
                (b"true", {}), (b"-1", {}), (b"2.5", {}), (b"0", {}),
                (b"1", {"check": 1}), (b"7\n", {"check": 7}),
                (b'{"history": 1}', {"history": 1}),
                (b'{"check": "4", "history": null, "widget": 5, "x": 6}', {"widget": 5}),
                (b'{"check": true, "history": -2, "widget": 1.5}', {})):
            self.assertEqual(w.parse_failures(text), zero | expected, text)

    def test_random_runs_match_a_simple_count(self):
        """
        Over any sequence of runs, a step's count is its failures since it last
        succeeded (runs that never reached it aside), and exactly the failing
        steps at the limit are reported.
        """
        rng = random.Random(202)
        for case in range(FuzzSnapshots.CASES):
            with tempfile.TemporaryDirectory() as d, \
                    unittest.mock.patch.object(w, "FAILURES_PATH", Path(d) / "f"), \
                    unittest.mock.patch.object(w, "report_failure") as report:
                seen = {step: [] for step in w.STEPS}
                for _ in range(rng.randint(1, 15)):
                    results = ({"check": "E"} if rng.random() < 0.3 else
                               {"check": None, "history": rng.choice(["E", None]),
                                "widget": rng.choice(["E", None])})
                    report.reset_mock()
                    w.record_results(results)
                    due = []
                    for step, reason in results.items():
                        seen[step].append(reason)
                        if seen[step][-3:] == ["E"] * 3:
                            due.append(f"{step} failed 3 or more runs in a row: E")
                    self.assertEqual([c.args[0] for c in report.call_args_list], due, case)
                    expected = {}
                    for step, runs in seen.items():
                        last_ok = max((i for i, r in enumerate(runs) if r is None), default=-1)
                        expected[step] = len(runs) - 1 - last_ok
                    self.assertEqual(w.load_failures(), expected, case)


class OnceRuns(unittest.TestCase):
    """Whole --once runs against temporary files; only the feed, the sound and
    the notifications are stubbed."""

    CHANGED = "[{now}] flpt_lastupdated changed: 'August 1, 2026' -> 'September 3, 2026'"
    FIGURES = ("[{now}] citizen-proofs-2025/07 people ahead: 'About 9,700 people ahead of you'",
               "[{now}] citizen-proofs-2025/07 wait time:    '2 months left'")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.history = self.dir / "h.csv"
        self.state = self.dir / "s.json"
        self.failures = self.dir / "flpt_failures"
        for name, value in (("HISTORY_PATH", self.history), ("STATE_PATH", self.state),
                            ("FAILURES_PATH", self.failures)):
            self._patch(name, value)
        self.fetch = self._patch("fetch", return_value=feed())
        self.beep = self._patch("beep")
        self.notify = self._patch("notify")
        self.report = self._patch("report_failure")

    def _patch(self, name, *args, **kwargs):
        patcher = unittest.mock.patch.object(w, name, *args, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def once(self) -> int:
        """Run --once. Its output is left in self.out and self.err, as lines."""
        self.report.reset_mock()
        with unittest.mock.patch.object(w.sys, "argv", ["flpt_watch.py", "--once"]), \
                contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()) as err, \
                self.assertRaises(SystemExit) as exit_:
            w.main()
        self.out, self.err = out.getvalue().splitlines(), err.getvalue().splitlines()
        return exit_.exception.code

    def lines(self, *templates) -> list[str]:
        now = json.loads(self.state.read_text())["last_checked"]
        return [t.replace("{now}", now) for t in templates]

    def counts(self) -> dict:
        return json.loads(self.failures.read_text())

    def saw(self, last_updated="August 1, 2026") -> None:
        """Start from a state that saw `last_updated`."""
        self.state.write_text(json.dumps({"flpt_lastupdated": last_updated}))

    def assert_reported_from_the_third(self, reason: str) -> None:
        for run in range(1, 6):
            self.assertEqual(self.once(), 0, run)
            self.assertEqual([c.args for c in self.report.call_args_list],
                             [(reason,)] if run >= 3 else [], run)
        self.notify.assert_called_once()  # the change is told once, not each run
        self.beep.assert_called_once()
        self.assertEqual(json.loads(self.state.read_text())["flpt_lastupdated"],
                         "September 3, 2026")

    @unittest.skipIf(os.geteuid() == 0, "root can write read-only files")
    def test_read_only_history_is_reported_from_the_third_run(self):
        old = [dict(r, wait_time_text="9 months left") for r in w.snapshot_rows(feed(), NOW)]
        for rows in ([], old):
            with self.subTest(rows=len(rows)):
                self.history.unlink(missing_ok=True)
                self.history.write_text("")
                if rows:
                    w.append_history(rows, self.history)
                before = self.history.read_bytes()
                self.history.chmod(0o444)
                self.failures.unlink(missing_ok=True)
                self.notify.reset_mock()
                self.beep.reset_mock()
                self.saw()
                self.assert_reported_from_the_third(
                    "history failed 3 or more runs in a row: PermissionError: Permission denied")
                self.assertEqual(self.history.read_bytes(), before)
                self.assertEqual(self.counts(), {"check": 0, "history": 5, "widget": 0})

    def test_widget_failure_is_reported_without_its_temp_path(self):
        folder = self.dir / "Scriptable"
        folder.mkdir()
        self.saw()
        names = iter(range(100))
        real_mkstemp = tempfile.mkstemp

        def mkstemp(dir, prefix):
            if dir != folder:   # save_state's, which has room
                return real_mkstemp(dir=dir, prefix=prefix)
            raise OSError(28, "No space left on device", f"{dir}/{prefix}{next(names)}")

        with unittest.mock.patch.object(burndown, "WIDGET_PATH", folder / "w.json"), \
                unittest.mock.patch.object(burndown, "widget_feed", return_value={}), \
                unittest.mock.patch.object(burndown.tempfile, "mkstemp", mkstemp):
            self.assert_reported_from_the_third(
                "widget failed 3 or more runs in a row: OSError: No space left on device")
        self.assertEqual(self.counts(), {"check": 0, "history": 0, "widget": 5})

    def test_skipped_widget_is_not_a_failure(self):
        with unittest.mock.patch.object(w, "write_widget", return_value=False):
            for _ in range(4):
                self.assertEqual(self.once(), 0)
                self.report.assert_not_called()
        self.assertFalse(self.failures.exists())

    def test_fetch_and_save_failures_leave_the_other_counts_alone(self):
        saved = {"check": 0, "history": 2, "widget": 1}
        gone = OSError(28, "No space left on device", str(self.state))
        for name, error in (("fetch", RuntimeError("curl failed")), ("save_state", gone)):
            self.failures.write_text(json.dumps(saved))
            with self.subTest(name), unittest.mock.patch.object(w, name, side_effect=error):
                self.assertEqual(self.once(), 75)
                self.assertEqual(self.counts(), saved | {"check": 1})
                self.report.assert_not_called()

    def test_change_is_announced_by_the_next_run_if_the_state_was_not_saved(self):
        self.saw()
        with unittest.mock.patch.object(w, "save_state", side_effect=OSError(28, "full")):
            self.assertEqual(self.once(), 75)
        self.notify.assert_not_called()
        # The failed run printed what it found; the history row is kept.
        self.assertEqual(self.out[0].split("] ")[1], self.CHANGED.split("] ")[1])
        self.assertEqual(self.once(), 0)
        self.notify.assert_called_once()

    def test_unchanged_run_prints_one_line(self):
        self.once()
        for widget, word in ((True, "written"), (False, "skipped")):
            with unittest.mock.patch.object(w, "write_widget", return_value=widget):
                self.assertEqual(self.once(), 0)
            self.assertEqual(self.out, self.lines(
                "[{now}] unchanged: 'September 3, 2026', people ahead: 'About 9,700 "
                "people ahead of you', wait: '2 months left', widget " + word))
            self.assertEqual(self.err, [])

    def test_unchanged_run_with_an_unreadable_date_adds_only_the_warning(self):
        self.fetch.return_value = feed("Sept. 3, 2026")
        self.once()
        self.once()
        self.assertEqual(len(self.out), 1)
        self.assertEqual(len(self.err), 1)
        self.assertIn("can't read flpt_lastupdated", self.err[0])

    def test_new_date_prints_full_detail(self):
        w.record_history(feed(), NOW, self.history)  # so no rows are appended
        self.saw()
        with unittest.mock.patch.object(w, "write_widget", return_value=True):
            self.once()
        self.assertEqual(self.out, self.lines(
            self.CHANGED, *self.FIGURES, "[{now}] history: 0 row(s) appended to h.csv",
            "[{now}] widget: written"))

    def test_new_rows_print_full_detail_without_a_new_date(self):
        self.once()
        self.fetch.return_value = feed(waits={"citizen-proofs-2025/07": "2 months left"})
        self.once()
        self.assertEqual(self.out, self.lines(
            "[{now}] flpt_lastupdated unchanged: 'September 3, 2026'", *self.FIGURES,
            "[{now}] history: 1 row(s) appended to h.csv", "[{now}] widget: skipped"))
        self.notify.assert_not_called()

    def test_failed_run_prints_full_detail(self):
        self.once()
        unchanged = "[{now}] flpt_lastupdated unchanged: 'September 3, 2026'"
        with unittest.mock.patch.object(w, "write_widget", side_effect=TypeError("w")):
            self.once()
        self.assertEqual(self.out, self.lines(
            unchanged, *self.FIGURES, "[{now}] history: 0 row(s) appended to h.csv"))
        self.assertEqual(self.err, self.lines("[{now}] widget: not written: TypeError('w')"))
        with unittest.mock.patch.object(w, "record_history", side_effect=TypeError("h")):
            self.once()
        self.assertEqual(self.out, self.lines(
            unchanged, *self.FIGURES, "[{now}] widget: skipped"))
        self.assertEqual(self.err, self.lines("[{now}] history: not recorded: TypeError('h')"))

    def test_loop_mode_keeps_its_state_between_checks(self):
        self.saw()
        self.fetch.side_effect = [feed(), feed(), feed("October 2, 2026")]
        with unittest.mock.patch.object(w.sys, "argv", ["flpt_watch.py"]), \
                unittest.mock.patch.object(w.time, "sleep",
                                           side_effect=[None, None, KeyboardInterrupt]), \
                unittest.mock.patch.object(w, "write_widget", side_effect=OSError("w")), \
                contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            w.main()
        self.assertEqual(self.fetch.call_count, 3)
        self.assertNotIn("Error checking feed", err.getvalue())
        # Told of September and October, once each; with the state lost between
        # checks, October would have nothing to differ from.
        self.assertEqual(self.notify.call_count, 2)
        self.assertTrue(out.getvalue().endswith("\nStopped.\n"))
        self.report.assert_not_called()  # only --once counts and reports
        self.assertFalse(self.failures.exists())


class RunScript(unittest.TestCase):
    """run_flpt_watch.sh, copied beside a stub watcher, with a temporary HOME
    and (for most) a stub job-wrapper. The real watcher never runs."""

    SCRIPT = Path(__file__).with_name("run_flpt_watch.sh")
    WATCHER = (
        "import os, sys\n"
        "print('out', sys.argv[1:], os.environ.get('FLPT_LOG_PATH'))\n"
        "print('err', file=sys.stderr)\n"
        "sys.exit(int(os.environ['STUB_EXIT']))\n")
    WRAPPER = (
        'job_init() { set -Eeuo pipefail; mkdir -p "$(dirname "$2")"; '
        'echo "init $*" >> "$HOME/calls"; }\n'
        'job_report() { echo "report $*" >> "$HOME/calls"; }\n'
        'job_log() { echo "log $*" >> "$HOME/calls"; }\n'
        'job_skip() { echo skip >> "$HOME/calls"; exit 0; }\n')

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # A space in the path, as in "Application Support".
        self.repo = Path(tmp.name).resolve() / "the repo"
        self.home = Path(tmp.name).resolve() / "home"
        self.repo.mkdir()
        self.home.mkdir()
        self.script = self.repo / self.SCRIPT.name
        shutil.copy(self.SCRIPT, self.script)
        (self.repo / "flpt_watch.py").write_text(self.WATCHER)
        self.log = self.home / "Library" / "Logs" / "flpt-watch.log"
        # Stands in for ops/bin/scriptable-sync.sh; silent when the copies match.
        self.sync = self.home.parent / "sync.sh"
        self.stub_sync("exit 0")

    def stub_sync(self, body: str) -> None:
        self.sync.write_text(f"#!/bin/sh\n{body}\n")
        self.sync.chmod(0o755)

    def install_wrapper(self) -> None:
        lib = self.home / ".local" / "lib"
        lib.mkdir(parents=True)
        (lib / "job-wrapper.sh").write_text(self.WRAPPER)

    def run_script(self, stub_exit=0, **env) -> subprocess.CompletedProcess:
        """Run it from another directory with launchd's minimal environment."""
        env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
               "FLPT_PYTHON": sys.executable, "STUB_EXIT": str(stub_exit),
               "SCRIPTABLE_SYNC": str(self.sync), **env}
        return subprocess.run([str(self.script)], cwd=self.home, env=env,
                              capture_output=True, text=True, timeout=60)

    def calls(self) -> list[str]:
        return (self.home / "calls").read_text().splitlines()

    def test_is_executable(self):
        self.assertTrue(os.access(self.SCRIPT, os.X_OK))

    def test_with_job_wrapper(self):
        self.install_wrapper()
        init = f"init flpt-watch {self.log} 12h"
        for stub_exit, expected, calls in ((0, 0, [init]), (75, 0, [init, "skip"]),
                                           (1, 1, [init]), (3, 3, [init])):
            with self.subTest(stub_exit):
                (self.home / "calls").unlink(missing_ok=True)
                self.log.unlink(missing_ok=True)
                result = self.run_script(stub_exit)
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (expected, "", ""))
                self.assertEqual(self.calls(), calls)
                # Both streams, and the log named for flpt_watch.py's reports.
                self.assertEqual(sorted(self.log.read_text().splitlines()),
                                 ["err", f"out ['--once'] {self.log}"])

    def test_syncs_the_iphone_script(self):
        self.install_wrapper()
        self.stub_sync('echo "$@"')
        self.assertEqual(self.run_script().returncode, 0)
        self.assertEqual(self.calls()[1:],
                         [f"log {self.repo} scriptable/citizenship.js Citizenship"])

    def test_sync_failure_is_reported_and_keeps_the_exit_code(self):
        self.install_wrapper()
        self.stub_sync("echo no main >&2; exit 1")
        failure = ["report warning iPhone widget script not deployed: no main", "log no main"]
        for stub_exit, expected, skip in ((0, 0, []), (75, 0, ["skip"]), (3, 3, [])):
            with self.subTest(stub_exit):
                (self.home / "calls").unlink(missing_ok=True)
                self.assertEqual(self.run_script(stub_exit).returncode, expected)
                self.assertEqual(self.calls()[1:], failure + skip)

    def test_missing_sync_script_is_reported(self):
        self.install_wrapper()
        self.sync.unlink()
        self.assertEqual(self.run_script().returncode, 0)
        self.assertIn("report warning iPhone widget script not deployed", self.calls()[1])

    def test_log_is_appended_to(self):
        self.install_wrapper()
        self.run_script()
        self.run_script()
        self.assertEqual(self.log.read_text().count("--once"), 2)

    def test_without_job_wrapper(self):
        for stub_exit in (0, 1, 75):
            with self.subTest(stub_exit):
                result = self.run_script(stub_exit)
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (stub_exit, "out ['--once'] None\n", "err\n"))
        self.assertEqual(list(self.home.iterdir()), [])

    def fake_pythons(self, **versions) -> dict[str, Path]:
        """Point the script's fixed paths at temp folders holding fake
        interpreters: True for 3.10+, False for older, absent for none."""
        text = self.script.read_text()
        folders = {}
        for name, real in (("homebrew", "/opt/homebrew/bin"), ("local", "/usr/local/bin"),
                           ("path", None)):
            folders[name] = folder = self.home / name
            folder.mkdir(exist_ok=True)
            if real:
                self.assertEqual(text.count(f"{real}/python3"), 1)
                text = text.replace(real, str(folder))
            if name in versions:
                fake = folder / "python3"
                fake.write_text(f'#!/bin/sh\n[ "$1" = -c ] && exit {int(not versions[name])}\n'
                                f'echo {name}\n')
                fake.chmod(0o755)
        self.script.write_text(text)
        return folders

    def test_interpreter_order(self):
        for versions, expected in (
                ({"homebrew": True, "local": True, "path": True}, "homebrew"),
                ({"homebrew": False, "local": True, "path": True}, "local"),
                ({"local": True, "path": True}, "local"),
                ({"homebrew": False, "local": False, "path": True}, "path"),
                ({"path": True}, "path"),
                ({"homebrew": False, "local": False, "path": False}, None)):
            with self.subTest(versions):
                shutil.copy(self.SCRIPT, self.script)
                for name in ("homebrew", "local", "path"):
                    shutil.rmtree(self.home / name, ignore_errors=True)
                folders = self.fake_pythons(**versions)
                result = self.run_script(FLPT_PYTHON="",
                                         PATH=f"{folders['path']}:/usr/bin:/bin")
                if expected:
                    self.assertEqual((result.returncode, result.stdout), (0, f"{expected}\n"))
                else:
                    self.assertEqual((result.returncode, result.stdout), (1, ""))
                    self.assertIn("no Python 3.10 or later found", result.stderr)

    def test_flpt_python_comes_first_and_must_be_new_enough(self):
        folders = self.fake_pythons(homebrew=True, local=True, path=False)
        chosen = self.run_script(FLPT_PYTHON=str(folders["local"] / "python3"))
        self.assertEqual((chosen.returncode, chosen.stdout), (0, "local\n"))
        old = str(folders["path"] / "python3")
        for path in (old, str(self.home / "missing")):
            result = self.run_script(FLPT_PYTHON=path)
            self.assertEqual((result.returncode, result.stdout), (1, ""))
            self.assertIn(f"no Python 3.10 or later found at FLPT_PYTHON ({path})",
                          result.stderr)

    def test_no_python_fails_under_job_wrapper_too(self):
        self.install_wrapper()
        result = self.run_script(FLPT_PYTHON=str(self.home / "missing"))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.calls(), [f"init flpt-watch {self.log} 12h"])

    def test_version_check_accepts_exactly_310_and_up(self):
        self.assertIn("sys.exit(sys.version_info < (3, 10))", self.script.read_text())


class FuzzSnapshots(unittest.TestCase):
    """
    Random feed sequences recorded one after another.

    Invariants: re-recording a snapshot is a no-op; the last row per cohort
    always matches the latest feed; and burndown reads back exactly one count
    per (cohort, period), equal to the last one the feed published for it.
    """

    CASES = int(os.environ.get("FLPT_FUZZ_CASES", "40"))

    # Mostly well-formed, but the feed is someone else's JSON: nulls, bare
    # numbers and nested values are all things it could start sending.
    @staticmethod
    def _value(rng: random.Random, good: list[str]):
        return rng.choice(good * 4 + [None, rng.randint(0, 50000), [1], {"a": 1}])

    def _snapshot(self, rng: random.Random, month: int) -> dict:
        cohorts = rng.sample([f"202{y}/{m:02d}" for y in range(6) for m in range(1, 13)],
                             rng.randint(0, 6))
        ahead = {f"citizen-proofs-{c}": self._value(rng, [
            f"About {rng.randint(0, 200000):,} people ahead of you",
            "Less than 100 people ahead of you", "No data available"])
            for c in cohorts}
        waits = {f"citizen-proofs-{c}": self._value(rng, [
            "2 months left", "About 1 month left", "No data available"])
            for c in cohorts if rng.random() < 0.8}
        # Runs of up to ~30 months, so sequences cross into later years.
        date = datetime(2026 + month // 12, 1 + month % 12, rng.randint(1, 28))
        data = feed(f"{date:%B} {date.day}, {date.year}", ahead, waits)
        roll = rng.random()
        if roll < 0.04:
            data["default-update"] = None
        elif roll < 0.08:
            data["default-update"] = {"flpt_lastupdated": rng.choice(
                [None, 20260903, f"{date:%b}. {date.day}, {date.year}"])}
        elif roll < 0.1:
            data["people-ahead"] = None
        return data

    def test_invariants(self):
        rng = random.Random(1234)
        for case in range(self.CASES):
            with tempfile.TemporaryDirectory() as d:
                path = Path(d) / "h.csv"
                expected: dict[tuple[str, str], int] = {}
                for seed_cohort, figures in w.SEED_HISTORY.items():
                    for period, count in figures:
                        expected[(seed_cohort, period)] = count
                month = 0
                for _ in range(rng.randint(1, 16)):
                    month += rng.choice([0, 1, 1, 2, 3])
                    data = self._snapshot(rng, month)
                    with contextlib.redirect_stderr(io.StringIO()):
                        w.record_history(data, NOW, path)
                        self.assertEqual(w.record_history(data, NOW, path), [], case)
                        live = w.snapshot_rows(data, NOW)
                    latest = {r["cohort"]: r for r in read_csv(path)}
                    for row in live:
                        got = latest[row["cohort"]]
                        self.assertEqual(got["people_ahead_text"],
                                         row["people_ahead_text"], case)
                        if row["people_ahead"] is not None:
                            expected[(row["cohort"], row["period"])] = row["people_ahead"]
                loaded = burndown.load_cohorts(path)
                flat = {(c, p): n for c, s in loaded.items() for p, n in s}
                self.assertEqual(flat, expected, case)
                for series in loaded.values():
                    periods = [p for p, _ in series]
                    self.assertEqual(periods, sorted(set(periods), reverse=True))

    def test_check_once_survives_any_snapshot(self):
        rng = random.Random(4321)
        for case in range(self.CASES):
            data = self._snapshot(rng, rng.randint(0, 40))
            prev = {"flpt_lastupdated": rng.choice([None, "August 1, 2026"])}
            with tempfile.TemporaryDirectory() as d, \
                    unittest.mock.patch.object(w, "HISTORY_PATH", Path(d) / "h.csv"), \
                    unittest.mock.patch.object(w, "STATE_PATH", Path(d) / "s.json"), \
                    unittest.mock.patch.object(w, "fetch", return_value=data), \
                    unittest.mock.patch.object(w, "beep"), \
                    unittest.mock.patch.object(w, "notify"), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()) as err:
                state = dict(prev)
                failed = w.check_once(state)
                self.assertEqual(w.load_state()["flpt_lastupdated"],
                                 state["flpt_lastupdated"], case)
                # Whatever the feed sent, history recording shouldn't fail.
                self.assertNotIn("not recorded", err.getvalue(), case)
                self.assertNotIn("history", failed, case)


if __name__ == "__main__":
    unittest.main()
