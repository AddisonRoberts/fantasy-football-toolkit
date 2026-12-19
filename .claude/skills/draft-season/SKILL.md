---
name: draft-season
description: Draft prep and draft-night guidance for the user's fantasy leagues: the VOR draft board, blended projections, ranking exports, Draft Sharks data, mock drafts, mid-round advice and K/DST timing, draft shape per league, the upside model, the live draft assistant and VONA. Use when preparing for or running a fantasy draft, or when changing the draft, mock, live, advice, upside, strategy or uploads code.
---

# Draft season

1. Confirm which league (AGENTS.md Rule 1) and read `leagues/<slug>.md`.
2. Read `docs/draft-season.md` in full before advising. It holds the measured findings
   (need-aware suggestions, K/DST timing, upside on the bench only, why VOR and not
   points).
3. For the file side (which exports, how to name them), read `docs/data-workflow.md`.
4. For draft night, `docs/draft-day.md` is the user-facing sheet.

Run the numbers rather than estimating them:

```bash
./ff draft <slug> --top 60
./ff draft <slug> --values --plan
./ff strategy <slug>
./ff upside <slug> --have "QB,RB,RB,WR"     # always pass the roster
./ff player <slug> <name>
```

Quote the reason printed with each suggestion; don't just relay the name.
