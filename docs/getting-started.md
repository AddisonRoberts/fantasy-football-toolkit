# Getting started

About fifteen minutes for a Sleeper league, longer the first time for an ESPN league.
No accounts and no API keys.

## 1. Install

You need **Python 3.11 or newer** and **git**.

```bash
git clone <this repo's URL> fantasy-football-toolkit
cd fantasy-football-toolkit
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Check it works:

```bash
PYTHONPATH=src .venv/bin/python -m unittest discover tests
./ff --help
```

On Windows, use WSL, or replace `./ff <command>` with
`set PYTHONPATH=src` then `.venv\Scripts\python -m scoring <command>`.

**Optional:** for reading ESPN pages saved as PDF, install `pdftotext` (poppler):
`brew install poppler` on a Mac. Text pastes don't need it.

## 2. Add your league

Follow [`leagues/README.md`](../leagues/README.md). In short:

- **Sleeper:** add the league ID and your username to `leagues/leagues.json`. Scoring and
  roster settings are read live.
- **ESPN and others:** type the scoring into `leagues/scoring/<slug>.json` once, from the
  league's settings screens, and keep your roster in `leagues/rosters/<slug>.txt`.

Then:

```bash
./ff coverage <slug>      # which of your league's rules the projections can't score
./ff board <slug> --top 30
```

## 3. Optional: bring rankings

The board works without any. To add expert tiers and disagreement, save ranking exports
into `Uploaded-Rankings/`. [`docs/data-workflow.md`](data-workflow.md) covers which ones,
how to name them, and the weekly routine.

## 4. Use it

### Draft season

```bash
./ff draft <slug> --top 60          # the board, ranked by value over replacement
./ff draft <slug> --values --plan   # who's mispriced, and who'll be there at your picks
./ff strategy <slug>                # what draft shape your league's scoring rewards
./ff mock <slug>                    # practice against bots
./ff sheet <slug> --out sheet.txt   # printable fallback for a fast draft
./ff live <slug>                    # draft night (Sleeper updates itself)
```

ESPN draft night: copy the whole picks feed, save it over one file, and run
`./ff live <slug> --feed <file>` after each pick. It re-reads everything each time, so
nothing drifts. `./board -w <slug>` does this from your clipboard automatically on a Mac.

The read-it-in-this-order guide for draft night is [`docs/draft-day.md`](draft-day.md).

### In season

```bash
./ff week <slug> --week 9 --all     # lineup, waiver upgrades, injuries, byes
./ff trade <slug>                   # trades that help both teams
./ff calibrate <slug> --through 8   # how accurate were the projections, in your league
```

### The web app (optional)

A browser front end for draft night, served on your own machine. Needs Docker Desktop.

```bash
docker compose up -d                # http://localhost:8080
```

On a Mac, double-click **Start Draft Board.command** instead. See [`docs/web-app.md`](web-app.md).

## 5. Use it with an AI assistant

The tool is built to be driven by an AI assistant that can run commands: Claude Code,
Gemini CLI, Antigravity, Codex and others. Open the folder in one and say what you
want: "rankings are in, set my lineups", "who should I draft at pick 14 in my work
league". See [`docs/using-with-ai.md`](using-with-ai.md).
