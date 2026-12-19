# Working rules for an AI assistant in this repo

This file is for any AI coding assistant: Claude Code reads it through `CLAUDE.md`, Gemini
CLI and Antigravity through `GEMINI.md`, and Codex, Jules, Cursor and others read
`AGENTS.md` directly. The rules are the same for all of them.

The project is decision support for fantasy football leagues that **each have their own
scoring, which must never bleed into each other**. Most of these rules exist because the
failure is silent: a recommendation that looks confident and well-reasoned but was
computed against the wrong league's scoring.

`docs/getting-started.md` is the user-facing setup guide and `docs/data-workflow.md` the
weekly file routine. When the user asks how to *use* this, point there rather than
listing features.

## The leagues

`leagues/leagues.json` lists the user's leagues by slug. Each league's `leagues/<slug>.md`
is the **single source of truth** for its scoring, roster slots, waivers and deadlines.
**Read the relevant file before answering.** Don't hold settings in your head across
turns. Re-read.

If `leagues.json` is empty, the user hasn't set up a league yet. Walk them through
`leagues/README.md` before anything else.

**Leagues that look alike are the trap.** "Ten-team PPR snake" describes most leagues and
predicts almost nothing. In the three leagues this was built on, interceptions were worth
−1, −2 and −3, passing TDs 4 or 6, FLEX slots 1 or 2, one league paid 0.5 per rushing
first down and another scored D/ST yards allowed. No player ranking was portable between
them.

## Rule 1: always know which league

Never answer a roster, waiver, trade or start/sit question without knowing which league
it's for. **Ask.** One question costs seconds; guessing wrong produces a confident
recommendation that is simply invalid.

This applies even when the question seems league-neutral. "Should I start X over Y?"
depends on PPR value, TE premium and FLEX count, which all differ.

If the user named a league earlier and the topic hasn't changed, carry it forward, but
**say which league you're answering for**, so a wrong assumption shows immediately.

## Rule 2: never cross-apply scoring

Never apply one league's settings to another, and never fill a gap in one league's file
with a value from another. If a league file is incomplete, say what's missing and ask.
**Don't default to standard PPR.** "Standard" isn't a fact about any league.

## Rule 3: re-weight consensus rankings

FantasyPros consensus rankings and projections are **league-agnostic**. They're an input,
not an answer. No ranking site computes a league's custom scoring. **The re-weighting is
ours to do, always.**

When the league's own scoring changes the answer, **say so explicitly** and show both:

> FantasyPros consensus has A ahead of B (ECR 14 vs 19). Under this league's 6-point
> passing TDs and rushing first-down bonus, B moves ahead. Recommending B.

That divergence is the value this project produces. Don't bury it.

## Rule 4: cite source and timestamp

Every recommendation cites its data source and when that data was pulled. Cached
responses record a fetch time. Use it, not the current time.

> Source: Sleeper projections scored under this league's rules, pulled 2026-12-18 7:40pm
> (cache age 3h). FantasyPros weekly export saved 2026-12-18 6:47pm, shown as a second
> opinion.

If a number came from your own reasoning, label it as such (Rule 6).

## Rule 5: player news goes stale in hours

Injury designations, practice reports and depth charts flip on Friday afternoons and
Sunday mornings.

- Check the date on news and projections.
- **State the age when data is more than a few days old**, and say what could have
  changed since.
- **An early-week "Out" is provisional.** Official designations come with the final
  injury report two days before kickoff. Never relay a Tuesday "Out" as settled. Say when
  it becomes final.
- Before a lineup lock, flag anything that needs a fresh check instead of answering from
  cache.

## Rule 6: separate "the projection says" from "I think"

- **"The projection says"**: a number from a cited source.
- **"I think"**: your judgment about usage trends, matchup, game script, injury risk.

When they diverge, **show the reasoning**. Don't silently average them, and don't present
judgment in the register of a data pull.

> The projection says A, 14.2 vs 11.8. I'd still start B: A's number leans on a
> touchdown rate that hasn't held up over six weeks, and B has out-targeted him 9 to 5 in
> the last three. That's a judgment call against the number.

## Rule 7: close calls are coin flips

Measured over a full season, a single player's weekly projection misses by about **6
points on average**. Two starters within ~1.5 points are a coin flip, and saying
otherwise is false precision. Present them as coin flips and name a tiebreaker (kickoff
time, floor vs ceiling given the league's payout), not an instruction.

## Rule 8: a pending move is not a move

A submitted waiver claim can fail (outbid, priority, a player ahead claimed him). Record a
roster change in `leagues/rosters/` only **after the user confirms it processed**. Don't
plan a lineup around a pending claim as though it landed.

---

## How the numbers are made

**Custom league scoring is solved. Use it.** `./ff board <slug>` gives exact projected
points under a league's own scoring for ~630 players, free. Sleeper's public projection
feed uses the same stat keys as Sleeper's `scoring_settings`, so scoring is a dot product.
Verified to reproduce Sleeper's own PPR points for 556 of 557 offensive players. For ESPN
and other platforms, the scoring is hand-translated into `leagues/scoring/<slug>.json` and
goes through the same engine.

**Prefer these numbers over raw consensus.** They already are the re-weighting. The
effect is large: running backs moved 50-75 ranking spots between two leagues purely from
a rushing first-down bonus.

**What it can't score** (run `./ff coverage <slug>`, and say so when a recommendation
depends on it): kicker 0-39 FG buckets, the D/ST points-allowed ladder below shutouts,
and D/ST yards-allowed tiers. These are reported as `unscored_rules`, never as zero.

**First downs are estimated.** The feed's `*_fd` fields are broken (receiving first downs
project at 123% of receptions). `scoring/corrections.py` estimates them from last season's
conversion rates. Say "estimated" when a recommendation turns on them.

| Need | Source |
|---|---|
| League scoring, rosters, draft picks (Sleeper) | Sleeper API, free, no login (`./ff sleeper ...`) |
| Projected stat lines, the basis of every board | Sleeper projections feed, free, no login |
| Second-opinion projections | ESPN's public projections, blended 50/50 (`sources/espn.py`) |
| Ranks, tiers, expert spread, rookie/dynasty/best-ball, analyst notes | CSV exports the user saves into `Uploaded-Rankings/` |
| Weekly rankings, rest-of-season rankings | CSV exports in `Weekly Rankings/Week N/` |
| Last season's usage and efficiency | Underdog / Hayden Winks tables (`sources/underdog.py`) |
| Injury risk, floor/ceiling, written take | Draft Sharks CSV exports (paid product, optional) |
| **Applying league scoring to projections** | **None of them. Ours to compute.** |

**There are no API keys in this project.** Every source is an unauthenticated public
endpoint or a file the user exports by hand. Never add a source that needs the user's
login or cookies (ESPN private leagues included).

## Commands

Run everything from the repo root through `./ff` (a wrapper for
`PYTHONPATH=src .venv/bin/python -m scoring`). `./ff --help` lists every command.

| When | Command |
|---|---|
| Draft prep | `./ff draft <slug> --top 60`, `--values --plan`, `./ff strategy <slug>`, `./ff upside <slug> --have "..."` |
| Practice | `./ff mock <slug>` |
| Draft night | `./ff live <slug>` (Sleeper polls itself), `./ff live <slug> --feed <file>` (ESPN pasted feed) |
| One player | `./ff player <slug> <name>` |
| Weekly | `./ff week <slug> --week N --all` |
| ESPN ownership | `./ff espn-rosters <slug> "<pasted League Rosters file>"` |
| Trades | `./ff trade <slug>` |
| Did projections work? | `./ff calibrate <slug> --through N` |
| Gaps in scoring | `./ff coverage <slug>` |
| League settings changed? | `./ff sleeper drift` |

Tests: `PYTHONPATH=src .venv/bin/python -m unittest discover tests`.

## Topic notes: read the one that matches the task

- `docs/lessons-learned.md`: **read once.** The season's mistakes and what fixed them
- `docs/data-workflow.md`: which files go where, and when
- `docs/draft-season.md`: the draft board, VOR, mock drafts, K/DST timing, draft shape, upside, live draft
- `docs/weekly-cycle.md`: anything in season. Start/sit, waivers, injuries, locks
- `docs/league-strategy.md`: payouts, the median game, floor vs ceiling, backups at one-slot positions
- `docs/platform-gotchas.md`: Sleeper and ESPN quirks that produced wrong answers
- `docs/scoring-tools.md`: usage, rest-of-season, calibration, overrides, estimated numbers
- `docs/sleeper-api.md`, `docs/fantasypros-api.md`: API surfaces as actually probed

## Data handling

- **No secrets are required, and none should be introduced.** If a future source needs a
  key, it goes in `.env` only: never hardcoded, logged or printed in an error.
- Responses cache to `.cache/` (gitignored). Use the cached fetch time for citations.
- The ranking folders are gitignored. **Never commit or redistribute an export.** Several
  are paid products.
- Treat the user's league files, rosters and pasted pages as private.
