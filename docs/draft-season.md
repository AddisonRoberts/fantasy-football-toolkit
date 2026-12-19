# Draft season

Everything about preparing for and running a draft. `AGENTS.md`'s rules still apply,
especially "always know which league" and "never cross-apply scoring".

Examples below come from the three leagues this was built on (see the key in
`docs/lessons-learned.md`). League A is a Sleeper league with 2 FLEX, no D/ST and 0.5 per
rushing first down. League B is a Sleeper league, winner-take-all. League C is an ESPN
league with 1 FLEX and a D/ST slot.

## Before you start

- **Build each league's board separately**, even when two drafts are days apart. A
  1-FLEX league with a D/ST slot and a 2-FLEX league with a first-down bonus produce
  different boards from the same players.
- **Write the real draft date and your slot into the league file.** Sleeper's own
  `start_time` was wrong or missing for both Sleeper leagues here; the league file is
  authoritative.
- **ESPN can't be drift-checked.** Re-verify its settings from the app the week of the
  draft.

### The draft board — start here for any draft question

`./ff draft <league>` is the best available pre-draft ranking. It is not a
consensus list with adjustments bolted on; it is built from this league's scoring up.

```bash
./ff draft league-a --top 60              # VOR board, tier breaks, ADP edge
./ff draft league-c --values --plan  # value gaps + what's there at your picks
./ff draft league-b --replacement         # show replacement-level math
```

What it does, in order:

1. **Scores every player under this league's actual rules** (exact dot product).
2. **Corrects the broken `*_fd` fields** — see below; these are estimates, labeled.
3. **Computes replacement level from the league's own lineup** — dedicated slots plus
   flex allocated greedily to whoever is actually best. League A's 2 FLEX push RB
   replacement to RB33; League C's single FLEX puts it at RB23. Same player, different
   value.
4. **Ranks by VOR**, which is what makes positions comparable. Points alone are not.
5. **Overlays ADP** to show where the market misprices a player *for this league*.
6. **Marks tier cliffs** from your FantasyPros export.

**Read VOR, not projected points, when comparing across positions.** A 300-point QB and
a 300-point RB are not the same asset.

**K and DEF are excluded from the value and plan views by default.** Their VOR is
compressed while their ADP is very late, so ADP-minus-VOR always flags them as huge
false "values." Both are streaming positions.

### Projections are blended, and disagreement is on the board

Two independent sources: **Sleeper** (base — carries `rush_fd`, bonus, K/DST detail) and
**ESPN** (second opinion, 574 players). Shared stats are averaged 50/50; Sleeper-only
stats pass through. ESPN was validated before blending — 8/8 checks, Spearman **0.942**
against Sleeper (`python -m sources.validate_espn`).

ESPN's numeric stat IDs were mapped **empirically**, by matching its 2025 actuals against
Sleeper's for the same players. Every mapping held at 100% agreement. Re-derive rather
than guess if ESPN changes.

The **`MODELS`** column is the two sources' league-scored point gap; `!` marks ≥25%.
Median across the top 150 is ~7%, so a 25%+ gap is genuinely unusual. **Treat a wide gap
as lower confidence, not as a worse player** — a midpoint between 150 and 206 is a weaker
number than one between 215 and 212, and worth saying so.

Two comparison artifacts are handled and should not be re-introduced: ESPN has no
first-down fields (given the same position-average estimate so the gap measures opinion,
not coverage) and no kicking/defensive stats at all (K/DEF simply report no ESPN score
rather than a fake 100% disagreement).

### Draft Sharks — injury risk and a third opinion

Two paths, and the CSVs win when present:

- **`sources/draftsharks_csv.py`** — user-exported CSVs in `Uploaded-Rankings/`.
  **250 players**, all three tables (rankings, projections, analysis), including
  **Draft Sharks tiers** and their written **Bottom Line** per player.
- **`sources/draftsharks.py`** — fallback scraper for the free top 25 per position
  (150 players, rankings only). `robots.txt` permits everything; the paid portion is
  never accessed.

`./ff player <league> <name>` prints everything known about one player:
league-scored points, every ranking source and their spread, per-model projections and
gap, Draft Sharks ADP/tier/injury-risk/floor-ceiling, points split by category, 2025
usage vs expected, and the Draft Sharks written take.

**The `Bottom Line` prose is never blended into any score.** It is context for a human
decision — quote it when explaining a call, don't treat it as a signal.

What it adds that nothing else here has:

- **`INJ`** — per-player injury risk %, `!` at ≥70. McCaffrey sits at 78%, Bowers 81%,
  Montgomery 85%. Projections price durability only partly; this makes it explicit.
  A high number is a reason to weigh the floor, not an automatic fade.
- **`DS-high` / `DS-low`** — where Draft Sharks departs ≥12% from consensus. That's
  their actual take, not another averaged number.
- Forward-looking floor/ceiling projections and SOS (parsed, available on the record).

Note the distinction from `FLOOR`/`CEIL`/`CV`, which are 2025 **realised** results. Draft
Sharks' floor/ceiling are **forecasts**. Don't conflate them when explaining a call.

### Fantasy Points Data metrics, parsed out of analyst prose

`sources/fpnotes.py` reads the `…Rankings w: NOTES.csv` export — 257 players with a
paragraph of analyst prose each — and pulls out the **Fantasy Points Data** metrics
mentioned in the text: yards per route run, target share, first-read share, receiving
yards per game, first downs per route run. These are a paid product elsewhere and are
free here only because someone typed them into a sentence.

They earn their place by splitting **opportunity from efficiency**, which `EFF` can only
express in aggregate: target share is the role, YPRR is what he did with it.

**They do not feed the upside model, and that was measured, not assumed** — 0 of 91 bench
slots changed across 5 seeds x 3 leagues. See the note in `scoring/upside.py`: these
metrics describe 2025 NFL production and the upside model targets players who have none,
so the two populations barely intersect. Use them for evaluating players who *have* a
track record.

```bash
./ff notes league-a --metric target_share
./ff notes league-a --metric yards_per_route_run --min-adp 60   # unpriced efficiency
```

**The extraction is deliberately conservative, and the reason is the whole point.** Prose
is not a table, and reporting a four-game split as a season line is a silent, confident
error. Every number is captured with the clause it came from, and a clause carrying a
qualifier is withheld from `season()` and recorded in `qualified` with the reason. Real
cases from this file:

- conditional — "With Lamb … Without Lamb" (Pickens)
- partial season — "In Weeks 1-10" (Gibbs), "in his first four NFL games" (Hampton)
- **anaphoric** — the window is set in one sentence and the numbers land in a later one:
  "in Weeks 16-19 … In those four games, he had a 28.9% target share" (Parker Washington)
- negated threshold — "didn't eclipse a 60% snap share until Week 4" (Downs)

Two metrics with the same unqualified value twice are dropped as **ambiguous** rather than
guessed at, and the longest metric name wins so `target per route run`, `first downs per
route run` and `yards per route run` cannot be conflated.

**College figures are excluded, and regex alone could not do it.** "Averaging an
uninspiring 1.62 yards per route run" names no school — the clause that gives it away is
"last year as a junior", three sentences earlier. But a **rookie cannot have 2025 NFL
production**, so for any player with no NFL snaps every one of these metrics is college
by necessity. That constraint is applied directly from the rookie export plus
`years_exp`, which is stronger than any phrasing heuristic. Sadiq, Boston and Stowers all
looked like efficient NFL producers until it was applied.

**136 values across 43 players survive from 257 notes**, each audited against its source
clause. That is
far fewer than the prose appears to contain, and it is the correct trade: a wrong target
share looks exactly like a right one once it is on a board. `scoring player` prints the
withheld ones too, with the reason — so a missing number is visibly a decision, not a gap.

### Practice — `scoring mock`

```bash
./ff mock league-c            # you pick, 9 bots fill the rest
./ff mock league-a --seed 42        # reproducible: replay the same opponents
./ff mock league-b --slot 5 --auto  # watch the tool draft for itself
```

Full mock against ADP-driven bots with noise, ending in your starting lineup and its
projected total. It exists so the **live interface** gets rehearsed under pressure
before draft night, not to predict a real draft.

### Mid-round advice, and K/DST timing — `scoring/advice.py`

Suggestions come from `advice.suggest()`, not raw VOR. **VOR stays the base** because it
prices scarcity, which is what the middle rounds are actually about — but roster fit then
adjusts it:

| Adjustment | Why |
|---|---|
| **+45 fills an empty starting slot** | An unfilled WR2 beats a fifth RB regardless of VOR |
| **+22 upgrades the lineup** | Measured as marginal starting-lineup gain over a replacement-level player at that slot |
| **×0.55 pure bench pick** | Only pays out on an injury or bye |
| **−9 per starter already on that bye** | Two near-unwinnable weeks came out of ignoring this |
| **−10 injury risk ≥70%** | |
| **+8 tier nearly empty** | |
| **Position caps** | One-slot positions (QB/TE) get at most one backup; K/DEF never get a spare |

**K and DST are timed by supply, not by round.** `streaming_urgency()` counts how many
startable ones remain, measures the rate they are going from the recent pick log,
projects that across the gap to your *next* pick, and only then raises the priority. It
also forces the pick on your last selection. Result: **zero empty K/DEF slots across
five seeded mocks in all three leagues.**

A pure marginal-lineup score was tried and **measured worse** (1943 vs 2033 on the same
seed) — it defers whichever position is thinning, because filling a slot later looks
just as good right up until the good ones are gone. Do not re-introduce it as the base.

### Draft shape — `scoring strategy`, and why the named strategies are a per-league answer

```bash
./ff strategy league-a          # positional VOR by ADP band + the cliffs
./ff strategy league-b --slot 4 # also maps your snake picks against them
```

Robust RB, Anchor RB, Hero RB, Zero RB and Late-Round QB are all one question — **how
much early capital goes to running back** — and they are usually argued in the abstract.
They should not be. The answer is a property of a league's scoring, and measured on the
same player pool it comes out differently in each of these three:

| ADP band | League B RB / WR | League A RB / WR | League C RB / WR |
|---|---|---|---|
| 1-24 | 98.7 / **101.2** | **119.0** / 95.9 | — |
| 25-48 | 43.8 / **49.1** | **62.1** / 43.7 | — |
| early mean | 71 / **75** | **91** / 70 | 60 / **64** |
| RB below replacement at | ADP **52** | ADP **77** | ADP **52** |

League A pays 0.5 per rushing first down, so RB carries a **+21** early edge there and stays
startable 25 picks longer — **Robust/Anchor RB**. League B and League C come out **balanced**,
within noise either way. The FantasyPros strategy articles cannot tell you this; they are
written league-agnostically, and two of the three verdicts here would be wrong.

**The replacement cliff is the part worth internalising.** It is not a round number, it
moves per league, and it marks where the question changes from "who is worth most" to
"who could become something". Past it, switch to `scoring upside`.

### Upside — the late-round model, and where it may and may not apply

`./ff upside <league>` ranks late targets by **ceiling and youth** instead of
projected points. It exists because projections regress to the mean, which is correct
behaviour and makes them structurally blind to exactly the players worth a bench pick: a
rookie's median is low because the model has nothing to go on, not because it has judged
him.

Six signals, none required — `reasons` says which fired, so a score is never a black box:
dynasty-vs-redraft rank, best-ball-vs-redraft rank, FantasyPros rookie upside/bust stars,
Draft Sharks ceiling-minus-median, age, and depth chart.

**Every rank/points comparison is centred on the position's own median**, computed from
the loaded data. Without that, two signals measure the position rather than the player:
dynasty's median delta runs **QB +20, TE +8, WR −1, RB −24** (career length, not upside),
and ceiling-minus-median is in points, where QB gaps (+106 median) dwarf TE (+51). The
first build ranked Tua Tagovailoa a top-five upside play. Do not remove the centring.

**Depth chart is a multiplier, not a nudge** — x1.0/0.85/0.5/0.25 by depth. Without snaps
there is no ceiling, so it is a precondition rather than another opinion to average in.
Scored additively a WR9 still cleared the "upside" label. **K and DST are excluded
outright**; they are streamed.

**`scoring upside` is roster-blind unless you pass `--have`.** It ranks ceiling, and a
ceiling you cannot start is not upside. Without the flag it will happily rank a third TE
first in a one-TE league — which is exactly how a real League B draft came out
TE-heavy. `advice.suggest()` was never wrong here: replayed at that pick it filtered every
TE out on the position cap and suggested a backup QB, which would have covered a bye-week
hole. The gap was the standalone command, not the engine.

**Upside applies to bench picks only.** It is added on the bench branch of `advice.suggest()`
and nowhere earlier — in rounds where a pick will start, scarcity and the median still
lead. VOR stays in the bench score rather than being replaced, because distance from
startable is real information: a player 150 points below replacement is not one breakout
away however good his ceiling looks.

Measured across 5 seeds x 3 leagues, starting lineups gave up **0.1–0.3%** (League A
2181→2179, League C 2007→2003, League B 2223→2216) while mean bench upside went from roughly
zero to **+18 to +24**, bench age fell 2+ years, and rookies per bench went from ~0 to
1.2–2.6 — with **zero empty starting slots**. The trade is deliberate: bench slots that
were replacement-level veterans become young players with real paths.

Finding this required fixing a genuine bug in `flex_open`, which compared total likely
starters against total starting slots. That count includes K and DEF, which stay empty
until very late, so it read "FLEX open" for nearly the whole draft — every skill player
took the +16 FLEX branch and the bench branch was effectively unreachable. It now asks
only about FLEX-eligible positions.

Note also that `consider` slices candidates by VOR, and every high-ceiling young player
sits below that line **by construction**. They are added to the pool explicitly, the same
way the streaming positions had to be.

### Recommendations are need-aware, and this matters

`recommend()` does **not** just return the highest VOR. Taking best-VOR every pick
produces a roster with four kickers and no quarterback — a K1 has positive value over
K10 while the 200th RB has negative value over his replacement. VOR ranks *players*;
drafting also has to fill *slots*.

So suggestions weight VOR by unfilled starter slots, suppress K/DEF until the final
rounds, and nudge on tier scarcity and high injury risk. Every suggestion carries a
one-line reason — quote the reason, don't just relay the name.

Measured on the same seeded mock: naive best-VOR produced 1643 projected points with an
empty QB and WR slot; need-aware produced **2159** with a full lineup.

### Live draft assistant — `scoring live`

The board, updated as picks land. Use it **during** a draft, not just before one.

```bash
./ff live league-a                 # Sleeper: polls picks automatically
./ff live league-c --manual   # ESPN: type surnames as picks happen
```

Shows, refreshed each pick: your roster and unfilled **starter slots**, best available by
this league's VOR, **tier thinness** per position, positional **runs** in the last 8
picks, and **live VONA** between your next two picks.

**Sleeper is automatic** — `GET /draft/{id}/picks` needs no auth, and your picks are
identified by `draft_slot`. **League C is manual**: ESPN has no supported API and the
league is private, so reading its draft would need account cookies. This project will
not handle those. Manual entry resolves surnames first (`chase` → Ja'Marr Chase), then
first names (`bijan`), and **refuses ambiguous input rather than guessing** — removing
the wrong player mid-draft is worse than one extra keystroke. `undo` reverses a mistake.

Live VONA differs from the pre-draft version in an important way: when it is not your
turn, "best available" is the wrong baseline because the top of the board will be gone.
It compares **who survives to your next pick** against who survives to the one after.

### VONA — what waiting actually costs

`--vona` answers the on-the-clock question: not "what is this player worth over a
season-long replacement" (that's VOR) but "if I skip this position now, who's the best
one left at my *next* pick?" From slot 2 the wait is 17 picks, so the drop-off is steep
and diverges sharply from raw VOR. Use VONA to decide **which position** to take;
use VOR to decide **which player** within it.

### Manually exported rankings — all of them, kept separate

The FantasyPros free API cannot return **tiers** in bulk. CSV exports can. Drop them in
`Uploaded-Rankings/`; **every** file is loaded, not just the newest.

Two formats are recognised (FantasyPros draft export, Hayden Winks rankings). An
unrecognised file **raises** rather than parsing to zero rows — a silent empty parse
looks identical to "no export present" and quietly strips tiers from every board.

FantasyPros exports **redraft, dynasty, best-ball and rookie** lists with the same column
signature. They are detected apart by filename and column shape and kept as separate
sources — collapsing them would let the newest silently win, and would put dynasty and
best-ball ranks into `SPRD` as if they were disagreement about *this* season. **`SPRD`
uses redraft sources only**; the other three feed the upside model.

**Only the newest export per provider is active.** Two FantasyPros exports six days
apart are two snapshots of one opinion, not two opinions — counting both would report
staleness as expert disagreement and corrupt `SPRD`. Superseded exports stay available:
`./ff moves` diffs them and shows **what moved**, which is news (camp
reports, depth chart, someone else's injury), not disagreement. Keep old exports around
for exactly this.

Sources are deliberately **not** collapsed into one number. The `SPRD` column is the
rank spread between them, and a large spread is a better reason to look hard at a player
than any consensus figure. Derrick Henry at ECR 37 / Winks 19 is a genuine disagreement,
not noise to average away.

### 2025 usage signals (Hayden Winks / Underdog)

`sources/underdog.py` pulls four tables of 2025 data — usage, last-8-games, points over
replacement (with a **playoff split**), and WR situational targets. The page is Next.js
rendered but the tables are clean JSON in `__NEXT_DATA__`, so this is a parse, not a
scrape. Cached 7 days; the source is a season retrospective.

Two derived signals appear on every draft board:

- **`EFF`** — 2025 actual vs **expected** half-PPR points. Expected is what a player's
  *usage* was worth. `regress↓` / `REGRESS↓↓` mean production outran opportunity;
  `rebound↑` means the reverse.
- **`late-surge` / `late-fade`** — final-8-games PPG diverging ≥25% from the full season,
  which catches role changes a season-long projection averages away.

**Efficiency is not destiny.** Treat a flag as a reason to check whether the projection
is leaning on last year's points, not as an automatic downgrade. Say which it is.

The `fpor` table's playoff split matters specifically for the **League B** — it's
winner-take-all, so regular-season value that doesn't show up in weeks 16–17 is worth
much less there.
