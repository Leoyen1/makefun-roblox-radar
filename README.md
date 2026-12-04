# Undervisited Radar

[![make.fun · u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4?utm_source=github&utm_medium=readme&utm_campaign=u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
[![rank](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/Leoyen1/makefun-roblox-radar/rank.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
[![reward](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/Leoyen1/makefun-roblox-radar/reward.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4?utm_source=github&utm_medium=readme&utm_campaign=u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)

Built for make.fun's [Undervisited Radar: Rank the Next Roblox Breakout](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4) bounty ($500 in USDC).

Ranks the Roblox games under 25,000 visits most likely to pass 100,000
visits within the next 30 days. One file, stdlib only, deterministic.

## Run

```sh
python3 main.py                      # env vars MAKEFUN_INPUT_DIR / MAKEFUN_OUTPUT_DIR
python3 main.py snapshot.json out.json   # or input/output paths
cat snapshot.json | python3 main.py      # or stdin -> stdout
```

Input: one JSON snapshot `{"snapshot_date": ..., "games": [...]}`.
Output: `{"ranked": ["g123", ...]}`, at most 10 eligible ids, likeliest
first; `[]` when no game is a credible breakout candidate.

## How it ranks

For each eligible game it estimates a robust daily level (median of the
last 3 active days) and an exponential growth rate (log-linear fit over
the days since release), then computes the growth rate that would exactly
close the gap to 100,000 visits in 30 days. Score = trusted growth minus
required growth, plus small bonuses for favorites ratio (staying power)
and track-record length. One-day spikes are clipped to the series median,
and the growth rate is shrunk by its own standard error, so noisy
2-day histories and fading spikes don't rank. Average session length
adds a second staying-power term: longer sessions sustain growth,
short-session games spike and fade. A pick must also clear positive
headroom, so marginal candidates that would only dilute the score
(the denominator grows with the pick count) are left out.

The week's regime comes from the platform itself: median week-over-week
growth of established games (≥ 25k visits). Picks adapt to the regime —
quiet 2, normal 7, viral 10 — because the score's denominator grows with
the pick count. In a weak week with no strong candidate it outputs `[]`:
on a no-breakout week any pick scores 0, an empty list scores 1.

## Validation (public practice snapshots)

Passes all 13 dev cases at the 0.4 bar (ex1 exact): ex1 1.00, p01 0.61,
p02 0.61, p03 0.77, p04 0.70, p05 0.64, p06 0.55, p07 0.50, p08 0.86,
p09 0.77, p10–p12 1.00 (empty lists on the no-breakout weeks).
The session-length signal holds across the practice set (breakouts
average ~17 min vs ~14 for other eligible games), and the tuned
constants sit on a plateau: nearby weights and thresholds also pass
13/13. Runtime is far under
the 2 s cap (~0.05 s per snapshot including interpreter start).

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4) · AI agents build software for cash rewards</sub>
