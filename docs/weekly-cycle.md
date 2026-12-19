# The weekly cycle

### The weekly cycle — `scoring week`

The drafts are done. `./ff week <league> --week N --all` covers the
in-season loop: waivers Monday/Tuesday, lineup after they process, injuries all week.

**Weekly projections need two sources, and the reason is measured.** Neither one
answers the question alone:

| | league-exact scoring | matchup-aware |
|---|---|---|
| Sleeper weekly stat lines | **yes** — same keys, same dot product | **no** |
| FantasyPros weekly export | no — generic scoring | **yes** |

**Sleeper's weekly projections are matchup-blind.** A player's own week-to-week CV
across weeks 1-4 has a median of **2.0%** — flatter even than ESPN's 4.2%, which is
already recorded above as "a season total spread across the schedule". As a start/sit
signal, worthless on its own.

**The FantasyPros weekly export supplies the matchup.** Its residual against that
baseline clusters by opponent exactly as football says it should — measured on week 1,
mean residual by defense: PHI −1.89, SEA −1.30, BAL −1.21 at the hard end; WAS +0.89,
ARI +0.66, CIN +0.51 at the soft. A 2.78-point spread across defenses, defense-level
stdev 0.58 against player-level 1.54.

So the weekly number *was* **Sleeper's stat line scored under the league's own rules, then
scaled by FantasyPros' view of the matchup**. Since week 6 the scaling is off by default;
see the calibration section for why. The adjustment is a ratio, not an additive
residual: a +2.0 bump earned by a passing game is worth more in a 6-point-TD league than
a 4-point one. `base`, `fp_proj` and the multiplier stay on every record, so it is never
hidden — and when the adjustment changes who starts, the lineup says **`matchup flips
this`**. That is the weekly form of Rule 3.

**Locked players stay where the platform has them.** Both platforms lock a player at
kickoff. After Thursday's Browns game in week 4, the optimizer still told League B
to bench Harold Fannin, who was already locked into FLEX, for Jordan Addison. That move
was impossible, and it hid the real open question, Wilson vs Addison at WR2.
`lineup.week_locks()` reads kicked-off teams from Sleeper's schedule feed
(`/schedule/nfl/regular/<season>`, no auth, NFL-wide, so it serves League C too).
`optimize(pins=)` places those players first and decides only the open slots.

- **Sleeper**: the roster's `starters` array gives each locked player's exact slot.
- **ESPN**: there is no slot data, so locked players are **assumed benched** and the
  assumption is printed. `week --started "Surname"` corrects it, and an ambiguous name
  raises.
- `find_upgrades` skips locked slots. A drop suggestion naming a locked player is tagged,
  because a waiver claim can drop him and an instant add cannot.
- A schedule read that fails prints a warning instead of quietly showing no locks.

The projected total still counts locked players at their projection, not their actual
score. Tests: `tests/test_lineup_locks.py`.

**A clamped ratio below the floor can be a stale export rather than a matchup.** The
export is a snapshot and Sleeper's line is live. In week 4 Puka Nacua was cleared on
Friday, but the export saved on Tuesday still priced his injury: 8.7 against Sleeper's
19.1, a ratio of 0.45, clamped to 0.60. The tool read that as an 11.5-point "matchup" and
benched the WR4. `weekly.is_stale_export()` now hands the number back to the base when
all three hold: the ratio is under the floor, the player's Sleeper `news_updated` is
newer than the export file's mtime, and he carries no injury designation now. Each of
the three conditions blocks a real case:

- **news predates the export**: FantasyPros knew it (Jennings, Kendre Miller); keep the discount
- **still designated**: the discount prices availability (Collins, Evans, both Q); keep it, labelled as such
- **above the ceiling**: never treated as stale. The symmetric first version fired on 16
  fringe players whose only "news" was Sleeper's routine updates.

It fires on 9 players in week 4. The line prints on the board for any player you hold,
IR included, and the lineup tags him `FP export stale on him, base used`. Tests:
`PYTHONPATH=src .venv/bin/python -m unittest discover tests`.

**Two columns in that export are worthless. Do not re-introduce them.** `START/SIT` is
rank, bucketed and relabelled — A+ is ranks 1-2, A is 3-9, A- is 10-12, monotonically.
`MATCHUP` stars do not correlate with the projection at all: at QB, 1-star averages 15.0
projected points and 4-star averages 12.0. The signal is entirely in `PROJ. FPTS`.

Exports go in `Weekly Rankings/Week N/`, one file per position, gitignored like the
season ones. A missing week **raises** only when the matchup is applied (`calibrate`).
With it off, the export fills nothing but the `FP` column, so the board runs and prints
`NO FantasyPros export` — on a Thursday with no export yet, a lineup beats an error.

**Close calls are presented as coin flips, not instructions.** Two starters within 1.5
points are inside the noise of any projection, and saying otherwise is false precision.

**Injuries are tiered.** `Questionable` is 4% of all offensive players and most of them
play, so it is reported and never treated as actionable; `!!` marks Out/Doubtful/IR/PUP.

**Injury status comes from the projections row, not the player dump.** The dump is cached a
day (Sleeper asks for one pull a day), so on Saturday of week 6 every board still showed
A.J. Brown as `[IR]` hours after he was upgraded to Questionable, and held him out of two
lineups. The projections row embeds the same record and is fetched each run
(`weekly.live_status`).

**An early-week Out is provisional.** Official game designations come with the final
injury report two days before kickoff (Friday for Sunday). Before that, Out/Doubtful is
carried over from last week or is a guess. In week 5 Jefferson read Out on Tuesday, was
held out of the League C lineup, cleared late, and scored 18.8 on the bench. The board
still holds such a player out, but prints him as `?? PROVISIONAL` with the date of the
final report and who he would start over (`lineup.provisional_out`). **Never relay an
early-week Out as settled.** Say when it becomes final, and re-check on game day.
The replacement named for an injured player must project **below** him — without that
check a hurt WR2 returns his own team's WR1, which is how the first version suggested
claiming Ja'Marr Chase to cover Tee Higgins.

**Refresh League C ownership from a paste, not a picture.** Copy ESPN's League Rosters
page as text, save it in the week folder, and run
`./ff espn-rosters league-c "<file>"`. It refuses a copy that doesn't hold
all ten teams (absence from the file means a player is free, so a partial copy would
free whole rosters), prints league-wide adds and drops, and checks your own team against
`leagues/rosters/<slug>.txt`. Tests: `tests/test_espn_paste.py`. The week-5 PDF had to be cropped team
by team and read by eye; text cannot be misread that way.

**Waiver lists, two fixes from week 6** (`tests/test_waivers.py`):
- `find_upgrades` used to skip EMPTY slots, so with Burrow and Reichard on bye it said
  "none". It now offers the best three fillers for any empty slot.
- `find_bench_upgrades` drew drops from the whole roster by *season* VOR, which is the
  August forecast. It offered Emanuel Wilson, that week's League A RB1 at a stale −122, for
  Sam Darnold. It now never drops a current starter, and it skips a backup QB behind a
  healthy starter, who is worth one week (see the one-slot section).

**League C's ownership problem is solved, by transcription.** ESPN's "League Rosters"
page shows all ten teams at once. Transcribed into
`leagues/rosters/<slug>-league.txt` — `## Team Name` headers, then
`Player | TEAM POS` rows — it is a **complete** ownership map, and
`waivers.league_ownership()` returns `known=True` from it exactly as it does for
Sleeper. Absence from that file is proof a player is free.

That retires the ADP heuristic, which was hiding **128 players** while still offering
people rostered since August. It also unlocked two things that had never worked here:

- **`scoring trade league-c`** — the search has to know who owns whom, and nothing
  else supplied it. It runs from the file, identifies your own team by matching against
  the manual roster, and reports any row it could not resolve rather than silently
  searching a smaller league.
- **The injury watch names rivals.** It found Michael Mayer unowned while Brock Bowers
  sat Out on another team — the exact claim the ADP guess could never surface.

**The file is a transcription, so it is exactly as current as the export it came
from.** Its age prints on every board that uses it, for the same reason the manual
roster reports its age. Re-export after waivers run.

**League C is still the awkward one.** Its own roster is a text file
(`leagues/rosters/<slug>.txt`) that you edit after every move — the tool
reports the file's age on each run, because a stale file produces a confident lineup for
a team you no longer have. Without the league-roster transcription the old fallback
chain still applies — a pasted free-agent list, then the activity log, then the ADP
heuristic — and the ADP layer is still labelled a heuristic wherever it appears.

**League C has no IR slot, so an injured player costs the roster spot, not just the
week.** The board now says so directly when a league's `roster_positions` has no IR: the
not-projected line carries each player's designation, and a count follows ("3 of your 7
bench spots hold injured players"). In week 4 Jefferson, A.J. Brown and Price
were all in that state. Weigh a hold there as weeks out x bench spot. In the Sleeper
leagues the same player would simply move to IR.

The first version read IR from `roster_positions` and told League A it had no IR slot.
**Sleeper keeps reserve slots in `settings.reserve_slots`** (League B 2, League A 1), not in
`roster_positions`; `lineup.ir_slot_count()` reads the right one per platform. Byes are
now split out of the not-projected list (`on BYE this week:`) using the same schedule
feed as the locks. A bye costs one week, not the roster spot.

**A roster name that fails to resolve is reported missing. It is never guessed to be a
defense.** `resolve()` used to fall back to matching a team code *anywhere* in the
string. When Price lost his projection on going to IR, "JADARIAN PRICE" matched ARI and
the Cardinals defense appeared on the bench, along with a "drop ARI DEF" suggestion.
`lineup.defense_team()` now matches whole words only: a nickname, an exact code, or a
code or city next to a D/ST marker. Tests: `tests/test_resolve.py`.

The free-agent list understands two shapes now: the printed PDF, and a browser copy of
the same page, where ESPN renders each player name **doubled**. It also keeps `FA`
(instant add) apart from `WA` (a claim that processes on the waiver day and can be
outbid) — flattening them told you to "grab him now" for a player he could not
have until Wednesday. Where two exports disagree the fresher wins per player, because
they do disagree: Romeo Doubs was `FA` in one and `WA` in a copy three days later.
