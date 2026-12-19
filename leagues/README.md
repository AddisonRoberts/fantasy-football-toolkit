# Your leagues

Nothing here is shipped with real league data. You add your own. Every command takes a
**slug**, the short name you give a league in `leagues.json` (for example `work-league`).

```
leagues/
  leagues.json            slug -> platform, league id, your username / team name
  <slug>.md               the league's rules, written out (copy _template.md)
  scoring/<slug>.json     ESPN / other platforms only: scoring in Sleeper's stat keys
  scoring/overrides/      scoring the league agreed but the platform hasn't applied yet
  rosters/<slug>.txt      ESPN only: your roster, one player per line
  rosters/<slug>-league.txt       ESPN only: every team's roster (built for you, see below)
  rosters/<slug>-freeagents.txt   ESPN only: a pasted free-agent list
  snapshots/              saved Sleeper settings, for `python -m sleeper drift`
  examples/               copy-and-edit starting points
```

## A Sleeper league (about two minutes)

Sleeper's API is public and needs no login, so almost everything is read live.

1. Copy the league URL from Sleeper: `https://sleeper.com/leagues/<long number>/...`
2. Add an entry to `leagues.json` (start from `examples/leagues.example.json`):
   `platform: "sleeper"`, the `league_id`, and `my_username` (your Sleeper username,
   which is how the tool finds your roster).
3. Run `./ff sleeper summary <slug>` to print the scoring and roster settings, and copy
   them into `<slug>.md` using `_template.md`.
4. Run `./ff sleeper sync` to save a snapshot. Later, `./ff sleeper drift` tells you if
   the commissioner changed anything.

Or use the web app instead: **Setup → + Add league**, paste the URL. That writes to
`.cache/user_leagues.json` rather than here.

## An ESPN league (about twenty minutes, once)

ESPN has no public API, and reading a private league would need your ESPN login cookies.
This project will not handle those. So an ESPN league is typed in by hand, once:

1. Open the league's **Settings** in the ESPN app or site and screenshot every scoring
   and roster screen.
2. Write them into `<slug>.md` using `_template.md`. Every rule, not just the unusual ones.
3. Translate the scoring into `scoring/<slug>.json`. Start from
   `examples/scoring-espn-example.json`: same stat keys, change the values. Anything the
   projection feed can't score (yards-allowed D/ST tiers, 0-39 kicker buckets) goes under
   `_unsupported` so the board reports it instead of quietly scoring it as zero.
4. Add the entry to `leagues.json` with `platform: "espn"`, your exact `my_team_name`,
   `teams`, and `roster_positions`.
5. After the draft, write your roster into `rosters/<slug>.txt`, starting from
   `examples/roster-example.txt`.
6. For waivers and trades, rebuild league-wide ownership from a pasted copy of ESPN's
   League Rosters page: `./ff espn-rosters <slug> "<pasted file>"`. See
   `docs/data-workflow.md`.

Run `./ff coverage <slug>` afterwards. It lists every rule the tool can't score, so you
know where its numbers are incomplete.

## The rule that matters most

**Never copy a value from one league into another league's files.** If you're not sure of
a setting, write UNKNOWN and find out. Leagues that look alike ("they're all 10-team
PPR") are exactly where this goes wrong: interceptions alone were −1, −2 and −3 across
three leagues that looked identical.
