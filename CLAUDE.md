# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Two independent, stdlib-only Python scripts for tracking Canadian citizenship
proof-of-citizenship processing times:

- [burndown.py](burndown.py) — a report of when each tracked cohort is
  likely to be processed under an oldest-first sweep model, with one cohort
  in detail (described under Running).
- [flpt_watch.py](flpt_watch.py) — polls IRCC's published processing-times
  feed hourly, tracks the `citizen-proofs-2025/07` people-ahead figure and
  wait-time estimate, and beeps and posts a macOS notification when
  `flpt_lastupdated` changes (i.e.
  IRCC has refreshed the feed). It also appends every
  `citizen-proofs-202x/*` cohort's people-ahead count and wait-time estimate to
  `flpt_history.csv` whenever they change, which `burndown.py` reads.

There is no build step or package manifest. The scripts and
[test_burndown.py](test_burndown.py) /
[test_flpt_watch.py](test_flpt_watch.py) use the stdlib only (`unittest`) —
keep them dependency-free. Dev tooling is separate: [check.sh](check.sh) builds
a gitignored `.venv` from [requirements-dev.txt](requirements-dev.txt)
(coverage, lizard) and is the only thing that uses it.

## Running

```bash
python3 burndown.py [COHORT]           # the report (default DEFAULT_COHORT)
python3 burndown.py --short [COHORT]   # only its estimates table
```

`burndown.py` prints the report (`print_fifo`, described below); `--short`
prints only its estimates table (`print_short`: `print_split`, COHORT's row
bold, with no banner or notes). Until 2026-11-25 it was two reports,
`--summarize` and `--fifo [COHORT]`, and with no flags an interactive
random-order analyzer (paste monthly people-ahead counts, or pick a cohort,
for low/likely/high times to clear); all three were removed then.

The report sizes itself to the terminal (`output_width()`, overridable with
`BURNDOWN_WIDTH`, clamped to `MIN_WIDTH` 40 to `MAX_WIDTH` 117). Its tables
fall back to a narrower shape (`print_columns` returning False) rather than
drop a figure, and prose wraps at `PROSE_WIDTH` (78) even on wider terminals.

```bash
BURNDOWN_WIDTH=50 python3 burndown.py   # check the narrow layouts
```

The report's cohort (default `DEFAULT_COHORT`; `2025/7` style is normalised
by `cohort_arg`) is shown in detail, and the report asks how close to
oldest-first the processing is. Only *settled* cohorts are compared, because
of what Jade calls **the bulge**: a new cohort's own count first shows about
2,000, then swings up, sometimes 10-30x, and falls back during its first few
months before settling (2026-03 went 2,300 -> 68,500 -> 7,400; cohorts have
settled within about 3-7 months). It isn't steady late intake, since the
counts come back down. The likely cause is a pool of files not yet assigned
to their month, parked in one or two cohorts and then moved on: the excess
hops between cohorts rather than being processed. In period 2026-10,
2026-03 fell 61,100 while 2026-06 rose 49,100 and the total fell only 5,300;
in 2026-11, 2026-06 fell 33,000 and 2026-09 rose 27,000. An outside analyst
calls the pool "Pile B" (one month later in both labels, since they name a
cohort and a period one month later than we do) and estimates it at
6,000 now, down from 50,000 in mid-2026. Their model puts it in one cohort
per month, but two or three are often inflated at once, so `bulge_amount`'s
total runs higher (63,100 against 50,000 at the peak). Their guesses at
unsettled cohorts' sizes aren't used. Settled cohorts since 2026-04 are
10,000-19,000 a month against 2,000-3,000 before, which looks like a real
rise in applications after C-3, not leftover bulge. `settled_from` finds where
a cohort settled: the start of its first `BULGE_MONTHS` (3) steady months in a
row, a month being `steady` if the count rose by no more than `BULGE_RISE`
(200, two counts rounded to 100) and fell by no more than `BULGE_DROP` (15%).
`settled_cohorts` is the run of consecutive settled cohorts from the first one
on or after `SUMMARY_FROM`, stopping at the first still bulging, so post-C-3
cohorts join as soon as their bulge has settled. Rates, order scores and sizes
read a cohort's counts only from where it settled (`settled_waiting`); an
`OrderScore` window that opens before a newer cohort settled leaves that
cohort out and names the newest it did compare (`OrderScore.newest`). It
prints:

- each settled cohort's own still-waiting count and compounded monthly
  clearance over the `OWN_WINDOWS`, after an `earlier` row for everyone
  before the first of them (`cohort_rates`);
- the trickle (`trickle_rate`, via `fifo_background`): the pooled compounded
  clearance over `RECENT_MONTHS` of the settled cohorts the sweep hasn't
  reached (`Position.work > 0`), a ratio of sums (`window_totals`) so the
  rounding to 100 mostly averages out. It replaced a median of per-cohort
  6-month rates on 2026-11-20: the front cohorts pulled that median up to
  1.8% when the cohorts behind them were clearing about 1.3-1.6%. The first
  `TRICKLE_SKIP` (1) of those behind the sweep are left out too (unless
  they're all there is), since the sweep may already be into the next in
  line: whether the model says so turns on `STRAGGLERS`, and when 2025-02
  (being swept at 8% a month) was counted the trickle went from 1.4% to 1.7%
  and its clearance left the pace, which halved (171 -> 87). The cohorts the
  trickle is measured on add nothing to `sweep_pace` (their clearance and
  their trickle cancel exactly), so which group a front cohort lands in is
  all the skip changes. Added 2026-11-27; at 50% in 2026-11 it changed little
  (171 -> 184). It doesn't steady the pace over time: that swung 701 -> 32 ->
  184 a month from 2026-05 to 2026-11 (2025-07's arrival 9 to 89 months at
  20%), which is the front cohorts' own clearance, and at earlier cutoffs the
  skip raised the trickle (2026-07: 2.0% -> 2.2%). Until `being_swept`
  (below) `position` still gave the skipped cohort work ahead, so its row
  forecast only the trickle while the sweep was into it (2025-02: "arrives
  2m"); now such a cohort is in the sweep and leaves the trickle anyway,
  and the skip mostly covers the months before its fall shows (with
  `being_swept`, 2026-11's pace is 171 without the skip and 184 with);
- an `OrderScore` per window: of the files cleared, the share that were ahead
  of COHORT versus the settled cohorts *after* it (COHORT itself is in
  neither, so a cohort at the front of the sweep doesn't count against its
  own score; with nothing newer there's no score), rescaled so 0 is random
  order and 1 strict oldest-first;
- the leftover rate (`leftover_rate`): the same pooled clearance of the
  leftovers the sweep had already passed when the window opened
  (`window_groups`: the `earlier` tail once `tail_passed`, plus any
  `passed_by` cohort), over the longest window from `LEFTOVER_MONTHS` (6)
  down to `RECENT_MONTHS` that opens after they were passed
  (`leftover_months`, kept in `Rates.leftover_months`). The tail is one
  series of about 1,500 rounded to 100, so a 3-month window swung 2.0-4.1% on
  a single rounding step (changed 2026-11-20; it's 3.6% over 5 months now).
  `passed_by` needs `PASSED_MONTHS` (2) periods in a row with nothing left to
  take, so one rounding step doesn't flip a cohort between `now` and
  `passed` (a period without its figure doesn't count against it); the
  `passed` label uses it too. The tail counts as passed once the first settled
  cohort is more than `BULGE_RISE` below its size, i.e. the sweep has moved
  on to it; before that (the early-2026 sweep) the tail is what it's
  sweeping;
- for each pace row (none, and the recent `RECENT_MONTHS` window), when the
  sweep `arrives` (`arrival_text`: months, `now`, `passed`, `never`), then
  whole months until COHORT's chance of being processed reaches each
  `ESTIMATE_ODDS` (50%, 75%, 90%, under `ESTIMATE_HEADS`) — from
  `sweep_chance`: the trickle compounding, an oldest-first sweep, and the
  leftovers it leaves clearing at the leftover rate. Which of them come
  before the sweep finishes with the cohort turns on `STRAGGLERS`: about the
  50% at 50%, about 80-90% at 20% (`estimate_items` points to the estimates
  table's "sweep ends" chance instead of saying). `fmt_duration` rounds to whole
  months, as years and months (`1y 1m`, `<1m` under one): the inputs are too rough for tenths.

There is one sweep, so there is one pace for every cohort (`sweep_pace`):
the clearance over the window of everyone it hadn't passed when the window
opened (`window_groups`, figures at both ends), less what the trickle would
have taken of them. The leftovers' clearance is theirs, at the leftover rate,
not the sweep's: until 2026-11-20 the tail's clearance was counted in the pace
*and* the leftovers were assumed to clear only at the trickle, which spent it
twice (about 43 of 213 a month). `model_rates` bundles a window's trickle,
leftover rate (never below the trickle) and pace as `Rates`.
`fifo_paces(cohorts, names, last, background)` gives the recent pace, net of
the trickle. (Until 2026-11-20 each cohort
got its own pace from its own people-ahead drop less trickle × people ahead;
for the later cohorts that was a small difference of two big numbers, and the
rows contradicted each other, 40-240 a month.)

The sweep can be in more than one cohort (`being_swept`): one right behind
the cohort the sweep is in counts as in it too once its own count fell by
more than `SWEPT_DROP` (15%) and 200 over `RECENT_MONTHS`, far beyond the
trickle, and so on down the line while each one does. It then has no work
ahead, and everyone behind it waits for what the sweep has left in each.
In 2026-11 that put 2025-02 (1,300 -> 1,000) in the sweep with 2025-01,
the soft edge the slow sweep since early 2026 has shown. Added 2026-11-27;
it fires at no earlier cutoff, so the backtest can't score it yet.

The sweep works from COHORT's `Position` (`position`): `work`, the files it
still has to clear ahead of COHORT, then `take` of COHORT's own `waiting`.
Both come from `sweep_left`. For the cohort the sweep is in now (no work
ahead of it) that's its current count minus its `sweep_level`, floored at 0,
so leftovers already passed don't hold it up again. The level is
`STRAGGLERS` (20%) of its count the period before the cohort ahead was first
down to *its* level (`first_down_to`), i.e. of whoever was waiting when the
sweep got there; the first settled cohort, or one reached at its first
counted period, uses its size instead. Until 2026-11-20 every in-sweep cohort
used its size, which disagreed with the rule behind it (the size is before
the trickle thinned it, and a maximum of rounded counts): 2025-03's take
would have dropped from 683 to 516 the month the sweep arrived, its 50%
jumping from 5 to 9 months on no new data. Every cohort behind it (`behind=True`) gives up all but `STRAGGLERS` of
whoever is still waiting when the sweep gets there, which is (1 − share) of
its current count because the trickle thins the cohort and its take alike;
charging the trickle's past losses to the sweep's share (the old rule) pushed
leftover % to 52-64%. `arrival` thins the work ahead by the trickle too:
`ln(1 + work·L / pace) / L` with L the trickle's monthly log-rate, rather
than `work / pace` (2026-02 was 80 months the old way, about 40 the new, at
50% in 2026-11), and
`sweep_chance` takes `take / waiting` of whoever the trickle has left at
arrival, then the rest (all of a cohort it has passed) clear at `leftover`. Size (`cohort_size`) is the largest own count from `SIZE_FROM`
(2026-03) or from where the cohort's bulge settled, whichever is later
(`None` while it's bulging or with no count from then): the C-3 change in
December 2025 makes earlier counts jump, and this also keeps 2025-11's
2026-03 count of 4,200 out (its size is 2,900). Everyone before
`SUMMARY_FROM` is taken as already passed (the early-2026 sweep took that
tail from 5,800 to about 1,500). `months_to_chance` bisects the chance (it
only rises), `inf` past `ESTIMATE_CAP`.

Once the sweep has passed you, only the leftover rate is left, so any time
past the sweep's end is set by it and the leftover share, not by your place
in the queue (at 50% that was the 75% and 90% times; at 20% the sweep's end
is past the 75% for most cohorts, so mostly the 90%). The pre-2025 leftovers
have been clearing at 3.5-5.5% a month, 2-3x the trickle (`leftover_prose`
gives their half-life). Those long times are an extrapolation the backtest
can't check: its horizons are 1-6 months, and in most of its cases the sweep
never reaches the cohort, so the sweep predicts exactly what the trickle
alone does.
`STRAGGLERS` is 20%, set on 2026-11-27 from the share actually left
(`measured_passes`, below): the early-2026 sweep left 2024-07 to 2024-12 at
10-25% each, 18% pooled. The 14-22% range is the rounding alone, not how
much the cohorts differ (10-25%), and `before`, the highest of up to six
noisy counts, leans high. 2024-07 to 2024-09 fell across the C-3 break
(2025-11 to 2026-02), so part of that may be the move to C-3; 2024-10 to
2024-12 alone give about 21%. It was a hand-picked 30%, then 50% from
2026-11-20, read from 2024-12 and 2025-01 partway through their passes (a
four-month gap in 2024-12's figures hid where it levelled off) and from a
backtest that put 20-60% within about a point. That backtest still slightly
prefers 50% (4.0% against 4.6% from 2026-07; on the 18 cases the sweep
reaches, 9.4% against 13.9%, the 20% sweep 2 points too optimistic): over 1-4
months the slower sweep since (2025-01, 1,100 -> 500 over 7 months) clears
the front cohorts more slowly than a 20% sweep at the recent pace would. So
it isn't settled whether that sweep leaves 18% too; the measured-share table
will show as it finishes with 2025-01 to 2025-03. For 2025-07, 20% (with
`TRICKLE_SKIP`) put the 50/75/90% times at 2y 6m, 2y 9m and 3y 4m, from
1y 8m, 2y 8m and 4y 10m (2y 4m, 2y 7m and 3y 3m once `being_swept` put
2025-02 in the sweep): the sweep takes more of each cohort ahead, so it
arrives later, but leaves far fewer behind. `sweep_left` and `position`
take a `share` argument so the backtest can try others.

The report (`print_fifo`) runs, in order: `print_every_cohort` (the column
notes, `summary_items`, then two tables, one row per settled cohort, the
report's cohort in bold), `print_target` (that cohort's 50/75/90% times with
and without the sweep, `print_estimates`), `print_order_section` (each
cohort's own clearance, `print_fifo_table`, the trickle and leftover rates,
and the cohort's `print_order` score), and last the model notes once
(`sweep_items`, `unsettled_note`, `BACKTEST_NOTE`). A cohort with no
own-cohort figure for the latest period gets a note instead of
`print_target` and the order score.

- The counts (`print_counts`, `COUNT_FIELDS`): people ahead, "to sweep"
  (`Position.work`), its own still waiting, "leftover" (`leftover_percent`:
  1 − take / waiting, roughly the chance a still-waiting applicant is a
  leftover — shown only for the cohort the sweep is in and those it has
  passed, since behind it it's `STRAGGLERS` by construction) and "% fifo"
  (its `OrderScore` over `RECENT_MONTHS` against the newer settled cohorts,
  `fifo_percent`, clamped to ±999%; for the newest cohorts it's mostly
  rounding).
- The estimates (`print_split`, `SPLIT_HEADS`, cells from `split_cells`):
  three times, each an `Odds` (the time, and `sweep_chance` by it as a
  percent, drawn as one cell by `odds_text`): when the sweep arrives, when it
  finishes with the cohort, and when half of those it leaves have been
  processed at the leftover rate (both from `sweep_split`). A time that's a
  word (`now`, `passed`, `-`, `never`) has no chance. The outcome has two
  humps, done by the sweep's end or a leftover with a long tail, so these
  replaced the 50%/90% columns on 2026-11-20 (a 50%-90% range hid that;
  the cohort in detail still shows 50/75/90%). Until 2026-11-25 there were four columns,
  the chance only at the sweep's end ("done by then") and the leftovers'
  time headed "if left, half by".

Each estimate is at the rates over the latest `RECENT_MONTHS` window
(`model_rates` at the latest period). Until 2026-11-24 each cell also showed
a bracketed low-high range over the last four windows, and `--fifo` a "best
3 mo" pace row; both were dropped as confusing, since the recent window has
been the most accurate. Only the recent pace is used because it
backtested closest: from 2026-05 and 2026-08 cutoffs, median paces (which
still hold the fast early-2026 months) over-predicted clearance badly.
Times show as the
month they come to by default (`fmt_when`: the latest period plus the
rounded months, `2028-04` for 17m from 2026-11; `never` stays, and past year
9999 it falls back to a duration). `--durations` shows how long instead, as `fmt_duration` years and
months (`1y 5m`, `11m`, `2y`; past `99y 11m` just the years). `main()`
sets the module-level `DATES_FROM` (through the `dates_from` context manager)
only while the report prints, so code called directly gets durations; the
widget feed asks for dates. Both tables go through
`print_columns` (about 55 and 52 columns on today's data); narrower, the
counts become a sentence per cohort (`summary_lead_text`) and the estimates
a heading per cohort with a line per cell. In `print_target`'s estimate rows, too
narrow a terminal puts each label and its pace on a line above the cells.
The explanations are `bullets` lists (`summary_items`, `estimate_items`,
`sweep_items` with `leftover_prose`); `ARRIVES_ITEM` went with the merge,
since `summary_items` explains the arrival. (The older random-order
`--summarize` table, with 50%/100% times and a best guess, was removed on
2026-11-20, and the 25-75% range cell with it.)

Output is coloured (headings, rules, fast/slow rows, trend, warnings) when
stdout is a TTY and `TERM` isn't `dumb`; `NO_COLOR=1` turns it off and
`FORCE_COLOR=1` forces it on through a pipe. `main()` sets the module-level
`COLOR` from `color_enabled()`, so a report called directly (as the tests do)
stays plain unless `COLOR` is patched. `paint()` is only ever applied to text
that's already been padded and wrapped — never put escapes inside a string
before it's measured, or column widths and `textwrap` will miscount. A test
pins this: stripping the escapes from coloured output must give back the plain
report byte for byte.

Run the tests with:

```bash
python3 -m unittest test_burndown test_flpt_watch test_refresh   # fast pass, ~1s
```

The full fast-pass gate (tests under branch coverage, CRAP ≤ 12 for every
function the change touches, and jscpd for clones) is:

```bash
./check.sh            # scores uncommitted changes (vs HEAD)
./check.sh main~3     # scores everything changed since main~3
CRAP_ALL=1 ./check.sh # lists every function's score, touched or not
```

[crap.py](crap.py) maps `git diff -U0 REF` hunks onto lizard's functions (a
file REF doesn't have counts as wholly changed) and reads coverage from
`coverage.json`; [test_crap.py](test_crap.py) needs lizard, so it only runs
under `check.sh`. jscpd comes through `npx` (pinned in `check.sh`), configured
by [.jscpd.json](.jscpd.json): `maxLines` is raised because jscpd silently
skips files over 1,000 lines by default, which covers both big files here.

```bash
python3 backtest.py                 # score the models on every usable cutoff
python3 backtest.py --from 2026-07  # only cutoffs after the early-2026 pace settled
```

[backtest.py](backtest.py) (stdlib, tested by
[test_backtest.py](test_backtest.py)) cuts the history off at each period
from `SIZE_FROM`, predicts each settled cohort's own share cleared 1-6 months
on, and compares that with what the history went on to show. Models: the
sweep at each of `SHARES` (one shared `Rates` per cutoff, `Case.pace` and
`Case.leftover`), the cohort's own recent rate carried forward, random order
(the cohort's own people-ahead drop, `ahead_pace`), a gradient
(`gradient_cleared`: each group's rate an `isotonic_falling` function of the
middle of its place in the queue, fitted on the cutoff's last window and
simulated forward, so a cohort speeds up as the queue ahead drains), and two
baselines, `trickle only` and `nothing`. It then scores again only the cases
where the sweep at any of `SHARES` is in or reaches the cohort within the
horizon (`Case.reached`, `reaches`), since everywhere else the sweep predicts
exactly what the trickle alone does. It was the `STRAGGLERS` sweep only until
2026-11-27, which made the set depend on the model under test (15 cases at
50%, 11 at 20%). Every share shares the cutoff's one `Rates`, computed at
`STRAGGLERS`. From 2026-07 on (2026-11-27, at 20%): 50% sweep 4.0% mean
error, gradient 4.3% with almost no bias, 20% sweep 4.6%, trickle only 5.1%;
on the 18 reached cases 50% 9.4% (0.0% bias), 20% 13.9% (+2.1%), trickle
only 17.2%. On
the full range every sweep model is badly over-optimistic, because the recent
pace at the early cutoffs still held the fast early-2026 months. The pace,
not the leftover share, is what moves the error. Re-run it when more months
arrive before changing `STRAGGLERS` or switching the report to the gradient.

It ends with the leftover share measured (`measured_passes`, `pass_report`),
the direct check on `STRAGGLERS`: for each cohort the sweep has reached, its
own count before the pass and where it levelled off. A pass starts with a fall
over `PASS_MONTHS` (3) of more than `PASS_DROP` (25%) and 200 (`falls`; one
month at a time misses the slow sweep, and 15% caught 2025-03's trickle and
rounding). `before` is the highest count in the 6 months up to it, so a slow
sweep's first months count. It has `levelled_off` once `FLOOR_MONTHS` (3) months
in a row fall by no more than 5% of `before` or 100, monthly and in all,
searching only from where the fall was seen. Windows with a missing month
(`spans`) don't count, and only a cohort's first fall does, so an early false
one would hide a later pass. Counts are only read from
`SETTLE_MONTHS` (9) after the cohort's month, past any bulge, and cohorts
under `MIN_BEFORE` (500) are left out. The range is two standard deviations
of the rounding only (each own count is two figures rounded to 100, sd about
41), and the finished passes are pooled, which narrows it. A share is final once
recorded: rerun at every earlier cutoff, none changed. Watch 2025-01 (still
falling) and 2025-02/03 as the sweep finishes with them.

The `FuzzPipeline` and `FuzzFifo` cases run 300 random inputs by default so
the suite stays a quick pre-commit gate. For a longer campaign (20k cases still runs in ~2s):

```bash
BURNDOWN_FUZZ_CASES=20000 python3 -m unittest test_burndown.FuzzPipeline
BURNDOWN_FUZZ_CASES=20000 python3 -m unittest test_burndown.FuzzFifo        # ~12s
FLPT_FUZZ_CASES=5000 python3 -m unittest test_flpt_watch.FuzzSnapshots   # ~6s
```

Mutation testing is mutmut 3, configured in [setup.cfg](setup.cfg) and run
only through [mutation.sh](mutation.sh) (runs nightly; ~17 minutes cold, ~3.5
mutants a second; mutmut keeps per-function results in the gitignored
`reports/mutants`, so a re-run after a small change only retests what
changed, and mutmut runs each mutant against only the tests that reached
it):

```bash
./mutation.sh          # incremental; per-file summary in reports/mutmut-summary.txt
./mutation.sh --cold   # discard cached results first (before quoting a baseline)
```

It mutates `burndown.py` and `flpt_watch.py`, running `test_burndown`,
`test_flpt_watch` and `test_backtest` (`backtest.py` is copied, not
mutated; `test_crap` needs lizard and tests tooling). In `flpt_watch.py` the
I/O adapters (`fetch` through `notify`) and the CLI loop (`main`) are fenced
off with `# pragma: no mutate start/end`: their tests are mocks, and a hung
loop's timeout counts as a kill. The sandbox: mutants run from
`reports/mutants`, so `__file__`-relative state (`flpt_state.json`,
`flpt_history.csv`, `flpt_failures`) resolves there; `HOME` is an empty temp
dir (so `WIDGET_PATH` and `report-error` point nowhere real); and `curl`,
`afplay` and `osascript` are stubs on `PATH` that fail. Never run bare
`mutmut run`, which has none of that. Timeouts are 30x the measured test time
plus 5s, generous on purpose.

Baseline, cold, 2026-12-23 (`record_results`, `parse_failures` and
`check_once` re-run after a test was added), on that two-file list (survivor names in
[mutation-baseline.txt](mutation-baseline.txt); compare per file and
survivors, never the composite):

| file | score | mutants | survived |
|---|---|---|---|
| burndown.py | 95.3% | 3,713 | 175 |
| flpt_watch.py | 98.3% | 465 | 8 |

No timeouts and no untested mutants. Many survivors are equivalent
(`float("INF")`, an `or "XXXX"` fallback that fails to parse the same way,
`newline=None` on macOS) or unasserted wording (`print_order`,
`parse_args` help). Real gaps worth a look:
`position` survives `level = None` and `ahead = None` (the `first_down_to`
chain across several cohorts behind the sweep isn't pinned), boundary
mutants in `sweep_chance` (`<= 0` → `<= 1`, `months <=
done` → `<`), and `target_odds`' guard (`or` → `and`) and its fallback for a
missing pace (`0.0` → `1.0`). `output_width`'s survivors are the terminal-size fallback,
which the tests can't see.

When mutation-testing this repo by patching `burndown.py` in place, disable
bytecode caching (`python3 -B`, `PYTHONDONTWRITEBYTECODE=1`) and clear
`__pycache__` between runs. Same-length edits (`== 1` -> `== 2`) leave the file
size and mtime-second unchanged, so Python silently reuses the stale `.pyc` and
every such mutant appears to survive.

The report and `--short` are pinned by
exact-text tests (added to kill text, padding and alignment mutants), so a
wording or layout change there means updating those expected strings too.

```bash
python3 flpt_watch.py          # run forever, checking hourly
python3 flpt_watch.py --once   # check once and exit (cron/testing)
./run_flpt_watch.sh            # --once, as a scheduled job should run it
```

`flpt_watch.py` fetches via `curl` (shelled out) rather than `urllib` —
Canada.ca's CDN appears to block Python's default TLS fingerprint but allows
curl's. State (last `flpt_lastupdated` seen and the latest backlog figure) is
persisted to `flpt_state.json` next to the script, which is gitignored since
it's just a local cache.

`flpt_history.csv` is the durable record (not gitignored). One row per
(feed `period`, `cohort`), both `YYYY-MM`; `period` comes from
`flpt_lastupdated`. A cohort gets a new row when its text figures or the feed
date differ from its latest row, so every published month is recorded even
when the figures are flat. Rows are append-only; the last row for a
(period, cohort) wins. An empty or missing file is seeded from `SEED_HISTORY`
(hand-recorded 2025-07 months, `observed_at` = `seed`) on the next run; to
re-seed, delete the file. Periods 2025-10 to 2026-08 (every
cohort) were backfilled on 2026-11-27 from the Wayback Machine's monthly
captures of the feed (`observed_at` = `wayback:<timestamp>`), replacing the
hand-typed rows and seeds; the captures for 2026-09 to 2026-11 matched the
watcher's rows exactly, and the only hand-typed row that didn't match
(2026-01, cohort 2025-02: 7,800, December's figure, for 6,900) was a typo.
The September 2025 capture is in an older format with no cohorts. Hand edits are fine — keep the header. `burndown`
normalises hand-typed months (`2026-9`, `2026/09`) and thousands separators,
and skips rows it can't read (a period or cohort that isn't a month, a count
that isn't a finite number >= 0), listing their line numbers above the menu.

`--once` exits:

| code | meaning |
|---|---|
| 0 | the feed was checked and the state saved, even if the history or widget couldn't be written |
| 75 | the check failed (the fetch, or anything that escaped `check_once`, `save_state` included) and was counted (`EXIT_COUNTED`) |
| other | nobody counted it: an import error, a corrupt `flpt_state.json` |

`record_results` counts failures in a row per step in the gitignored
`flpt_failures` (`{"check": n, "history": n, "widget": n}`, no file when all
are 0; until 2026-12-23 it was a bare integer, still read as `check`). From
`REPORT_AFTER_FAILURES` (3) in a row it calls `report-error` on every run,
naming the step, or at once if the count can't be saved. A failed check never
reached the other two, so it leaves their counts alone. `report-error`
throttles by the reason text, so `error_reason` keeps out file paths (the
widget's temp file has a random name). `report-error` is optional: without it
failures are only in the log. Loop mode counts and reports nothing.

An unchanged, successful run prints one line (plus the unreadable-date
warning, if any); one with a new feed date, new history rows or a failure
prints everything (`print_run`).

[run_flpt_watch.sh](run_flpt_watch.sh) runs `--once` with `$FLPT_PYTHON` if
set, else the first Python 3.10+ of `/opt/homebrew/bin/python3`,
`/usr/local/bin/python3` and `python3` (launchd's own PATH finds macOS's
3.9), and exits 1 if there's none. Where job-kit's
`~/.local/lib/job-wrapper.sh` is installed it runs as the job `flpt-watch`:
output goes to `~/Library/Logs/flpt-watch.log`, rotated at 2 MB and passed on
as `FLPT_LOG_PATH` so reports name it; 0 records a success, and no success in
12 awake hours raises a stale alert; 75 becomes `job_skip` (exit 0, no
success recorded, no second report); anything else is passed on, so
job-wrapper reports it. After each wrapped run it also calls
`ops/bin/scriptable-sync.sh` (`SCRIPTABLE_SYNC` overrides it), which deploys
`scriptable/citizenship.js` from local main when the iCloud copy differs; a
failure there is a `job_report` warning and doesn't change the exit code. Without job-wrapper it runs the watcher and passes
its output and exit code through.

The watcher runs hourly under launchd as `com.jade.flpt-watch`
(the plist is in Jade's private `ops` repo, `ops/launchd/`, symlinked into
`~/Library/LaunchAgents/`), which runs `run_flpt_watch.sh`. launchd's own
output, normally empty, goes to `~/Library/Logs/flpt-watch.launchd.log`.
After editing the plist:

```bash
launchctl bootout gui/$(id -u)/com.jade.flpt-watch; ~/Developer/ops/install-all.sh
```

### iPhone widget

`check_once` also calls `write_widget` (after history, before the state is saved, and like history a failure doesn't stop the run).
`burndown.write_widget` writes `widget_feed(DEFAULT_COHORT)` to `WIDGET_PATH`, which is
`citizenship.json` in Scriptable's iCloud folder, and skips the write when that folder doesn't exist.
The feed (version 3) holds the cohort's report cells for `WIDGET_FIELDS` (arrives, sweep ends,
leftovers half), each (`widget_row`) a label, its value as the chance by then (`22%`), and its detail
as `by` the month in `short_month` form (`by 4'28` for 2028-04); a time that's a word has
that word as its value and no detail. Until 2026-11-25 it had four rows, each a date with
its duration under it.
Since 2026-12-29 it also has `cohort`, `updated` (IRCC's date) and `urgent`
(`target_feed`'s), which are what
[scriptable/citizenship.js](scriptable/citizenship.js) now draws: the same
countdown as the Claude widget below, which iOS hides while the Claude app
requires Face ID. Of the rows it reads only the first, to see that the sweep
is here. Without `urgent` it falls back to its last good copy, then to the
`SNAPSHOT` in the script. It's installed
through a small Scriptable loader script named `Citizenship` that runs `citizenship.js` from an
iCloud Drive folder reached by a Scriptable file bookmark, so deploying is a plain copy into
that folder; macOS refuses a terminal's copy into Scriptable's own folder. The script itself
needs nothing for this, and it still reads `citizenship.json` from Scriptable's folder
(`documentsDirectory()`), which the launchd job can write. Then add a Scriptable widget on the
iPhone and pick `Citizenship`. The tests patch `burndown.WIDGET_PATH`,
so they never write to iCloud. How to change and deploy the widget:
`~/Developer/ops/docs/iphone-widgets.md`.

### Shared timeline page

`python3 burndown.py --json` prints the `--short` table as data
(`estimates_feed`: each settled cohort's `SPLIT_HEADS` cells as `when` and
`chance`, plus `period`, the highlighted `cohort`, and `updated`, IRCC's own
last-updated date from the history via `feed_updated`), and (version 2)
`model` (`model_feed`): the trickle and leftover rates, the leftovers'
half-life, their windows, the sweep's share, the recent order score pooled
across every settled cohort (`pooled_order_score`: each cohort's `OrderScore`
counts summed, then scored) and the first period, which the page's notes quote in place of
hand-written figures (`.live` spans, dotted-underlined, filled by `data-k`;
the HTML holds the last values as a fallback). It has no timestamp of
its own, so the output only changes when the figures do.
[artifact/index.html](artifact/index.html) draws it as a per-cohort timeline
(waiting, the sweep, the leftovers to their half mark), x-axis gridlines at
each January, and is published as a public claude.ai artifact
(https://claude.ai/artifact/TPdW5KacHCsxiYfxPoGm3N) with the data as its
`data.json`. [artifact/refresh.sh](artifact/refresh.sh) regenerates
`data.json.new` and prints `CHANGED`, `WIDGET` (only the iPhone widget's data
is still waiting to be published) or `UNCHANGED` against the last published
`data.json` (both gitignored); after publishing, move `.new` over it
([test_refresh.py](test_refresh.py) tests it). Only a
Claude session with the Artifact tool can publish: headless `claude -p` has
no Artifact tool, by design (Claude Code's artifacts docs, "Availability";
checked again 2026-12-26; from inside a desktop session it looks available,
because `CLAUDE_CODE_ENTRYPOINT` is inherited), so `flpt_watch.py` can't do it itself.
Instead the desktop app's daily `citizenship-artifact` scheduled task
(16:15, `~/.claude/scheduled-tasks/citizenship-artifact/SKILL.md`) runs
`refresh.sh` and publishes only on `CHANGED` or `WIDGET`; it runs while the app is open.
It publishes `data.json` alone, never `index.html`, so it can't overwrite the page.

### Claude iPhone widget

A second iPhone widget, "Citizenship Countdown", is a Claude-app Home and
Lock Screen widget (private artifact
https://claude.ai/artifact/CYSCuRaDAQnhqE46uXJspt, made from the iPhone
widget type; sources in [widget/](widget/), built and checked with the
`iphone-widget-builder` skill's `check.mjs`, whose generated files are
gitignored). Since 2026-12-29 it shows only `DEFAULT_COHORT`'s urgent cases
(those the trickle processes before the sweep arrives): the month an urgent
case has a 50% chance of having gone by, the month they have all gone (the
sweep's arrival, so 100%), and how both moved over the latest `TREND_PERIODS`
(6) feeds. `target`'s `urgent` key (`urgent_odds`, with its own `trend`)
carries them, with `share`, the percent of those waiting that are urgent: the
50% and 100% are for someone in that share, not for the whole cohort. Fed a
`data.json` without `urgent`, the widget works both months out from `arrives`
and shows no trend.
`--json` carries `target` (`target_feed`: `target_odds`, the
`print_target` sweep row's 50/75/90% months, and `trend`, the 50% month
recomputed on the history `truncate`d at each period; `backtest.truncate`
is the same function). `python3 burndown.py --iphone` cuts that to the
widget's `data.json` (`iphone_feed`, about 1 KB, stamped `at`).
`refresh.sh` writes it to `artifact/widget-new/data.json` on CHANGED (and
again, printing WIDGET, for as long as that file is still there), and
the `citizenship-artifact` task publishes that file alone to the widget
artifact, then moves it to `artifact/widget-data.json` (both gitignored).
The countdown moves to the next month by itself (a midnight timeline).

### Cohort simulation

`estimates_feed` has a `simulation` key (`simulation_feed`), drawn by the
first section of [artifact/index.html](artifact/index.html) (plain SVG, from
the same `data.json`): a stacked bar per cohort at the month on a slider
(every historical month, then projected ones through `SIM_THROUGH`, 2035-12,
and never fewer than `SIM_MONTHS` (24): `sim_months`), split into urgent,
bulge, normal ("actively processing") and difficult cases. Only a cohort's
total is observed; the split is modelled, past months too, so the page says
"estimated" and that, with counts rounded to 100, a small cohort's split is
mostly noise.

The split is by fate, from `group_shares` over the sweep's `Phases`
(`sweep_phases`: when it arrives and ends, the share `cap` it takes and how
many are `there` when it arrives; `sweep_split` reads its end from them too).
Of those still waiting at a month (negative for history): urgent are those
the trickle will process before the sweep arrives (all of them if it never
does), so they run out as it gets there; normal the `cap` of the rest the
sweep takes; difficult those it leaves (all of them once it has finished).
Until 2026-12-11 urgent was one month's trickle (1.4%, about 30 people),
invisible on the bars. Bulge comes out first: the count above `cohort_size`
before `settled_from`, or for a cohort still bulging above its latest count
(`bulge_amount`); 0 for projections.

Cohorts after the settled run (`later_cohorts`: every one with an own count,
the bulging ones too, `settled` False and starred on the page) are drawn as
well. position() gives a bulging cohort nothing to take, so `sim_positions`
treats each later one as behind the sweep: it takes all but `STRAGGLERS` of
its latest count, after the work ahead of the first later one plus what it
takes of those in between. Their latest count may still be mid-bulge, so
they're rough.

Each projected month has `chance` and `by`, in percent, per group
(`SIM_GROUPS`): the chance of being processed in that month and by its end,
counting from now (`group_hazards`, compounded in `projected_rows`). Before
the sweep arrives only the urgent go, and all of them have gone when it does
(`urgent_hazard`; until 2026-12-30 they went at the bare trickle, so the page
gave an urgent case 24% by the month its bar emptied, and disagreed with the
widget); while it's in the cohort the not urgent go at the sweep's rate
(`sweep_hazard`), difficult not at all; a cohort it has already reached has no
urgent left by that definition, so there "urgent" is the overall rate; once it has finished, everyone
still waiting is a leftover at the leftover rate. `None` (the page says "no
estimate") where there's no sweep pace (not urgent) or no measured leftover
rate (difficult). Projected totals are the latest count times what
`sweep_chance` hasn't cleared, so they never rise.

Each cohort's `odds` (`group_odds`, from `group_times`) has two dates per
group, which the page leads with above the chart: 50%, then 100% for urgent
cases ahead of the sweep (its arrival, the same months as the widget's
`urgent_odds`) and 90% for the rest, whose leftovers never reach 100%. They're
closed-form, so they run past `SIM_THROUGH`.

The feed is packed (`packed`, about a fifth of the size): per cohort,
`counts` is one `SIM_COUNTS` list per month from `from` (null for a gap) and
`chance`/`by` one `SIM_GROUPS` list per projected month; `--json` writes
compact JSON (about 120 KB, up from 30 KB before the 2035 horizon and the
later cohorts). The page defaults to 2025-07 and urgent. Its Play button
runs the slider from the month it's on and stops at the last (or when the
slider is dragged); pressed again, it pauses, and once more it resumes.
Restart plays from the first month, as Play does from the last. The speed
buttons set a month every 1.5 (Normal, the default), 4 (Slow) or 8 (Very slow)
seconds, and can be changed while it plays.

The page has four text sizes, the `--t-*` variables (13, 16, 20 and 28px); use
those rather than new ones. Chart text is 13px at any width: the simulation's
SVG is drawn at the width it's shown at (`clientWidth`, redrawn on resize), not
scaled from a fixed viewBox, which shrank its labels to about 5px on a phone.
The timeline's canvas can't read the variables, so its 13s are in the script.

The daily task publishes only the data, so after changing the page publish
`index.html` yourself. Change it here as well as in the artifact: a copy changed
only in the artifact is lost the next time this one is published.

It has no tests:
check it in a browser after changing it, with

```bash
artifact/preview.sh    # fresh data in a temp folder, http://localhost:8000
```

(also the `artifact-preview` entry in `.claude/launch.json`).

## Code structure

### flpt_watch.py

`check_once` fetches the feed, records history, saves state, and only then
beeps and notifies — in that order on purpose. History is diffed against the
CSV rather than the state, so a history failure is caught, logged to stderr
and retried on the next run on its own; letting it escape would skip
`save_state` and repeat the same notification every hour. It updates `state`
in place and returns the steps that failed, `{step: reason}`, which
`run_once` passes to `record_results`.

- `section` / `feed_text` — the feed is someone else's JSON, so every value
  read from it goes through these: a missing or non-object section becomes
  `{}`, and `null` becomes `""` (anything else non-string is `str()`'d). Keep
  that normalisation: `changed_rows` compares text, and a raw `None` would
  differ from the `""` read back from the CSV every run.
- `leading_number` / `feed_period` — the first number in a feed string, and
  the `YYYY-MM` of `flpt_lastupdated`. An unreadable date falls back to the
  current month with a warning on stderr.
- `snapshot_rows` → `changed_rows` → `append_history`, wrapped by
  `record_history`, which seeds an empty file via `seed_rows` first.

### burndown.py

History handling, ahead of the report:

- `month_key` — normalises a hand-typed month to `YYYY-MM` (or `None`).
  Periods sort as strings, so an unpadded month would otherwise reverse a
  series silently.
- `load_cohorts(path, rejected=None)` — each cohort's series, newest first,
  last row per period winning (`history_count` parses each count). Mangled
  rows' line numbers go to `rejected`, which `main()` reports with
  `warn_rejected`.
- `own_cohort` → `OwnCohort` — a cohort's own still-waiting count per period:
  the next month's cohort's people-ahead minus this one's, for periods both
  have. Single months are never shown on their own: IRCC rounds to the
  nearest 100, so one month of a ~2,000-person cohort is mostly rounding.
- `color_enabled` / `paint` — see the colour notes above. `fmt_pct` renders a
  0..1 rate; `wrap` and `stat_line` fit prose and label/value rows to the
  terminal.
- `main(argv=())` takes its arguments explicitly (`__main__` passes
  `sys.argv[1:]`) so the tests, which run under unittest's own argv, can call
  it bare.

