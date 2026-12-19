"""Printable draft-day sheet — a decision list that needs no tooling in the moment.

The live board is better *if you have time to consult it*. In a fast draft you may not.
An ESPN mock where every other team autopicks can put you on the clock seconds after
your last pick, and any loop through a terminal or a chat is too slow.

So this precomputes the decision. For each of your picks it prints a short, ordered
list of players plausibly available then, already weighted for what your roster will
need by that point. On the clock you do one thing: **take the highest name not yet
gone.** No lookup, no math, no tool.

Availability comes from ADP, which is a distribution rather than a schedule — so each
pick lists more names than you need, and the later ones are the fallbacks. Someone will
always reach; that is what the extra depth is for.

This is deliberately a worse instrument than the live board. It cannot see who was
actually taken, so it cannot spot a run or a tier emptying early. Use the live board
when there is time and this when there is not.
"""

from __future__ import annotations

from .draft import STREAMING_POSITIONS
from .vor import VORPlayer, snake_picks

# Rough roster shape to assume as the draft progresses, so the sheet suggests filling
# starters early and depth late rather than repeating the same names every round.
def _assumed_needs(round_no: int, roster_positions: list[str]) -> set[str]:
    from .vor import FLEX_SLOTS, _norm

    starters: list[str] = []
    for slot in roster_positions:
        slot = slot.upper()
        if slot in {"BN", "IR", "TAXI"}:
            continue
        starters.append("FLEX" if slot in FLEX_SLOTS else _norm(slot))

    # Assume you fill the valuable starting slots first, K/DEF last.
    priority = [s for s in starters if s not in STREAMING_POSITIONS]
    tail = [s for s in starters if s in STREAMING_POSITIONS]
    ordered = priority + tail
    filled = ordered[: round_no - 1]
    remaining = ordered[round_no - 1:]
    return set(remaining) or {"BEST"}


def build_sheet(
    rows: list[VORPlayer],
    slot: int,
    teams: int,
    rounds: int,
    roster_positions: list[str],
    *,
    per_pick: int = 8,
    max_rounds: int = 12,
) -> list[tuple[int, int, list[VORPlayer]]]:
    """(round, pick_no, candidates) for each of your picks."""
    picks = snake_picks(slot, teams, rounds)
    out = []
    for rnd, pick in enumerate(picks[:max_rounds], start=1):
        needs = _assumed_needs(rnd, roster_positions)
        endgame = rnd > rounds - 3

        pool = [
            r for r in rows
            # Plausibly still there: ADP at or beyond this pick, with a small cushion
            # so a player going slightly early still appears.
            if r.adp is not None and r.adp >= pick - 4
            and (endgame or r.position not in STREAMING_POSITIONS)
        ]
        # Prefer players who fill a slot you will still need by then.
        def rank(r: VORPlayer) -> float:
            score = r.vor
            if r.position in needs or ("FLEX" in needs and r.position in {"RB", "WR", "TE"}):
                score += 30
            if r.sharks and r.sharks.injury_risk and r.sharks.injury_risk >= 70:
                score -= 8
            return -score

        pool.sort(key=rank)
        out.append((rnd, pick, pool[:per_pick]))
    return out


def render_sheet(
    sheet: list[tuple[int, int, list[VORPlayer]]],
    *,
    league_name: str,
    slot: int,
    citation: str = "",
) -> str:
    lines = [
        f"DRAFT SHEET — {league_name}, slot {slot}",
        "Take the highest name still on the board. Cross off as they go.",
    ]
    if citation:
        lines.append(citation)
    lines.append("=" * 78)

    for rnd, pick, cands in sheet:
        lines.append("")
        lines.append(f"ROUND {rnd}  —  PICK {pick}")
        if not cands:
            lines.append("   (nothing projected available — use the live board)")
            continue
        for r in cands:
            flags = []
            if r.sharks and r.sharks.injury_risk and r.sharks.injury_risk >= 70:
                flags.append(f"INJ {r.sharks.injury_risk:.0f}%")
            if r.signal and r.signal.regression_flag.startswith("REGRESS"):
                flags.append("regress")
            if r.value_gap is not None and r.value_gap >= 20:
                flags.append(f"falls +{r.value_gap:.0f}")
            lines.append(
                f"   [ ] {r.name:24} {r.position:4} "
                f"VOR {r.vor:>6.1f}  adp {(f'{r.adp:.0f}' if r.adp else '—'):>4} "
                f" bye {str(r.bye or '-'):>2}  {' '.join(flags)}"
            )
    lines.append("")
    lines.append("-" * 78)
    lines.append("Availability is ADP-based, so treat the order as a priority list, not a")
    lines.append("prediction. If everyone at a pick is gone, drop to the next round's list.")
    return "\n".join(lines)
