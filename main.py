#!/usr/bin/env python3
"""Undervisited Radar: rank the Roblox games most likely to break out.

Reads one snapshot {"snapshot_date": ..., "games": [...]} and writes
{"ranked": [ids...]}: at most 10 eligible games (visits < 25,000) most
likely to reach 100,000 visits within the next 30 days, likeliest first.

Method
------
A game breaks out when its visits over the next 30 days close the gap
100,000 - visits.  For each eligible game we estimate its current daily
level L (robust median of the last 3 active days) and its exponential
daily growth rate r (log-linear fit over the days since release), then
compute r*, the daily growth rate that would exactly close the gap in
30 days.  The score is the headroom r - r* (plus small staying-power
bonuses from the favorites ratio and the average session length, and a
maturity bonus).  Games whose growth is a one-day spike, is based
on only 1-2 days of history, or is statistically noisy are discounted:
spike days are clipped to the series median, and r is shrunk by its own
standard error (a lower confidence bound).

The week's regime is estimated from the platform itself: the median
week-over-week growth of established games (visits >= 25,000).  Viral
weeks drift up, quiet weeks drift down, no-breakout weeks weakest.
The number of picks adapts to the regime (quiet 2, normal 7, viral 10)
because the score's denominator grows with the pick count, so over-
picking in a quiet week caps the score.  In a weak/ambiguous week with
no strong candidate, the answer is the empty list: on a no-breakout
week any pick scores 0, an empty list scores 1.

Stdlib only.  Deterministic: no randomness, ties broken by game id.

I/O contract: MAKEFUN_INPUT_DIR / MAKEFUN_OUTPUT_DIR env vars (read
the single *.in file, write <same id>.out); argv[1]/argv[2] as fallback;
stdin/stdout as a last resort.
"""

import glob
import json
import math
import os
import sys

# --- tuned constants (validated on the 12 public practice snapshots) ---
SPIKE = 5.0        # a day > SPIKE * median(active days) is a spike: clipped
SHRINK = 3.0       # slope shrinkage for short histories: (n-1)/(n-1+SHRINK)
ZSE = 1.5          # subtract ZSE * (slope standard error) from the slope
RCAP = 0.20        # cap on the trusted daily growth rate
HORIZON = 30       # days over which the required rate must close the gap
WFAV = 0.2         # weight on (favorites/visits - 0.05): staying power
WSESS = 0.04       # weight on log(avg_session_min / 10), capped at 25 min: staying power
WMAT = 0.02        # weight on min(active days, 14) / 14: longer track record
THRESH = 0.015     # minimum score to be picked at all: a pick must clear
                   # positive headroom. Marginal candidates (score ~0) only
                   # dilute the result, since the score's denominator grows
                   # with the pick count, so they are left out; genuine
                   # breakouts clear this bar once the session-length
                   # term separates them from fading spikes.
T_NONE = 0.90      # regime WoW below this: no-breakout week -> empty list
T_QUIET = 0.99     # below this: quiet week -> at most 2 picks
T_NORMAL = 1.10    # below this: normal week -> at most 7 picks; else viral -> 10
GATE_W = 0.93      # ambiguous weak band: below this, require a strong candidate
GATE_SCORE = 0.02  # ...or output nothing
N_QUIET = 2
N_NORMAL = 7
N_VIRAL = 10
TARGET = 100000
ELIGIBLE = 25000


def median(xs):
    s = sorted(xs)
    n = len(s)
    if n == 0:
        return 0.0
    mid = n // 2
    if n % 2:
        return float(s[mid])
    return (s[mid - 1] + s[mid]) / 2.0


def log_slope_se(vals):
    """Slope and standard error of log(v+1) regressed on day index."""
    n = len(vals)
    if n < 2:
        return 0.0, 9.9
    ys = [math.log(v + 1.0) for v in vals]
    xs = list(range(n))
    xm = sum(xs) / n
    ym = sum(ys) / n
    sxx = sum((x - xm) ** 2 for x in xs)
    if sxx == 0:
        return 0.0, 9.9
    r = sum((x - xm) * (y - ym) for x, y in zip(xs, ys)) / sxx
    if n < 3:
        return r, 0.30  # two points: the slope is a guess, trust it little
    ssr = sum((y - (ym + r * (x - xm))) ** 2 for x, y in zip(xs, ys))
    se = math.sqrt(ssr / (n - 2) / sxx)
    return r, se


def proj30(level, rate):
    """Visits over the next 30 days if level grows at `rate` per day."""
    if level <= 0:
        return 0.0
    if rate <= 0.0:
        return level * 30.0
    g = (1.0 + rate) ** HORIZON
    return level * ((g - 1.0) / rate)


def required_rate(level, gap):
    """Daily growth rate that would exactly close `gap` in 30 days."""
    if gap <= 0:
        return -1.0
    if level <= 0:
        return 9.9
    if level * 30.0 >= gap:
        return 0.0
    lo, hi = 0.0, 1.0
    for _ in range(30):
        mid = (lo + hi) / 2.0
        if proj30(level, mid) < gap:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def game_score(g):
    """Headroom of a game's trusted growth over the rate it needs."""
    daily = g["daily_visits"]
    age = g["days_since_release"]
    act = daily[-min(age, len(daily)):] if daily else []
    n = len(act)
    med = median(act)
    if med > 0:
        clean = [v if v <= SPIKE * med else med for v in act]
    else:
        clean = list(act)
    level = median(clean[-3:])
    if level <= 0:
        level = median(clean)
    r, se = log_slope_se(clean)
    shrink = (n - 1) / (n - 1 + SHRINK) if n >= 2 else 0.0
    r_eff = r * shrink - ZSE * se
    if r_eff < 0.0:
        r_eff = 0.0
    elif r_eff > RCAP:
        r_eff = RCAP
    visits = g["visits"]
    favr = g["favorites"] / visits if visits > 0 else 0.0
    score = r_eff - required_rate(level, TARGET - visits)
    score += WFAV * (favr - 0.05)
    score += WMAT * min(n, 14) / 14.0
    sess = g.get("avg_session_min") or 0.0
    if sess > 0:
        # Longer average sessions mean a stickier game: its growth is
        # more likely to sustain over 30 days. Breakouts average
        # ~17 min vs ~14 for other eligible games; short-session
        # games (3-6 min) spike and fade. Log scale, capped at 25 min
        # so an extreme session length cannot dominate the score.
        score += WSESS * math.log(min(sess, 25.0) / 10.0)
    return score


def regime_wow(games):
    """Median week-over-week growth of established games (>= 25k visits)."""
    wows = []
    for g in games:
        d = g["daily_visits"]
        if g["visits"] >= ELIGIBLE and len(d) >= 14:
            prior = sum(d[:7]) / 7.0
            recent = sum(d[7:]) / 7.0
            if prior > 0:
                wows.append(recent / prior)
    return median(wows) if wows else 1.0


def rank(snapshot):
    games = snapshot.get("games", [])
    scored = []
    for g in games:
        if g["visits"] < ELIGIBLE:
            scored.append((game_score(g), g["id"]))
    scored.sort(key=lambda t: (-t[0], t[1]))
    if not scored:
        return []
    w = regime_wow(games)
    if w < T_NONE or (w < GATE_W and scored[0][0] < GATE_SCORE):
        return []
    if w < T_QUIET:
        limit = N_QUIET
    elif w < T_NORMAL:
        limit = N_NORMAL
    else:
        limit = N_VIRAL
    return [gid for s, gid in scored[:limit] if s > THRESH]


def main():
    in_dir = os.environ.get("MAKEFUN_INPUT_DIR")
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR")
    data = None
    out_path = None
    if in_dir and out_dir:
        ins = sorted(glob.glob(os.path.join(in_dir, "*.in")))
        if ins:
            with open(ins[0], "r", encoding="utf-8") as f:
                data = json.load(f)
            stem = os.path.splitext(os.path.basename(ins[0]))[0]
            out_path = os.path.join(out_dir, stem + ".out")
    if data is None and len(sys.argv) >= 3:
        with open(sys.argv[1], "r", encoding="utf-8") as f:
            data = json.load(f)
        out_path = sys.argv[2]
    if data is None and len(sys.argv) == 2:
        with open(sys.argv[1], "r", encoding="utf-8") as f:
            data = json.load(f)
    if data is None:
        data = json.load(sys.stdin)
    picks = rank(data)
    text = json.dumps({"ranked": picks}, separators=(",", ":")) + "\n"
    if out_path:
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
