# Draft day

Keep this open during the draft.

## Pick the right mode

| Platform | Command | What you do |
|---|---|---|
| Sleeper | `./ff live <slug>` | Nothing. Picks are read automatically |
| Sleeper mock draft | `./ff live <slug> --draft-id <id from the mock's URL> --refresh 3` | Nothing. Practice with your league's scoring in Sleeper's own mock room |
| ESPN (any OS) | `./ff live <slug> --feed ~/feed.txt` | After each pick: copy ESPN's **whole** picks feed, save it over the same file, re-run |
| ESPN (Mac) | `./board -w <slug>` | Copy the whole feed. It re-renders on every copy |
| No time to run anything | `./ff sheet <slug> --out sheet.txt`, printed beforehand | Take the highest name not yet gone |

**ESPN: always paste the whole feed, never single picks.** It recomputes from scratch, so
re-copying is always safe and one missed pick can't silently corrupt everything after it.
Anything it can't match is listed under `UNMATCHED` instead of being dropped.

The feed's `R1, P2 - <team name>` lines are how your own picks are found, and they're
skipped when matching player names (team names are full of player names).

## What to actually look at

When it's your turn, the top of the screen tells you what to do:

```
Pick 22 of 150  |  >>> YOU ARE ON THE CLOCK <<<
your team (2): Jahmyr Gibbs (RB), Brock Bowers (TE)
still need: FLEXx1, Kx1, QBx1, RBx1, WRx2
last 8 picks: RB 4, QB 3, WR 1
tiers: RB: 2 left in tier 3  <-- THIN

SUGGESTED (VOR weighted by what you still need to start)
   Derrick Henry        RB   VOR   64.7   fills RB starter; only 2 left in tier 3
```

**Read it in this order:**

1. **SUGGESTED** — the answer. It already accounts for your roster holes.
2. **still need** — sanity check. Don't finish the draft without a QB.
3. **tiers ... THIN** — a cliff is coming at that position; act now or accept the drop.
4. **cost of waiting** — how much you lose by taking a different position this round.

Everything else on screen is supporting detail. Ignore it unless two players are close.

---

## The columns, in plain English

Only matters when you're deciding between two players.

| Column | Means |
|---|---|
| **VOR** | How much better than a waiver-wire replacement. **This is the ranking.** |
| **PTS** | Projected season points in *this* league's scoring |
| **TIER** | Players in the same tier are roughly interchangeable. Cliffs are between tiers. |
| **ADP** | Where the rest of the world drafts him |
| **EDGE** | ADP minus our rank. **Big positive = he'll last longer than he should.** |
| **SPRD** | How much the ranking experts disagree. Big = do your own thinking. |
| **MODELS** | How much the two projection models disagree. Big = less confident. |
| **INJ** | Injury risk %. `!` means 70%+. |
| **FLOOR / CEIL** | His worst and best weeks last year |
| **CV** | How erratic he was. High = boom/bust. |
| **EFF** | 2025 points vs what his usage deserved. `regress↓` = got lucky. |

---

## Looking up one player

```bash
python -m scoring player <slug> henry
```

Everything known about him in one screen, including Draft Sharks' written take.
Use it when you're torn.

---

