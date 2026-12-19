---
name: weekly-lineups
description: In-season help for the user's fantasy leagues: start/sit, setting lineups, waiver claims, free-agent adds, injuries, byes, locked players, ESPN roster pastes, trades and projection accuracy. Use when the user says rankings are in, asks to set lineups, asks about a waiver or trade, or reports a roster move.
---

# Weekly lineups

1. Confirm which league, or run each league separately (AGENTS.md Rule 1). Never one
   answer for several leagues.
2. Read `docs/weekly-cycle.md` before advising, and `docs/platform-gotchas.md` before any
   waiver or add advice.
3. Check the files are in: `Weekly Rankings/Week N/` per `docs/data-workflow.md`. If the
   week's export is missing, the board still runs. Say the FantasyPros column is empty.
4. Find the week and the kickoff times. Anyone playing before Sunday sets the deadline.

```bash
./ff week <slug> --week N --all
./ff week <slug> --week N --all --started "Surname"   # ESPN: a locked player you started
./ff espn-rosters <slug> "<pasted League Rosters file>"
./ff trade <slug>
```

When reporting:

- Cite the projection source and pull time, and the export's save time (Rule 4).
- Gaps under ~1.5 points are coin flips (Rule 7). Name a tiebreaker.
- An early-week Out is provisional. Say when the final injury report lands.
- Flag `unscored_rules` when a D/ST or kicker decision depends on them.
- Record a roster move only after the user says it processed (Rule 8). For ESPN, edit
  `leagues/rosters/<slug>.txt`, log the move in its header comments, and commit it if
  the user keeps the folder in git.
