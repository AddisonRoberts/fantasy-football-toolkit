# Lessons from a full season

This toolkit was built and used across the 2026 season for three real leagues, from the
first draft in August through the playoffs in December. Every lesson below came from a
specific wrong answer, a measurement, or both. The detail lives in the topic docs. This
is the short version, worth reading once before trusting any number.

## The three leagues behind the examples

Examples throughout the docs and code comments refer to these leagues by letter:

| | League A | League B | League C |
|---|---|---|---|
| Platform | Sleeper | Sleeper | ESPN |
| Teams / format | 10, redraft, full PPR, snake | 10, redraft, full PPR, snake | 10, redraft, full PPR, snake |
| Payout | playoffs | **winner take all** | playoffs |
| FLEX | 2 | 2 | **1** |
| IR slots | 1 | 2 | **0** |
| Passing TD | **6** | 4 | 4 |
| Interception | **−3** (plus −3 for a pick-six) | −1 | −2 |
| Rushing first down | **0.5** | none | none |
| D/ST slot | **none** | 1 | 1 (with **yards-allowed** tiers) |
| Waivers | rolling priority, Wed | rolling priority, Wed | **reverse standings, weekly reset** |
| Playoff matchups | 1 week | 1 week | **2 weeks** |
| Median game | yes | yes | no |

On paper they were the same league: ten-team PPR redraft. **They produced three different
draft boards, three different draft strategies and different weekly lineups from the same
players.**

## Scoring and rankings

1. **No ranking is portable between leagues.** Running backs moved 50-75 spots between
   League A and League B purely from the rushing first-down bonus. Compute each league's
   points from its own rules (`./ff board <slug>`); treat consensus as one input.
2. **Custom scoring is a dot product.** Sleeper's projection feed uses the same stat keys
   as its scoring settings. The engine reproduced Sleeper's own PPR totals for 556 of 557
   players, and later matched 4,450 real rostered player-weeks exactly.
3. **Some rules can't be projected, and must be reported, not zeroed.** Kicker 0-39 FG
   buckets, the D/ST points-allowed ladder, yards-allowed tiers. `./ff coverage` lists
   them. When a decision turns on one (choosing between two defenses, say), say so.
4. **The feed's first-down fields are wrong.** Receiving first downs projected at 123% of
   receptions. They're estimated from last season's conversion rates instead. Scoring the
   raw field would have inflated League A's rushing bonus about 2.2 times.
5. **Draft strategy is a property of the league's scoring, not a philosophy.** Measured on
   the same player pool, League A's first-down bonus favored running backs early
   (Robust/Anchor RB); the other two came out balanced. Run `./ff strategy <slug>` instead
   of reading a generic "Zero RB" article.

## Projections and their error bar

6. **A weekly projection misses by about 6 points per player on average.** Measured all
   season with `./ff calibrate`. So a 2-point gap between two starters is noise. Present
   it as a coin flip, with a tiebreaker.
7. **The FantasyPros matchup adjustment didn't help, so it's off.** Through five weeks it
   never beat the plain projection in either Sleeper league (5.96 vs 5.91 average error;
   6.54 vs 6.49). The FantasyPros number is still shown as a second opinion. Re-test with
   `calibrate` before turning anything like it back on.
8. **Weekly projections are matchup-blind.** A player's own Sleeper projection barely
   moved week to week (median 2% variation), and ESPN's even less meaningfully. Don't
   build floor/ceiling or playoff-week projections from them.
9. **A wide gap between the two projection models means low confidence, not a worse
   player.** A midpoint between 150 and 206 is a weaker number than one between 212 and
   215.

## Injuries and timing

10. **An early-week "Out" is provisional.** One star receiver read Out on Tuesday, was
    benched on that basis, cleared late in the week, and scored 18.8 on the bench.
    Official designations come with the final injury report two days before kickoff.
11. **"Questionable" usually plays.** It's reported, not acted on. `!!` marks
    Out/Doubtful/IR.
12. **Injury status must come from the live projections row, not the daily player dump.**
    The dump is cached a day. A receiver showed as IR hours after being upgraded, and was
    held out of two lineups.
13. **A stale export can look like a bad matchup.** A ranking file saved Tuesday still
    priced an injury the player was cleared of Friday. The tool read it as an 11-point
    "matchup" and benched a top-five receiver. It now checks news dates against the file's
    age.
14. **Locked players stay where they are.** After a Thursday game, the optimizer told one
    league to bench a tight end already locked into FLEX. Locks come from the NFL schedule
    and are respected. On ESPN, which doesn't report slots, locked players are assumed
    benched unless you say otherwise.
15. **An unresolved name is reported missing, never guessed.** An injured running back
    with no projection fuzzy-matched to a team code and turned into the Cardinals defense,
    complete with a "drop ARI DEF" suggestion.

## Rosters and waivers

16. **A pending claim isn't a move.** Record it only after it processes. A claim recorded
    early was wrong the next morning.
17. **On Sleeper, a "free agent" only exists between the waiver run and kickoff.** Called
    a player a free add on a Tuesday; he was a waiver claim until Wednesday.
18. **An IR player who's no longer IR-eligible locks the whole roster** on Sleeper. Check
    eligibility before planning a move. The order is: open a spot, move the ineligible
    player off IR, move the new injury on, then add.
19. **The transaction log runs ahead of the roster.** A completed add can be missing from
    the roster endpoint for minutes. That means "still propagating", not "failed".
20. **Season VOR is a per-season number; a backup at a one-slot position collects it in
    one week.** A "20-point cliff" for a backup QB is about 1 point a week, collected once,
    on the starter's bye. Divide before recommending a claim.
21. **Never offer to drop a current starter for a bench upgrade**, and judge drops on this
    week's projection, not the August forecast. The first version offered a league's
    RB1-that-week, rated −122 on his preseason value, for a backup quarterback.
22. **Empty slots need fillers, not "no upgrades".** With a QB and K both on bye, the
    waiver list said "none" because it skipped empty slots.
23. **In a league with no IR slot, an injured player costs the roster spot**, not just the
    week. Weigh a hold as weeks out × bench spot.

## Drafting

24. **Best-available VOR alone drafts four kickers and no quarterback.** Suggestions weigh
    VOR by unfilled starting slots. On the same seeded mock, need-aware drafting gave
    2,159 projected starting points with a full lineup; naive VOR gave 1,643 with two
    empty slots.
25. **Time kickers and defenses by supply, not by round.** Counting how many startable
    ones remain and how fast they're going gave zero empty K/DEF slots across every seeded
    mock.
26. **Bench picks go to running backs and receivers with a path to snaps**, never a backup
    QB. See `docs/league-strategy.md`.
27. **The upside model is roster-blind unless told the roster.** Without `--have` it
    ranked a third tight end first in a one-TE league, and one real draft came out
    TE-heavy because of it.
28. **Keep every ranking export.** The newest counts; the older ones show who moved, which
    is news before the projections catch up.
29. **ESPN drafts: paste the whole feed every time.** Typing picks one by one drifts when
    one is missed. A stateless re-read of the full feed can't.

## Payout and format change what "good" means

30. **Winner-take-all rewards variance.** Second place pays the same as last, so high
    week-to-week variance is an asset there. In leagues that pay for reaching the
    playoffs, floor beats ceiling.
31. **A median game halves schedule luck.** Half of every week is "did you beat the
    league median", so raw points matter more and a soft opponent matters less. It raises
    the cost of volatility without removing the reason for it. Say which one is driving a
    recommendation.
32. **Two-week playoff matchups favor consistency.** One spike week can't carry a round.
33. **Keeper settings can be inert.** Both Sleeper leagues reported one keeper allowed,
    and neither had ever used it. Ask; don't stash next-year assets on a setting.

## Working with an AI assistant

34. **Always name the league.** Most bad recommendations were well reasoned and computed
    against the wrong league.
35. **Text over screenshots.** Paste ESPN pages as text. An AI reading a cropped image is
    the least reliable link in the chain.
36. **Ask for the data age.** Every board reports how old its projections, exports and
    roster files are. A confident lineup from Tuesday's data is Tuesday's lineup.
37. **Check its work against the platform** when the stakes are real. Anything that moves
    a roster still happens in the Sleeper or ESPN app, by you.
