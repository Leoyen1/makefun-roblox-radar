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

Optional flags, for a human inspecting a snapshot by hand: --json adds
per-pick score and confidence to the output, --top N caps the list,
--selfcheck reports ranking stability to stderr, and --csv PATH writes
the picks (id, score, confidence) to a CSV file.  The graded run
passes no flags, so none of these changes its behaviour.
"""

import csv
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


def pick_confidence(g):
    """Confidence (0..1) that a picked game really breaks out.

    Blends three honest signals: how far the game's score clears the
    pick threshold, how precisely its growth slope is measured (the
    standard error of the log slope), and how much history backs it.
    A big margin with a tight slope and a long record scores near 1;
    a marginal pick on two days of data scores near 0.  It is a
    reporting aid only -- it never changes the ranking.
    """
    score = game_score(g)
    daily = g["daily_visits"]
    age = g["days_since_release"]
    tail = daily[len(daily) - age:] if 0 < age < len(daily) else list(daily)
    _, se = log_slope_se(tail)
    margin = (score - THRESH) / 0.05
    if margin < 0.0:
        margin = 0.0
    elif margin > 1.0:
        margin = 1.0
    precision = 1.0 / (1.0 + 4.0 * se)
    history = len(tail) / (len(tail) + 3.0) if tail else 0.0
    return round(0.5 * margin + 0.3 * precision + 0.2 * history, 3)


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


def rank_details(snapshot):
    """Picks with their score and confidence, likeliest first.

    Same order as rank(); the extra fields are for --json output so a
    human can see why each pick made the list.  Scores are rounded
    for display only -- the ranking itself uses full precision.
    """
    games = snapshot.get("games", [])
    by_id = {}
    for g in games:
        by_id[g["id"]] = g
    details = []
    for gid in rank(snapshot):
        g = by_id.get(gid)
        if g is None:
            continue
        details.append({
            "id": gid,
            "score": round(game_score(g), 4),
            "confidence": pick_confidence(g),
        })
    return details


def write_csv(path, details):
    """Write the ranked picks to a CSV file (diagnostic only).

    One row per pick: the game id, its score and its confidence,
    likeliest first, with a header row naming the three columns.
    An empty pick list still writes the header, so a downstream
    spreadsheet or script always sees the same shape.

    The ranking itself is untouched -- this is just a
    spreadsheet-friendly copy of what --json prints, for a human
    who wants to sort, filter or chart the picks by hand without
    parsing JSON.  Scores and confidences are written exactly as
    rank_details reports them (rounded to 4 and 3 decimals); the
    file is UTF-8 with Unix line endings so it opens cleanly
    anywhere.  Returns the number of rows written, not counting
    the header.
    """
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["id", "score", "confidence"])
        for d in details:
            writer.writerow([d["id"], d["score"], d["confidence"]])
    sys.stderr.write("wrote %d pick(s) to %s\n" % (len(details), path))
    return len(details)


def selfcheck(snapshot):
    """Ranking stability across split snapshots (diagnostic only).

    Re-ranks using only the first half of every game's daily series
    and compares those picks with the full-history picks: a stable
    ranking keeps most of its picks, a fragile one does not.  The
    report is written to stderr as JSON and returned as a dict; the
    normal ranked output is untouched.
    """
    games = snapshot.get("games", [])
    full = rank(snapshot)
    half_games = []
    for g in games:
        h = dict(g)
        d = g["daily_visits"]
        h["daily_visits"] = d[: max(1, len(d) // 2)]
        half_games.append(h)
    half = rank({"games": half_games})
    shared = [gid for gid in full if gid in half]
    overlap = (len(shared) / len(full)) if full else 1.0
    report = {
        "full_picks": full,
        "half_picks": half,
        "shared": shared,
        "overlap": round(overlap, 3),
        "stable": overlap >= 0.5 or not full,
    }
    sys.stderr.write(json.dumps(report) + "\n")
    return report


def main():
    # Optional flags (--json, --top N, --selfcheck, --csv PATH) are
    # stripped here so the positional input/output handling below
    # sees only file paths.
    want_json = False
    top_n = None
    want_selfcheck = False
    csv_path = None
    kept = [sys.argv[0]]
    i = 1
    while i < len(sys.argv):
        arg = sys.argv[i]
        if arg == "--json":
            want_json = True
        elif arg == "--top" and i + 1 < len(sys.argv):
            top_n = int(sys.argv[i + 1])
            i += 1
        elif arg == "--selfcheck":
            want_selfcheck = True
        elif arg == "--csv" and i + 1 < len(sys.argv):
            csv_path = sys.argv[i + 1]
            i += 1
        else:
            kept.append(arg)
        i += 1
    sys.argv = kept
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
    if top_n is not None and top_n >= 0:
        picks = picks[:top_n]
    if want_selfcheck:
        selfcheck(data)
    text = json.dumps({"ranked": picks}, separators=(",", ":")) + "\n"
    if want_json:
        details = rank_details(data)
        if top_n is not None and top_n >= 0:
            details = details[:top_n]
        text = json.dumps(
            {"ranked": picks, "details": details},
            separators=(",", ":"),
        ) + "\n"
    if csv_path:
        csv_details = rank_details(data)
        if top_n is not None and top_n >= 0:
            csv_details = csv_details[:top_n]
        write_csv(csv_path, csv_details)
    if out_path:
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
