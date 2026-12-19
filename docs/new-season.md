# Moving to a new season

Built and tested on the 2026 season. To use it for a later one:

1. **Set the season.** `export FF_SEASON=2027` (or edit the default in
   `src/scoring/season.py`). Every board, the projection pull and the prior-season stats
   follow it.
2. **New league IDs.** Sleeper gives a league a new ID each season. Update
   `league_id` in `leagues/leagues.json` (the old one can go in `previous_league_id`),
   then `./ff sleeper sync`.
3. **Re-read every league's settings.** Commissioners change scoring between seasons.
   Sleeper: `./ff sleeper drift`. ESPN: re-check the settings screens against
   `leagues/<slug>.md` and `leagues/scoring/<slug>.json`.
4. **New ranking exports.** Start a fresh `Uploaded-Rankings/` and `Weekly Rankings/`.
   Archive last season's elsewhere if you want them; they don't apply.
5. **Last season's usage data.** `sources/underdog.py` points at a season-specific
   Underdog Network page. Check that the new season's page exists and update the URL if
   needed. Some board labels name "2025" as the prior season; they're cosmetic.
6. **Re-run `./ff validate`.** It checks that the engine still reproduces Sleeper's own
   PPR points. If Sleeper renamed a stat key, this is where it shows.

Things that were true in 2026 and are worth re-checking rather than assuming:

- Sleeper's projection feed is undocumented. It worked all season, free and without a
  login, but it could change.
- The feed's first-down fields were broken (see `docs/scoring-tools.md`). If they're
  fixed, the estimate in `scoring/corrections.py` can be retired. Measure first.
- The FantasyPros matchup adjustment is off because it didn't beat the plain
  projection. Re-test with `./ff calibrate` once a few weeks are in.
