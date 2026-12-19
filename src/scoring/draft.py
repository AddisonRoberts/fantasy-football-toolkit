"""Pre-draft board: VOR-ranked, league-scored, with market pricing and tiers."""

from __future__ import annotations

from .uploads import RankingsBundle
from .vor import ReplacementLevel, VORPlayer, snake_picks


def print_replacement_table(levels: dict[str, ReplacementLevel], teams: int) -> None:
    print(f"Replacement levels ({teams} teams, flex allocated to best available):")
    print(f"  {'POS':5} {'DED':>4} {'FLEX':>5} {'STARTERS':>9} {'REPL PTS':>9}  REPLACEMENT PLAYER")
    for pos in sorted(levels, key=lambda p: -levels[p].total_starters):
        L = levels[pos]
        print(f"  {pos:5} {L.dedicated_starters:>4} {L.flex_starters:>5} "
              f"{L.total_starters:>9} {L.replacement_points:>9.1f}  {L.replacement_player}")


def print_board(
    rows: list[VORPlayer],
    *,
    league: str,
    top: int,
    position: str | None = None,
    slot: int | None = None,
    teams: int = 10,
    rounds: int = 15,
    rankings: RankingsBundle | None = None,
    median_cv: float = 0.56,
) -> None:
    picks = set(snake_picks(slot, teams, rounds)) if slot else set()

    if position:
        rows = [r for r in rows if r.position == position.upper()]

    has_sig = any(r.signal for r in rows[:top])
    hdr = (f"{'VOR#':>5} {'VOR':>7} {'PTS':>7}  {'POS':4} {'TM':4} {'PLAYER':23} "
           f"{'TIER':>4} {'BYE':>4} {'ADP':>6} {'EDGE':>6} {'SPRD':>5}")
    has_blend = any(r.blend and r.blend.disagreement is not None for r in rows[:top])
    if has_blend:
        hdr += f" {'MODELS':>7}"
    has_inj = any(r.sharks and r.sharks.injury_risk is not None for r in rows[:top])
    if has_inj:
        hdr += f" {'INJ':>5}"
    has_vol = any(r.vol for r in rows[:top])
    if has_vol:
        hdr += f" {'FLOOR':>6} {'CEIL':>6} {'CV':>5}"
    if has_sig:
        hdr += f" {'EFF':>6}  {'2025 SIGNAL':<22}"
    print(hdr)
    print("-" * (len(hdr) + 2))

    # Tier numbers come from consensus ECR, so in VOR order they bounce around. Break
    # only when we cross into a tier deeper than any seen so far — that's a real cliff.
    deepest_tier = 0
    for r in rows[:top]:
        if r.tier is not None and r.tier > deepest_tier:
            if deepest_tier:
                print(f"{'':>5} {'':>7} {'':>7}  ── tier {r.tier} ──")
            deepest_tier = r.tier

        marker = " <<" if r.vor_rank in picks else ""
        edge = f"{r.value_gap:+.0f}" if r.value_gap is not None else "—"
        line = (f"{r.vor_rank:>5} {r.vor:>7.1f} {r.points:>7.1f}  "
                f"{r.position:4} {str(r.player.team or '-'):4} {r.name:23} "
                f"{str(r.tier or '-'):>4} {str(r.bye or '-'):>4} "
                f"{(f'{r.adp:.0f}' if r.adp else '—'):>6} {edge:>6} "
                f"{(str(r.spread) if r.spread is not None else '-'):>5}")
        if has_blend:
            b = r.blend
            if b and b.disagreement is not None:
                # Flag when the two models are far apart -- a blended midpoint between
                # widely separated estimates is a weaker number than a tight one.
                mark = "!" if (b.disagreement_pct or 0) >= 25 else " "
                line += f" {b.disagreement:>6.0f}{mark}"
            elif b and b.single_source:
                line += f" {'1src':>7}"
            else:
                line += f" {'-':>7}"
        if has_inj:
            sk = r.sharks
            if sk and sk.injury_risk is not None:
                # High injury risk is a real cost that projections bake in only partly.
                line += f" {sk.injury_risk:>4.0f}{'!' if sk.injury_risk >= 70 else ' '}"
            else:
                line += f" {'-':>5}"
        if has_vol:
            v = r.vol
            if v:
                line += f" {v.floor:>6.1f} {v.ceiling:>6.1f} {v.cv:>5.0%}"
            else:
                line += f" {'-':>6} {'-':>6} {'-':>5}"
        if has_sig:
            sg = r.signal
            eff = f"{sg.efficiency:+.0f}%" if sg and sg.efficiency is not None else "—"
            notes = " ".join(x for x in ((sg.regression_flag if sg else ""),
                                         (sg.role_change if sg else ""),
                                         (r.vol.label(median_cv) if r.vol else ""),
                                         (_ds_take(r.sharks))) if x)
            line += f" {eff:>6}  {notes:<22}"
        print(line + marker)


def _ds_take(sk) -> str:
    """Where Draft Sharks departs sharply from consensus — their actual opinion."""
    if sk is None or sk.ds_vs_consensus is None or not sk.consensus_proj:
        return ""
    pct = sk.ds_vs_consensus / sk.consensus_proj
    if pct >= 0.12:
        return "DS-high"
    if pct <= -0.12:
        return "DS-low"
    return ""


# K and DEF are excluded from value comparisons by default. Their VOR is compressed
# (little spread above replacement) while their ADP is very late, so ADP-minus-VOR-rank
# always flags them as huge "values" — an artifact, not an edge. Both are streamed, and
# for League C the DST scoring is only partially computable anyway.
STREAMING_POSITIONS = frozenset({"K", "DEF", "DST"})


def print_values(
    rows: list[VORPlayer],
    *,
    top: int = 15,
    undervalued: bool = True,
    include_streaming: bool = False,
) -> None:
    """Players whose market price and league-specific value diverge most."""
    if not include_streaming:
        rows = [r for r in rows if r.position not in STREAMING_POSITIONS]
    have = [r for r in rows if r.value_gap is not None and r.adp and r.adp <= 200]
    have.sort(key=lambda r: -r.value_gap if undervalued else r.value_gap)
    label = "UNDERVALUED — worth more here than the market charges" if undervalued \
        else "OVERVALUED — the market charges more than they're worth here"
    print(f"\n{label}")
    print(f"  {'PLAYER':23} {'POS':4} {'VOR#':>5} {'ADP':>6} {'EDGE':>6}  {'TIER':>4}")
    for r in have[:top]:
        print(f"  {r.name:23} {r.position:4} {r.vor_rank:>5} {r.adp:>6.0f} "
              f"{r.value_gap:>+6.0f}  {str(r.tier or '-'):>4}")


def print_vona(
    rows: list[VORPlayer], slot: int, teams: int, rounds: int, *, top: int = 5
) -> None:
    """Value Over Next Available — the drop-off you eat by waiting a round.

    VOR compares a player to a season-long replacement, which is the right frame for
    "what is this player worth." On the clock the question is different: if I don't take
    a RB now, what is the best RB still there at my *next* pick? That gap is what you
    actually pay by waiting, and it is what should decide the pick.

    From slot 2 in a 10-team snake the wait is 17 picks between rounds 1 and 2, so the
    drop-off is steep early and this diverges sharply from raw VOR.

    ADP is the market clock here. It is a distribution, not a schedule — treat the
    numbers as a centre of gravity, not a guarantee.
    """
    picks = snake_picks(slot, teams, rounds)
    priced = [r for r in rows if r.adp is not None and r.position not in STREAMING_POSITIONS]

    print(f"\nVALUE OVER NEXT AVAILABLE — slot {slot}, what waiting one round costs")
    print("Positional drop-off between each pick and your following pick:\n")

    for i, pick in enumerate(picks[:6]):
        nxt = picks[i + 1] if i + 1 < len(picks) else None
        if nxt is None:
            break
        print(f"  R{i+1} pick {pick} -> R{i+2} pick {nxt}  ({nxt - pick} picks away)")
        for pos in ("RB", "WR", "TE", "QB"):
            here = [r for r in priced if r.position == pos and r.adp >= pick - 2]
            later = [r for r in priced if r.position == pos and r.adp >= nxt - 2]
            if not here or not later:
                continue
            best_now, best_later = here[0], later[0]
            drop = best_now.vor - best_later.vor
            flag = "  <-- steep" if drop >= 25 else ""
            print(f"      {pos}  now: {best_now.name:20} ({best_now.vor:6.1f})   "
                  f"then: {best_later.name:20} ({best_later.vor:6.1f})   "
                  f"cost of waiting: {drop:5.1f}{flag}")
        print()


def print_slot_plan(
    rows: list[VORPlayer], slot: int, teams: int, rounds: int, *, window: int = 3
) -> None:
    """What is realistically available at each of your picks.

    Uses ADP as the market clock: by pick N, players with ADP < N are typically gone.
    This is a planning aid, not a prediction — ADP is a distribution, not a schedule.
    """
    picks = snake_picks(slot, teams, rounds)
    # Same reason as print_values: K/DEF distort a VOR-ordered plan.
    priced = [r for r in rows if r.adp is not None and r.position not in STREAMING_POSITIONS]
    print(f"\nDraft plan from slot {slot} ({teams} teams, {rounds} rounds)")
    print("Best VOR likely available at each pick (ADP-based; treat as a range):\n")
    for rnd, pick in enumerate(picks[:10], 1):
        avail = [r for r in priced if r.adp >= pick - 2][:window]
        names = ", ".join(
            f"{r.name} ({r.position}, VOR#{r.vor_rank}, adp {r.adp:.0f})" for r in avail
        )
        print(f"  R{rnd:<2} pick {pick:>3}:  {names or '—'}")
