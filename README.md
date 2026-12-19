# Fantasy Football Toolkit

Draft boards, weekly lineups, waivers and trades computed under **your league's actual
scoring**, not a generic PPR ranking. Free, local, no API keys, no accounts. Built to be
driven by an AI assistant that can run commands (Claude Code, Gemini CLI, Antigravity,
Codex), and works fine without one.

It was built and used through a full season (2026) for three real leagues. The lessons
from that season are written down in [`docs/lessons-learned.md`](docs/lessons-learned.md),
and most of the code carries a comment explaining which mistake it exists to prevent.

## Why it's different

Ranking sites rank for "PPR" or "half PPR". Real leagues differ in the details: 4 or 6
points per passing TD, −1 to −3 per interception, 1 or 2 FLEX slots, first-down bonuses,
TE premiums, D/ST yards allowed. Those details move players a long way. In two leagues
that were both "10-team full PPR", running backs moved **50-75 ranking spots** because one
paid half a point per rushing first down.

This toolkit:

- **Scores every player under your league's own rules.** Sleeper's free projection feed
  uses the same stat keys as league scoring settings, so a league's projected points are an
  exact dot product. It reproduces Sleeper's own PPR totals for 556 of 557 players.
- **Ranks by value over replacement (VOR)**, with replacement level derived from your
  league's actual lineup, so a QB and an RB can be compared honestly.
- **Says what it can't score** (`coverage`) instead of treating it as zero.
- **Keeps expert rankings as an input, not the answer**, and shows where they disagree
  with your league's math, and with each other.
- **Reports how old every number is**, because Tuesday's projection is wrong by Sunday.
- **Calls close calls coin flips.** Measured all season, a weekly projection misses by
  about 6 points per player. It doesn't pretend a 1-point edge is real.

## What's in it

| Stage | Commands |
|---|---|
| Draft prep | `draft` (VOR board, tiers, ADP misprices, pick plan), `strategy` (what draft shape your scoring rewards), `upside` (late-round ceiling), `player`, `moves` (who moved between ranking exports) |
| Practice | `mock` (full draft against bots), `sheet` (printable cheat sheet) |
| Draft night | `live`: Sleeper drafts update themselves; ESPN reads a pasted picks feed. A local web app too |
| In season | `week` (lineup with locked players respected, waiver upgrades, injuries, byes), `trade` (deals that help both sides), `usage` (snaps and targets that actually happened) |
| Checking itself | `calibrate` (how accurate were the projections, in your league), `validate`, `coverage`, `sleeper drift` |

Platforms: **Sleeper** is read live (public API, no login). **ESPN** and others are
entered by hand once, because reading a private league needs your login cookies and this
project won't touch them.

## Quick start

```bash
git clone <this repo's URL> fantasy-football-toolkit && cd fantasy-football-toolkit
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

Add a league ([`leagues/README.md`](leagues/README.md)), then:

```bash
./ff draft <slug> --top 60
./ff week <slug> --week 9 --all
```

Full setup: [`docs/getting-started.md`](docs/getting-started.md).

## The weekly routine

Most of the value in season came from a routine: export the week's rankings into a
folder, paste ESPN pages as text, then ask for lineups. Which files to download, how to
name them, which folder they go in, and when in the week:
[`docs/data-workflow.md`](docs/data-workflow.md).

## With an AI assistant

`AGENTS.md` holds the working rules for any assistant: always know which league, never
borrow scoring from another league, cite data age, keep "the projection says" apart from
"I think". `CLAUDE.md` and `GEMINI.md` load it automatically. Claude Code gets two skills
(`.claude/skills/`); Gemini CLI gets `/setup-league`, `/draft`, `/week` and `/rankings-in`
(`.gemini/commands/`). See [`docs/using-with-ai.md`](docs/using-with-ai.md).

## Docs

| | |
|---|---|
| [`docs/getting-started.md`](docs/getting-started.md) | Install, add a league, first commands |
| [`docs/data-workflow.md`](docs/data-workflow.md) | What to download, where it goes, and when |
| [`docs/lessons-learned.md`](docs/lessons-learned.md) | 37 lessons from a full season |
| [`docs/draft-season.md`](docs/draft-season.md) | How the draft board, suggestions and upside model work |
| [`docs/draft-day.md`](docs/draft-day.md) | Draft-night cheat sheet |
| [`docs/weekly-cycle.md`](docs/weekly-cycle.md) | How lineups, locks, injuries and waivers are handled |
| [`docs/league-strategy.md`](docs/league-strategy.md) | Payouts, the median game, floor vs ceiling, bench picks |
| [`docs/platform-gotchas.md`](docs/platform-gotchas.md) | Sleeper and ESPN quirks that caused wrong answers |
| [`docs/scoring-tools.md`](docs/scoring-tools.md) | Usage, rest-of-season, calibration, overrides, estimates |
| [`docs/new-season.md`](docs/new-season.md) | Rolling over to next season |
| [`docs/web-app.md`](docs/web-app.md) | The local draft-night web app |

## Data sources and what isn't included

| Source | Used for | Access |
|---|---|---|
| Sleeper | League settings, rosters, drafts, projections, schedule | Public API, no login. The projections feed is undocumented and could change |
| ESPN | Second-opinion projections | Public, no login |
| Underdog Network (Hayden Winks) | Last season's usage and efficiency | Public page |
| FantasyPros, Draft Sharks, 4for4, others | Rankings, tiers, notes, injury risk | **CSV exports you make yourself.** Several are paid products |

**No ranking data ships with this repo, and none should be committed to it.** The ranking
folders are gitignored. Bring your own exports.

If you keep your own league files in a copy of this repo, keep that copy private. They
hold your league IDs and roster, and pasted ESPN pages name everyone in your league (those
pastes are gitignored by default).

## Not affiliated

Not affiliated with or endorsed by Sleeper, ESPN, FantasyPros, Draft Sharks, Underdog,
4for4 or the NFL. Names are used only to describe compatibility. For entertainment. No
promises about your playoff seed.

## License

MIT. See [`LICENSE`](LICENSE).
