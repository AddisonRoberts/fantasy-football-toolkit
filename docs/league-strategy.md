# League strategy notes

### The median game changes what a good week is

Both Sleeper leagues run `league_average_match: 1`, which was missed until week 1's
standings made it obvious — ten teams, one slate, and records of 2-0, 1-1 and 0-2.

**You play the field as well as your opponent.** Half of every week's outcome is
"did you beat the league median", which is a pure scoring question with no schedule
luck in it at all. Two consequences worth holding on to:

- **Raw weekly points matter more than in a pure head-to-head league**, and a soft or
  brutal opponent matters correspondingly less. Half your record is immune to the
  schedule.
- **It cuts against chasing variance for its own sake.** A boom-bust roster wins both
  games in a boom week and loses both in a bust week; a steady one banks the median
  game most weeks. That is in real tension with the standing guidance for the League B
  League — winner-take-all still says buy the tail — so the honest reading is that the
  median game raises the cost of volatility without removing the reason for it. Say
  which of the two is driving a recommendation rather than blending them.

Nothing in the code reads this setting yet. It is recorded here because it changes
how a week should be *read*, not how a player is scored.

**Standing flag — League B is winner-take-all.** Second place pays the same
as last. Weight championship equity over floor and expected points there, and note that
6 of 10 teams making the playoffs means qualifying is both easy and worth nothing.

`./ff sleeper compare league-a league-b` prints the live diff for the two Sleeper leagues.
League C is manual — ESPN has no supported API, so its file cannot be drift-checked and
should be re-verified from the app before the draft.

---

### Floor/ceiling and volatility — read them per league

`FLOOR` / `CEIL` / `CV` are **2025 realised** week-to-week results, not 2026 forecasts.
Pool median CV is ~56-61%; the `steady` / `VOLATILE` labels are relative to that.

**ESPN's weekly projections are NOT a source of variance** — measured median CV of a
player's own weekly projections is **4.2%** (Gibbs: 20.3-23.0 across 17 weeks) against
56% in reality. They are a season total spread across the schedule. Do not derive
floor/ceiling from them, and do not build playoff-week projections on them either: weeks
16-18 look like every other week, so any "playoff projection" would just restate the
season rate.

Consistency is only moderately sticky year to year — usage patterns persist, role changes
break them. Treat it as a prior and say so.

**The same CV reads in opposite directions depending on the league:**

- **League B (winner-take-all)** — second place pays what tenth pays. High CV is an
  **asset**: you need the tail outcome, and a reliable third-place finish wins nothing.
- **League A and League C** — pay for reaching and surviving the playoffs, so floor beats
  ceiling. League C's two-week playoff matchups reward consistency further, since one
  spike week can't carry a round.

The board prints the correct reading for the league automatically.

### A backup at a one-slot position: divide by the weeks you would start him

Two mistakes in two days, in opposite directions, from confusing two different tests.

**The cliff test decides whether a player is VISIBLE.** `waivers.unreachable()` never
filters the single highest-VOR free agent at a one-slot position, because a league
whose free pool falls off a cliff after one man has one scarce asset, not filler. That
was the League C fix — Caleb Williams at −4.6 with a 23-point drop to the next QB.

**It is not a test of whether he is WORTH ACQUIRING**, and treating it as one produced
the opposite error the next day: recommending a waiver claim on Brock Purdy in League A
because the cliff there was 20.7.

The correct sum for a backup at a position you start one of:

> (his weekly edge over whatever else is on the wire that week) x (weeks you would
> actually start him)

For a QB2 behind a healthy starter that is **one week — the starter's bye.** League A:
Hurts is 370.3 and Purdy 350.8, so Purdy never starts on merit; Hurts' bye is week 10;
and in that week Purdy beats the next free QB by about **1.2 points**. A 20.7-point
season-VOR cliff is 1.2 points per week, and he would collect it once. That is inside
the 6.5-point measured error bar in `scoring calibrate`, and nowhere near worth a roster
spot for eight weeks or a waiver priority.

**Season VOR is a per-season number; a bench player at a one-slot position collects it
in a single week.** Divide before recommending. The same arithmetic does not apply at
RB/WR/TE, where FLEX and injuries mean depth actually plays.

### Bench picks go to running backs and receivers, never a backup QB

Don't spend a bench pick on a backup at a position the waiver wire covers. A backup QB's
payout is capped: he covers one bye week, and the gap to a streamer is small (about 4
points in a 10-team mock where only 18 of 77 quarterbacks were drafted). A running back
who wins a starting job has an uncapped payout. Same roster slot, very different ceilings.

**The scarcest resource in fantasy is a running back taking a clear majority of
first-team snaps.** That's what a late bench pick should speculate on: depth-chart
position and rep share matter more than projected points there. This was recommended
wrongly three times in one evening, off a bye-week model that scored an empty slot as
zero (next section).

### A bye week is worth a streamer, not zero

When a roster can't cover a starting slot in some week, value that slot at the
position's **replacement level** (what you'd pick up), never zero. Nobody plays a bye week
with an empty slot. On one mock roster, zeroing overstated the hole by 20 points in a
single week (−21.9 zeroed vs −1.9 streamed) and drove three bad recommendations.
`scoring.advice.bye_report()` does it correctly. It's an optimistic floor: replacement
level comes from the preseason pool, and the mid-season wire is thinner.
