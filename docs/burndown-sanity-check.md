# Burndown sanity check: model vs "2025 queue ÷ monthly rate"

Data as of feed period **2026-12** (IRCC updated December 7, 2026). Every figure
below changes when the watcher appends data. Model output is quoted from
`.venv/bin/python burndown.py --durations` and `--json` run on that data, not
recomputed by hand. Written without fetching the post; "400 a month" and "44
months" are Jade's summary of it.

## Verdict

- **The current approach holds, and I recommend no model change.** It answers a
  different question from the post's. Queue ÷ rate asks when the *whole* 2025
  cohort is done. The model asks when *a given application month* is processed,
  including a long tail of leftovers that one division cannot show.
- **The 44 months can be roughly reconciled, but only by assuming numbers.** The
  local data gives a 2025 queue of about **21,100** (derived). 17,600 is only
  the guess 400 × 44, not a figure from the data. 21,100 ÷ 400 is 53 months. At
  the model's own pace of 232 a month it is 91 months. 400 a month does not
  match any rate in this repository (see below), and I can't tell whether the
  post counts people or files, or only 2025.
- **Where the two agree:** both put the tail of the 2025 cohort years away. The
  model says 2025-07 has a 24% chance of being processed when the sweep arrives
  (1y 8m), 86% when it ends (2y 2m), and 90% in 2y 10m. A single average hides
  that most of the wait is leftovers clearing at about 4% a month.
- **Recommended, not done (out of scope):**
  1. Show a 2025 whole-cohort total as a sanity line in the report, with a range.
  2. Re-run `backtest.py` as months arrive before switching the held 3-month
     pace to the gradient model.
  3. Keep reporting ranges. Long-range times move about 1:1 with the assumed rate.

## Current model output (2026-12, cohort 2025-07)

Latest data period 2026-12. Pace, trickle, leftover rate and sweep share are as
printed (`--durations` text and `--json` `model` block agree).

| Item | Value |
|---|---|
| People ahead of 2025-07 | 8,500 (2,100 of them its own, still waiting) |
| To sweep before it reaches 2025-07 | 5,360 |
| Sweep pace (last 3 months, net of trickle) | 232 files/month |
| Trickle (last 3 months) | 1.4%/month of every cohort |
| Leftover rate (last 6 months) | 4.1%/month (half left after 17 months) |
| Sweep share (`sweep_share`) | 80% (it clears 80% of a cohort, leaves 20%) |
| Order score ("% fifo", `fifo_score`) | 0.32 JSON; 0.40 over 3 months and 0.31 over 6 in the text |

| 2025-07 | arrives | 50% | 75% | 90% |
|---|---|---|---|---|
| no sweep (trickle only) | - | 4y 3m | 8y 6m | 14y 1m |
| sweep, recent 3 mo | 1y 8m | 1y 10m | 2y 1m | 2y 10m |

Estimates row for 2025-07: arrives 1y 8m (24% chance processed by then), sweep
ends 2y 2m (86%), half of leftovers 3y 6m (93%). JSON dates: 2028-08, 2029-02,
2030-06.

Other 2025 cohorts (arrives / sweep ends): 2025-01 now / 1m, 2025-03 now / 4m,
2025-06 1y 4m / 1y 8m, 2025-09 2y 7m / 3y 1m, 2025-12 3y 11m / 4y 2m.

## Queue ÷ rate comparison

### 2025 queue (derived, not published)

The sum of `own_cohort(...).waiting` for 2025-01 to 2025-12, from the
`waiting` column of the report. IRCC publishes only people ahead, rounded to
100.

| 2025-01 | 02 | 03 | 04 | 05 | 06 | 07 | 08 | 09 | 10 | 11 | 12 | **Total** |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 500 | 900 | 1,200 | 1,600 | 1,400 | 1,500 | 2,100 | 2,500 | 2,700 | 2,500 | 2,400 | 1,800 | **21,100** |

- Rounding: each own count is a difference of two rounded numbers, so about
  ±50 each at worst (about ±29 typical), roughly ±100 typical and ±600 worst
  case in total. The honest range is about 20,500 to 21,700.
- Unsettled or missing months: none. All twelve are settled in 2026-12, but the
  late-2025 ones (C-3 bulge) only settled recently, so their counts are
  post-bulge values. The bulge is real (see `CLAUDE.md`), so I did not exclude
  them.
- Cross-check: people ahead of 2025-12 is 20,700 (`earlier` 1,400 plus 2025-01
  to 2025-11 own counts of 19,300). Add 2025-12's own 1,800 and you get 22,500
  for the whole queue to the end of 2025 including pre-2025 people. Take the
  1,400 off and you get 21,100 again, matching the table. Both figures are well
  above 17,600.
- 17,600 is an inference (400 × 44). It is about 3,500 below the derived queue,
  which is beyond the rounding. The post may have used a different date, a
  smaller scope (for example people, not files), or a stale queue. I can't tell
  which.

### Rate

- **Model sweep pace: 232 a month** (a net drop beyond the trickle, last 3
  months). This is the sweep alone, for the settled cohorts.
- **Live net drop in people ahead of 2025-12** (20,700 now): 22,400 in 2026-09,
  so about 570 a month over 3 months; 23,500 in 2026-06, about 470 a month over
  6; 28,200 in 2026-03, about 830 a month over 9. That figure covers pre-2025
  people plus 2025-01 to 2025-11, a different scope from "2025 only", and it is
  a net count including whatever IRCC removes.
- 400 a month sits inside that range of live net rates and above the sweep
  pace. So the two are not obviously in conflict. The unit and scope question
  (people or files, 2025 only or the whole queue, gross or net) is unresolved
  and the data can't settle it, so I don't call it a disagreement.
- IRCC's own text for the same period says "2 months left" for 2025-07 and "5
  months left" for 2025-12. That doesn't fit either the model or the post.
  Whatever it measures, it is not this queue ÷ rate, and I can't explain it from
  the data.

## How the model handles each issue

| Issue | In the model | Differs from the post's assumption |
|---|---|---|
| Pre-2025 cases ahead | The `earlier` row (1,400 waiting, clearing 4.4% a month) is the tail before `SUMMARY_FROM`. It is counted in the leftover rate and in the sweep's work ahead. | A 2025-only division ignores people ahead of the cohort. |
| Rate rising over time | Report holds the recent 3-month pace constant. `backtest.py` has a gradient model (`gradient_cleared`, rate rising as the queue ahead drains). | A constant 400 assumes no change. |
| Out-of-order processing | `OrderScore`, shown as "% fifo": 0.40 over 3 months, 0.31 over 6, for 2025-07. Between random and oldest-first. | One division assumes the order doesn't matter. It decides who is left over. |
| Net versus gross | Only the net drop in people ahead is observable. | Data can't show gross. |
| Withdrawals, refusals | Invisible. A withdrawal looks like a processed file. | The data can't separate them. |
| Reporting lag | None modelled. Counts change when IRCC refreshes (period 2026-12 is as of December 7). | A cohort's figure can be a month stale. |

- **Rising rate:** the backtest from 2026-07 (`CLAUDE.md`) has 50% sweep 4.0%
  mean error, gradient 4.3% with almost no bias, 20% sweep 4.6%, trickle only
  5.1%. On the 18 cases where the sweep reaches the cohort: 50% 9.4%, 20% 13.9%,
  trickle only 17.2%. Over the full range every sweep model is over-optimistic
  because early cutoffs held the fast early-2026 months. The horizons are 1 to 6
  months, so every long-range number here, including all times past about half
  a year, is extrapolation.
- **Net versus gross, withdrawals, refusals, lag:** the figures are net drops in
  people ahead, rounded to 100. A drop can be a decision (approved or refused),
  a withdrawal, or an IRCC data correction, and the feed can't tell them apart.
  Later applicants never appear in a cohort's people ahead. The model is
  therefore a net clearance model. A gross rate would be higher, and any
  withdrawals inflate "processed". I can't quantify any of these.

## Sensitivity: months = queue ÷ monthly rate

Rates: 100 to 200 (around the model's pace), 232 (model sweep pace), 400 (the
post), about 570 (live 3-month net drop in people ahead of 2025-12). Queues:
21,100 (derived) and 17,600 (400 × 44, an inference).

| Monthly rate | 21,100 | 17,600 |
|---|---|---|
| 100 | 211 | 176 |
| 150 | 141 | 117 |
| 200 | 106 | 88 |
| 232 (model) | 91 | 76 |
| 400 (post) | 53 | 44 |
| ~570 (live net) | 37 | 31 |

Only the 17,600 / 400 cell reproduces the post's 44. Months scale inversely
with the rate, so the plausible spread here is roughly 31 to 211 months. Treat
anything within that as the same finding: a single division is a very wide
range, and a per-cohort model gives better information. Not a recommendation to
use any one cell.

## What this check cannot say

- I never saw the post's data or reasoning.
- 2025 gross throughput, withdrawals, refusals and intake are not in the data.
- About 15 monthly snapshots exist (2025-10 to 2026-12), so no rate for the 2025
  cohort alone can be isolated, and I have not forced one.
