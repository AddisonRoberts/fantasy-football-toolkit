"""Upside scoring for the late rounds, where median projections stop being useful.

Projections regress to the mean. That is correct behaviour and it makes them structurally
blind to exactly what you want after round 9: a 21-year-old who has never taken an NFL
snap gets a low median *by construction*, not by judgement. Every late flier on a real
roster shows negative VOR for this reason — the model is not saying he is bad, it is
saying it has nothing to go on.

So once the board is picked over, rank by **ceiling and youth** instead. This combines
six signals, each of which sees something the median projection cannot:

| Signal | Source | What it catches |
|---|---|---|
| **Dynasty vs redraft rank** | FantasyPros dynasty export | Youth and long-term role. A player 40th in redraft but 15th in dynasty is young with a rising role — the cleanest free upside signal there is. |
| **Best-ball vs redraft rank** | FantasyPros best-ball export | Ceiling. Best-ball drafters chase spike weeks because they have no lineup decisions, so their rank *is* a ceiling opinion. |
| **Rookie upside/bust stars** | FantasyPros rookie export | Human grading of exactly the players projections cannot price. |
| **Ceiling minus median** | Draft Sharks | The source's own view of a player's range. |
| **Age** | FantasyPros dynasty export | Breakouts cluster young; a 30-year-old's ceiling is his floor. |
| **Depth chart + experience** | Sleeper player dump | A rookie at depth 1 has a job; a rookie at depth 3 needs two injuries. |

## Every comparison is against the player's own position

The first build ranked Tua Tagovailoa and Michael Penix as top-five upside plays, which is
obviously wrong, and the reason generalises. Two of these signals carry a positional bias
that has nothing to do with any individual:

- **Dynasty ranks positions differently on purpose.** Measured against this redraft
  export, the median dynasty-minus-redraft delta is **QB +20, TE +8, WR -1, RB -24** — a
  44-rank swing between QB and RB that is entirely about career length. Read raw, it
  scores every quarterback as a breakout and penalises every running back.
- **Ceiling-minus-median is measured in points, and positions score on different
  scales.** Median gap: **QB +106, RB +102, WR +75, TE +51**. A flat threshold flags
  almost every QB and almost no TE.

So both are centred on the **position's own median**, computed from the loaded data rather
than hardcoded, so they stay correct if the exports change. What survives is what the
signal was supposed to mean: unusual *for a player at this position*.

## Depth chart is a multiplier, because without snaps there is no ceiling

Every other signal here describes what a player might become. Depth chart describes
whether he can get on the field to do it, which is a precondition rather than another
opinion to average in. Ranked ninth on his own team, a receiver has no 2026 path however
much dynasty likes him — that is a lottery ticket with no ticket.

Scored additively this was far too weak: a WR9 still cleared the "upside" label. As a
multiplier it separates cleanly. On the current data the depth-1 names are exactly the
ones worth a late pick, and the buried ones fall away.

**K and DST are excluded outright.** They are streamed weekly, so a ceiling is not a
reason to spend a pick on one.

## The analyst-note metrics were tried here and do not belong

Feeding `sources.fpnotes` YPRR and target share into this score was built and measured:
**0 of 91 bench slots changed** across 5 seeds x 3 leagues. The term fired for only 10 of
558 players, and they were Nacua, Smith-Njigba, St. Brown, Chase, Flowers, Kittle,
LaPorta — first- and second-round picks, gone long before a bench pick is made.

The reason is structural, not a tuning problem. Those metrics describe **2025 NFL
production**; this model targets players who have **no** 2025 NFL production, which is
exactly why their median is low and why they last until round 12. The two populations
barely intersect. Where they appeared to, the number turned out to be a college figure —
see `fpnotes` on the rookie constraint. Do not re-add it.

Every component is optional. A player missing from four of the six still scores on what
is known, and `reasons` says which fired — so a high score is never a black box.

**This does not replace VOR.** It is used when VOR has stopped discriminating, which the
caller decides. Ranking round 3 by ceiling would be a mistake: there, the median is
informative and scarcity is what matters.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field


@dataclass
class UpsideScore:
    score: float
    reasons: list[str] = field(default_factory=list)
    age: int | None = None
    is_rookie: bool = False
    depth: int | None = None

    def label(self) -> str:
        if self.score >= 55:
            return "HIGH UPSIDE"
        if self.score >= 30:
            return "upside"
        return ""


def _delta_points(delta: float | None, *, cap: float = 30.0, per: float = 0.5) -> float:
    """Rank delta -> points, saturating so one huge gap can't dominate."""
    if delta is None:
        return 0.0
    return max(-cap, min(cap, delta * per))


def _pos(p) -> str:
    """Position from a ranking row, which stores it as 'WR12'."""
    return (p.position or "").rstrip("0123456789").upper()


def _position_medians(pairs: dict[str, list[float]]) -> dict[str, float]:
    return {k: statistics.median(v) for k, v in pairs.items() if len(v) >= 8}


def build_upside(
    rows,
    rankings,
    sleeper_players: dict,
    sharks: dict,
    normalize,
) -> dict[str, UpsideScore]:
    """Upside score per player, keyed by normalized name."""
    dyn = rankings.source("fp_dynasty") if rankings else None
    bb = rankings.source("fp_bestball") if rankings else None
    rook = rankings.source("fp_rookie") if rankings else None
    redraft = rankings.source("fantasypros") if rankings else None

    # Positional baselines, from the data itself. See the module docstring: without
    # these, both rank-delta and ceiling-gap measure the position, not the player.
    dyn_by_pos: dict[str, list[float]] = {}
    if dyn and redraft:
        for k, d in dyn.players.items():
            if k in redraft.players:
                dyn_by_pos.setdefault(_pos(d), []).append(redraft.players[k].rank - d.rank)
    dyn_med = _position_medians(dyn_by_pos)

    bb_by_pos: dict[str, list[float]] = {}
    if bb and redraft:
        for k, d in bb.players.items():
            if k in redraft.players:
                bb_by_pos.setdefault(_pos(d), []).append(redraft.players[k].rank - d.rank)
    bb_med = _position_medians(bb_by_pos)

    ceil_by_pos: dict[str, list[float]] = {}
    for sp in (sharks or {}).values():
        if getattr(sp, "ceiling_proj", None) and getattr(sp, "ds_proj", None):
            ceil_by_pos.setdefault(sp.position, []).append(sp.ceiling_proj - sp.ds_proj)
    ceil_med = _position_medians(ceil_by_pos)


    out: dict[str, UpsideScore] = {}
    for r in rows:
        # Streamed weekly — ceiling is never a reason to spend a pick on one.
        if r.position in {"K", "DEF", "DST"}:
            continue
        key = normalize(r.name)
        score = 0.0
        reasons: list[str] = []

        base_rank = None
        if redraft and key in redraft.players:
            base_rank = redraft.players[key].rank

        age = None
        # Dynasty vs redraft — the strongest single signal, and it carries age.
        if dyn and key in dyn.players:
            d = dyn.players[key]
            age = d.age
            if base_rank is not None:
                # Centred on this position's median delta, so what is left is how much
                # dynasty likes HIM beyond how much it likes his position.
                delta = (base_rank - d.rank) - dyn_med.get(r.position, 0.0)
                if abs(delta) >= 15:
                    score += _delta_points(delta)
                    reasons.append(f"dynasty {d.rank} vs redraft {base_rank} "
                                   f"({delta:+.0f} vs {r.position} norm)")

        # Best-ball vs redraft — an independent read on ceiling.
        if bb and key in bb.players and base_rank is not None:
            delta = (base_rank - bb.players[key].rank) - bb_med.get(r.position, 0.0)
            if abs(delta) >= 15:
                score += _delta_points(delta, cap=20.0, per=0.4)
                reasons.append(f"best-ball {bb.players[key].rank} ({delta:+.0f} vs norm)")

        # Rookie grading.
        is_rookie = False
        if rook and key in rook.players:
            is_rookie = True
            rp = rook.players[key]
            age = age or rp.age
            if rp.upside_stars:
                score += (rp.upside_stars - 3) * 9
                reasons.append(f"rookie upside {rp.upside_stars}/5")
            if rp.bust_stars and rp.bust_stars >= 4:
                score -= 6
                reasons.append(f"bust risk {rp.bust_stars}/5")

        # Draft Sharks' own ceiling-over-median.
        sk = sharks.get(key) if sharks else None
        if sk and sk.ceiling_proj and sk.ds_proj:
            # Points, so QB gaps dwarf TE gaps for reasons of scale. Compare to the
            # position's median gap, not to a flat number.
            gap = sk.ceiling_proj - sk.ds_proj
            excess = gap - ceil_med.get(sk.position, 0.0)
            if excess > 15:
                score += min(25.0, (excess - 15) * 0.25)
                reasons.append(f"ceiling +{gap:.0f} ({excess:+.0f} vs {sk.position} norm)")

        # Age and role, from the Sleeper dump.
        meta = sleeper_players.get(str(r.player.player_id), {}) if sleeper_players else {}
        age = age or meta.get("age")
        yrs = meta.get("years_exp")
        depth = meta.get("depth_chart_order")

        if age is not None:
            if age <= 22:
                score += 12
                reasons.append(f"age {age}")
            elif age <= 24:
                score += 6
                reasons.append(f"age {age}")
            elif age >= 30:
                score -= 12
                reasons.append(f"age {age}")
            elif age >= 28:
                score -= 6
                reasons.append(f"age {age}")

        if yrs == 0:
            is_rookie = True
        if is_rookie and depth == 1:
            score += 14
            reasons.append("rookie starting role (depth 1)")

        # Gate, not a nudge — see the docstring. A buried player's ceiling is unreachable
        # this season no matter what the other signals say about his talent.
        if score > 0 and depth:
            mult = {1: 1.0, 2: 0.85, 3: 0.5}.get(depth, 0.25)
            if mult < 1.0:
                score *= mult
                reasons.append(f"depth {depth} on his own team (x{mult:g})")
        elif score > 0 and depth is None:
            score *= 0.8  # no listed role; don't fully credit, don't kill it

        out[key] = UpsideScore(round(score, 1), reasons, age, is_rookie, depth)
    return out
