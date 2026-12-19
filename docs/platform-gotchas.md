# Platform gotchas

Quirks of Sleeper and ESPN that each produced a wrong answer at least once this season.

## Sleeper

### On Sleeper, a free-agent add only exists between the waiver run and kickoff

Every player whose game has started goes back on waivers until the next run (Wednesday
~3am in both Sleeper leagues). So "unclaimed last week" does **not** mean "free agent
today". On Tuesday nearly everyone who played Sunday is a claim. The instant, priority-free
add window runs from the Wednesday run to that player's next kickoff.

Got wrong on 2026-10-13: Allgeier was called a free agent ("no priority cost") on a Tuesday;
it turned out he was a waiver claim. When recommending a priority-free add, say which
window it falls in.

### An IR player who is no longer eligible locks the whole roster

Sleeper blocks every add while the IR slot holds someone the league's rules no longer
allow there (`settings.reserve_allow_out / _doubtful / _na / _sus ...`). League A allows Out
but **not Doubtful**. It has bitten twice, both times through Breece Hall: week 4
(upgraded to Questionable) and week 6 (Out to Doubtful, the same day Jalen Hurts went
Out and a QB was needed). The board now prints `!! ... NOT IR-eligible` under the IR line
(`lineup.ir_eligible`). When planning a move, check this first. The order of operations
is: open a spot, move the ineligible player off IR, move the new injury on, then add.

### Sleeper's roster endpoint lags its transaction endpoint

`GET /league/{id}/transactions/{week}` can report an add as `complete` minutes before
`GET /league/{id}/rosters` includes that player. Both were read live with `ttl=0`; the
cache was not involved and `ttl=0` does force a miss (verified).

**When the two disagree, the transaction log is ahead — not wrong.** A completed
`free_agent` add for a player who is absent from the roster payload means *propagating*,
not *failed*. Say so, wait, and re-read.

This cost a real user three rounds of "check your app, I'm still seeing 14" about a
tight end who was already on his team. The evidence was printed in the same output that
drew the wrong conclusion from it.

Corroborate with `curl` before telling anyone their platform is wrong:

```bash
curl -s "https://api.sleeper.app/v1/league/<id>/rosters" | python3 -c "..."
```

Note also that `urllib` fails SSL verification on some Macs while `httpx` (what the
client uses) and `curl` both work — so a "raw, no project code" check has to use curl,
not urllib, or it produces a certificate error that looks like a network problem.

## ESPN

**There is no public API, and this project won't use your login.** Reading a private ESPN
league needs the `SWID` and `espn_s2` cookies from your browser session. Those are
effectively your password, so everything ESPN-side is pasted or typed in by hand. ESPN's
*public projections* are a different thing: they need no login and feed the 50/50 blend.

**Paste text, don't screenshot.** Every ESPN page the tool reads (League Rosters, free
agents, recent activity, the draft picks feed) is copied as text. A screenshot read by an
AI can misread a name or skip a row; text can't. One early-season ownership check needed a
PDF cropped team by team and read by eye. The text paste replaced it.

**A browser copy doubles each player's name.** ESPN renders the name twice in the
markup, so a copied row reads `Joe BurrowJoe Burrow`. The parsers expect this; don't
"clean" the paste first.

**`FA` and `WA` are different.** `FA` is a free agent you can add right now. `WA` is on
waivers: a claim that processes on the waiver day and can be beaten. Flattening them told
someone to "grab him now" for a player they couldn't have until Wednesday. When two
pastes disagree, the newer one wins per player. They do disagree: a receiver was `FA` in
one copy and `WA` three days later after someone dropped him.

**Locked players' lineup slots aren't visible.** Sleeper reports which slot each started
player is in. ESPN doesn't, so once a game kicks off, the tool assumes the locked player
is on your **bench** and says so. If you started him, pass `--started "Surname"`.

**Absence from the League Rosters paste means "free".** That's what makes the paste a
complete ownership map. It's also why `espn-rosters` refuses a paste missing any team:
a partial copy would free whole rosters.

**Team names contain player names.** "Lamb Chops", "Mixon It Up", "Achane Reaction". In
the draft feed, the `R1, P2 - <team name>` lines are metadata, not picks, and are skipped
when matching player names. That's also how your own picks are found: by team name.

**Some ESPN leagues have no IR slot.** Then an injured player costs a bench spot for as
long as you hold him, not just the week. The board says so and counts how many bench
spots hold players who can't play.

**Waivers may reset weekly by reverse standings** rather than rolling priority. That makes
a claim cheap for the worst teams and expensive for nobody, which changes when it's worth
claiming a speculative add. Write your league's rule into the league file.

**Two-week playoff matchups** are an ESPN option. A single spike week can't carry a
round, so floor matters more in those weeks than usual.
