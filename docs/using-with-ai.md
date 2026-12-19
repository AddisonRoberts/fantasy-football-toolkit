# Using this with an AI assistant

The football math is plain Python and doesn't depend on any AI. What an assistant adds is
running the right command for the right league, reading the output with you, and keeping
to the rules in `AGENTS.md`: always name the league, never borrow scoring from another
league, cite how old the data is, and call close calls coin flips.

**Pick an assistant that can run commands on your computer.** That's the whole point.
The exact, league-scored numbers come from `./ff`. An assistant that can only chat has
to estimate your league's scoring itself, which is the precise mistake this project
exists to prevent.

## Claude Code

Open the folder in Claude Code (terminal, desktop app or IDE extension). It reads
`CLAUDE.md`, which imports `AGENTS.md`, and it has two skills:

- `draft-season`: loads for anything about drafting
- `weekly-lineups`: loads for start/sit, waivers, injuries and trades

Try: "Set up my Sleeper league, here's the URL", then "Show me my draft board".

## Gemini CLI

Open the folder in Gemini CLI. It reads `GEMINI.md`, which imports `AGENTS.md`. Custom
commands live in `.gemini/commands/`:

| Command | Does |
|---|---|
| `/setup-league` | Walks through adding a Sleeper or ESPN league |
| `/draft <slug>` | Draft board and strategy for one league |
| `/rankings-in <week>` | The weekly routine: checks the files, then lineups for every league |
| `/week <slug> <week>` | Lineup, waivers and injuries for one league |

Gemini CLI asks before running each shell command. Approving `./ff` for the session saves
a lot of clicks.

## Antigravity, Codex, Jules, Cursor and others

These read `AGENTS.md` (and Antigravity also `GEMINI.md`). The custom commands won't
exist, but plain requests work the same way: "rankings are in for week 9, set my
lineups".

## What not to use

**A Gemini Gem, a custom GPT, a Claude Project or NotebookLM loaded with these files.**
They can read the rules but can't run the code. Asked for a lineup, they'd reason about
your scoring instead of computing it, and they'd sound just as confident. If that's all
you have, run `./ff week <slug> --week N --all` yourself and paste the output in.

## Habits that worked

- **Name the league every time**, or confirm the one it assumed.
- **Drop files in, then say so.** "Week 9 rankings are in" was the whole weekly prompt.
- **Paste ESPN pages as text.** Screenshots get misread.
- **Report moves after they process**: "I dropped the Ravens for the Browns". The
  assistant updates the roster file and commits it.
- **Ask what changed** when re-running late in the week: "anything different since
  Thursday?"
- **Make the moves yourself.** No assistant here touches your Sleeper or ESPN account.
