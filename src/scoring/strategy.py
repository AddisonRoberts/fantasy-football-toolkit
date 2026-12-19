"""Draft shape for one league, derived from its own scoring.

The named strategies — Robust RB, Anchor RB, Hero RB, Zero RB, Late-Round QB — are all
answers to one question: **how much of your early capital goes to running back?** They are
usually argued in the abstract, as though the answer were a matter of philosophy.

It isn't. It is a property of a league's scoring rules, and it is computable. Measured on
the same player pool:

| ADP band | League B RB / WR | League A RB / WR |
|---|---|---|
| 1-24 | 98.7 / **101.2** | **119.0** / 95.9 |
| 25-48 | 43.8 / **49.1** | **62.1** / 43.7 |
| 49-72 | 9.7 / **16.9** | **27.2** / 11.6 |

Identical players, opposite conclusions. League A pays 0.5 per rushing first down, which lifts
running backs across the board, so RB stays above replacement until **ADP 77** there
against **ADP 52** in League B. Robust RB is right in one and wrong in the other,
and no generic article can tell you which is which.

So this module does not implement the strategies. It measures the two things that decide
between them, and names the one the data supports:

1. **Positional VOR by ADP band** — where your early capital buys the most.
2. **The replacement cliff** — the ADP at which the best available player at a position
   stops being a starter-quality asset. Past that point you are drafting bench, and bench
   picks should be judged on ceiling (see `scoring.upside`), not on a median that is
   pessimistic by construction about the players worth taking.

The cliff is the part worth internalising. It is not a round number, it moves per league,
and it is the moment the question changes from "who is worth the most" to "who could
become something."
"""

from __future__ import annotations

from dataclasses import dataclass, field

BANDS = [(1, 24), (25, 48), (49, 72), (73, 96), (97, 120), (121, 150)]
SKILL = ("RB", "WR", "TE", "QB")


@dataclass
class PositionShape:
    position: str
    band_vor: dict[tuple[int, int], float] = field(default_factory=dict)
    cliff_adp: float | None = None       # best available here drops below replacement
    cliff_player: str | None = None
    starters_gone_by: float | None = None  # ADP by which league-wide starters are gone


def _mean(xs) -> float | None:
    xs = list(xs)
    return sum(xs) / len(xs) if xs else None


def build_shape(rows, teams: int, roster_positions: list[str]) -> dict[str, PositionShape]:
    out: dict[str, PositionShape] = {}
    for pos in SKILL:
        sh = PositionShape(pos)
        for lo, hi in BANDS:
            m = _mean(r.vor for r in rows
                      if r.position == pos and r.adp and lo <= r.adp <= hi)
            if m is not None:
                sh.band_vor[(lo, hi)] = m
        # The cliff: walking the board in ADP order, the first player at this position
        # who is below replacement. Everyone cheaper is a bench asset by definition.
        pool = sorted((r for r in rows if r.position == pos and r.adp),
                      key=lambda r: r.adp)
        hit = next((r for r in pool if r.vor < 0), None)
        if hit:
            sh.cliff_adp, sh.cliff_player = hit.adp, hit.name
        out[pos] = sh
    return out


def recommend_shape(shape: dict[str, PositionShape]) -> tuple[str, list[str]]:
    """Name the strategy this league's own scoring supports, and say why."""
    early = [(1, 24), (25, 48)]
    rb = _mean(shape["RB"].band_vor[b] for b in early if b in shape["RB"].band_vor) or 0
    wr = _mean(shape["WR"].band_vor[b] for b in early if b in shape["WR"].band_vor) or 0
    mid = (49, 72)
    rb_mid = shape["RB"].band_vor.get(mid, 0)
    wr_mid = shape["WR"].band_vor.get(mid, 0)
    rb_cliff = shape["RB"].cliff_adp or 999
    wr_cliff = shape["WR"].cliff_adp or 999

    why: list[str] = []
    edge = rb - wr
    why.append(f"early-round VOR: RB {rb:+.0f} vs WR {wr:+.0f} ({edge:+.0f} to "
               f"{'RB' if edge > 0 else 'WR'})")
    why.append(f"replacement cliff: RB at ADP {rb_cliff:.0f}, WR at ADP {wr_cliff:.0f}")

    if edge > 12 and rb_cliff > wr_cliff:
        name = "ROBUST / ANCHOR RB"
        why.append("RB carries a real premium here AND stays startable longer than WR — "
                   "spend early capital on backs")
    elif edge > 12:
        name = "ANCHOR RB"
        why.append("RB is worth more early, but the position dries up first — take one or "
                   "two elite backs, then pivot")
    elif edge < -12:
        name = "HERO RB / WR-LEAN"
        why.append("WR outpaces RB early and RB falls below replacement sooner — one "
                   "anchor back, then receivers")
    else:
        name = "BALANCED — take the board"
        why.append("no structural edge either way; let VOR and the tier cliffs decide "
                   "pick by pick")

    if rb_mid < -10 and wr_mid > rb_mid + 8:
        why.append(f"DEAD ZONE at RB from ADP {mid[0]}-{mid[1]} (RB {rb_mid:+.0f} vs "
                   f"WR {wr_mid:+.0f}) — do not take a mid-round back just to fill RB2")
    return name, why


def render(shape: dict[str, PositionShape], league: str, teams: int,
           my_picks: list[int] | None = None, payout_note: str | None = None) -> str:
    name, why = recommend_shape(shape)
    L = [f"DRAFT SHAPE — {league}", "=" * 78, ""]
    L.append(f"  {'ADP band':>10} " + " ".join(f"{p:>10}" for p in SKILL))
    for lo, hi in BANDS:
        cells = []
        for p in SKILL:
            v = shape[p].band_vor.get((lo, hi))
            cells.append(f"{v:>10.1f}" if v is not None else f"{'—':>10}")
        L.append(f"  {f'{lo}-{hi}':>10} " + " ".join(cells))
    L.append("")
    L.append("  mean VOR of players going in each ADP band — where your capital buys most")
    L.append("")
    L.append("  REPLACEMENT CLIFF — past this ADP you are drafting bench, not starters:")
    for p in SKILL:
        sh = shape[p]
        if sh.cliff_adp:
            L.append(f"    {p:4} ADP {sh.cliff_adp:>5.0f}   (first below replacement: "
                     f"{sh.cliff_player})")
        else:
            L.append(f"    {p:4} {'never in this pool':>11}")
    if my_picks:
        L.append("")
        L.append("  your picks vs those cliffs:")
        for p in SKILL:
            c = shape[p].cliff_adp
            if not c:
                continue
            after = [x for x in my_picks if x > c]
            n = len(my_picks) - len(after)
            L.append(f"    {p:4} {n} of your {len(my_picks)} picks come before the "
                     f"{p} cliff")
    L.append("")
    L.append(f"  SUGGESTED SHAPE: {name}")
    for w in why:
        L.append(f"    - {w}")
    if payout_note:
        L.append("")
        L.append(f"  {payout_note}")
    L.append("")
    L.append("  Past a position's cliff, switch from VOR to ceiling — `scoring upside "
             f"{league}`.")
    L.append("  A low median there is why the player is still available, not a verdict "
             "on him.")
    return "\n".join(L)
