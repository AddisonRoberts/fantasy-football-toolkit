# Scoring tools

### Measured role — `scoring usage`

Snaps and targets that **actually happened**, from Sleeper's season stats — free, no
auth, same feed everything else here uses. It exists because the season board is
structurally blind in September: six days after week 1, Devaughn Vele was the most-added
player in fantasy with 1.38M claims and the board still had him at VOR −64, unmoved.
That is correct behaviour for a season forecast and useless for the only question that
matters early — **whose role is bigger than anyone expected?**

**Opportunity, not production.** A target is charged to a player whether he catches it
or not, so targets separate role from touchdown luck. Two week-1 lines make the case:

| | targets | target share | snap share | PPR |
|---|---:|---:|---:|---:|
| Isaiah Likely | 8 | 29% | **49%** | 27.8 |
| Harold Fannin | 3 | 14% | **82%** | 4.1 |

Both are "the starting tight end". One is on the field to catch passes and one is on
the field to block, and points alone took a week to say so. `blocking_tell` flags the
pattern — high snaps, low targets — because it is the one that reads as a role and
is not one.

**Ranked on opportunity share centred on the position's own median.** This is the same
trap `scoring/upside.py` documents, and the first build fell straight into it: raw
opportunity share puts targets and carries over the team's total of both, so a
receiver's number is diluted by every handoff his team makes — a 25%-target-share WR
scores ~14% while a committee back clears 20% on carries alone. Ranked raw it returned
three running backs and no receivers. Centre it, or it measures the position.

**Efficiency is never in the sort**, and the sample warning is printed every run: snap
share stabilises within a few weeks, target share takes longer, yards-per-target barely
stabilises within a season. Read it as "look at him", never as a projection. Nothing
here feeds the board's ordering.

### Rest-of-season consensus — `scoring/ros.py`

`FantasyPros_2026_Ros_ALL_Rankings.csv`, dropped in `Weekly Rankings/Week N/`. It is the
only ranking horizon that matches the question a **trade** asks: weekly ECR answers "who
starts Sunday", season VOR answers "who was worth more in August", and neither is "who
is worth more from today to the end of the year".

**It is genuinely independent, unlike the weekly rank.** `weekly.py` scales every
projection by `fp_proj / sleeper_ppr` from the weekly export, so weekly rank and weekly
projection are entangled by construction and their agreement proves little. Nothing here
feeds the ROS list and it feeds nothing, so when it disagrees with a VOR built from
Sleeper's feed, the disagreement is information.

Two columns nothing else supplies:

- **`SOS PLAYOFFS`** (1-5 stars, weeks 15-17). League B is winner-take-all and
  League C runs two-week playoff matchups, so a brutal playoff schedule is worth real
  points in both. David Montgomery grades **1 out of 5** — that alone reshapes a trade
  that looked clean on season totals.
- **`ECR VS. ADP`** — how far consensus has moved a player since draft season. A large
  positive is a warning that the market has *already* corrected and you are buying after
  the news. Parker Washington at **+19** and Denzel Boston at **+58** are both that.

**The file format broke the weekly loader and that is worth remembering.** It has no
position in its filename — the position lives in a `POS` column as "RB1" — so
`re.search(r"_(QB|RB|WR|TE|K)_", ...).group(1)` raised AttributeError and took the whole
weekly board down the moment it was dropped in. `weekly.load_weekly_ranks` now skips
recognised non-weekly exports (`_Ros_`, `_ALL_`, dynasty, rookie, best-ball) and still
RAISES on anything genuinely unrecognised, per the rule that a silently ignored export
looks identical to no export at all.

### Did the projections work? — `scoring calibrate`

Scores completed weeks' projections against what players actually scored, under the
league's own rules. Sleeper reports per-player weekly points, so this costs nothing and
it is the only thing that can tell you what a projected edge is worth.

**Week 1, League B, 149 rostered player-weeks projected above 3 points:**

| | bias | mean abs err | median abs err |
|---|---:|---:|---:|
| matchup-adjusted | +0.34 | **6.50** | 5.62 |
| matchup-blind (`base`) | +0.28 | **6.41** | 5.77 |

Two things follow, and the second is uncomfortable.

**The error bar dwarfs the edges the tool acts on.** `MEANINGFUL_UPGRADE` and
`CLOSE_CALL` are both 1.5, chosen as plausible noise floors before any outcome existed.
The measured mean absolute error is **6.5 points per player**, so the gap between two
independent projections carries roughly 9 points of noise. A "+2.4 this week" upgrade is
not a small edge, it is indistinguishable from nothing. Present weekly gaps of a few
points as coin flips regardless of what the board prints — the same discipline already
applied to `close_calls`, extended to the waiver lists where it is currently missing.

**DECIDED 2026-10-13: the matchup adjustment is OFF for lineups.** Through week 5 it
never beat the matchup-blind base in either league: League B 5.96 vs 5.91 mean absolute
error over 713 player-weeks, League A 6.54 vs 6.49 over 693. `weekly.APPLY_MATCHUP = False`.
The FantasyPros ratio is still computed and kept on every record (`matchup`,
`matchup_proj`, `fp_proj`), and `calibrate` still asks for it (`apply_matchup=True`), so
a better matchup source can be tested with one flag. The board prints `FP <pts>` beside
each starter instead of a multiplier. "Matchup flips this" no longer fires. The original
week-1 reasoning follows, for the record.

**The matchup adjustment has not yet earned its place.** It came out 0.09 points
*worse* on mean absolute error and 0.15 better on median — i.e. indistinguishable.
`weekly.py` justifies it on residual clustering by defense measured in the *inputs*,
which is real but is not the same claim as improving accuracy against *outcomes*. One
week is roughly 150 player-weeks against enormous per-player variance, so this is not
evidence against the adjustment either. **Re-run it every week and let it accumulate.**
If it has not separated from the baseline by week 6, drop it.

Bias by position after week 1 (small samples, listed to be watched, not acted on): QB
+1.54, RB +1.86, DEF +0.99, TE +0.19, WR −0.91, K −1.44.

### Scoring overrides — when the league and the platform disagree

`leagues/scoring/overrides/<slug>.json` holds scoring the league has agreed but the
platform has not applied. It is layered on top of the live settings and **announced in a
banner on every board that uses it** — an override contradicts the authoritative source,
so it must never apply silently.

**None are currently active.** The League A `pass_td = 6` override was removed on 2026-08-17:
Sleeper now reports 6.0 itself, so the platform and the league agree and the override had
become a no-op (verified — board output was byte-identical with and without it).

Two things to remember for the next one. First, while an override is live `sleeper drift`
will **not** flag it — the snapshot and the platform agree with each other; it is the
*league* that has moved, which is invisible to a diff. The signal that it can be retired
is drift firing *later*, when the platform finally catches up. Second, and more
importantly, **the platform scores real games by its own settings**. An override fixes
this project's math, not the league's. Say so when it comes up.

### Numbers that are estimated, not projected

The projections feed's `rush_fd` / `rec_fd` / `pass_fd` fields are **wrong** — `rec_fd`
projects at 123% of receptions, which is impossible. League A scores rushing first downs, so
this matters there and only there.

`scoring/corrections.py` estimates them from 2025 per-player conversion rates, shrunk to
position means. **Say "estimated" when a League A recommendation turns on first downs.** The
board prints the disclosure; don't drop it when summarizing.
