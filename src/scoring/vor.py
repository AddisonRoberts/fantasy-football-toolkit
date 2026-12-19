"""Value over replacement, with replacement levels derived from each league's lineup.

Projected points are not a draft board. 300 points from a QB and 300 from an RB are not
the same asset — what matters is the gap to the player you could have had instead at that
position. That gap is *value over replacement* (VOR), and it is what makes players
comparable across positions.

Replacement level is not a constant. It falls out of the league's own starting
requirements:

    dedicated starters  = teams x slots_at_that_position
    flex starters       = allocated greedily to whoever is actually best
    replacement         = the next player after all of those are gone

Which means the same player has a different VOR in each of the three leagues — League A's
two flex spots and missing DST slot produce different replacement levels than League C's
single flex. That is the point.

Worked example, League A (10 teams, QB/RB/RB/WR/WR/TE/FLEX/FLEX/K):
    dedicated -> QB 10, RB 20, WR 20, TE 10, K 10
    20 flex slots then go to the best remaining RB/WR/TE, wherever they come from
    if 11 of those are RBs, RB replacement is RB32, not RB21
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .engine import ScoredBoard, ScoredPlayer

# Sleeper roster slot -> positions eligible to fill it.
FLEX_SLOTS: dict[str, frozenset[str]] = {
    "FLEX": frozenset({"RB", "WR", "TE"}),
    "WRRB_FLEX": frozenset({"RB", "WR"}),
    "REC_FLEX": frozenset({"WR", "TE"}),
    "SUPER_FLEX": frozenset({"QB", "RB", "WR", "TE"}),
    "IDP_FLEX": frozenset({"DL", "LB", "DB"}),
}
DEDICATED = {"QB", "RB", "WR", "TE", "K", "DEF", "DST"}
BENCH_SLOTS = {"BN", "IR", "TAXI"}

# Sleeper writes team defenses as DEF; FantasyPros and ESPN write DST.
POSITION_ALIASES = {"DST": "DEF"}


def _norm(pos: str) -> str:
    return POSITION_ALIASES.get(pos.upper(), pos.upper())


@dataclass
class ReplacementLevel:
    position: str
    dedicated_starters: int
    flex_starters: int
    replacement_index: int
    replacement_points: float
    replacement_player: str | None

    @property
    def total_starters(self) -> int:
        return self.dedicated_starters + self.flex_starters


@dataclass
class VORPlayer:
    player: ScoredPlayer
    vor: float
    vor_rank: int
    adp: float | None
    tier: int | None
    bye: int | None
    ecr: int | None
    spread: int | None = None  # expert disagreement across ranking sources
    blend: object | None = None  # scoring.blend.BlendedPlayer — model disagreement
    vol: object | None = None    # scoring.volatility.Volatility — 2025 realised
    sharks: object | None = None # sources.draftsharks.SharksPlayer — injury risk, DS take
    signal: object | None = None  # sources.underdog.UsageSignal, when available
    upside: object | None = None  # scoring.upside.UpsideScore — ceiling/youth, late rounds
    # Current injury designation, straight from the Sleeper player record. Season
    # projections are what a HEALTHY player scores, so anything reading this row for a
    # roster decision — the trade board especially — has to be able to see that the
    # number describes a man who is not playing. Empty when unknown.
    status: str = ""
    # Rank from each REDRAFT source, keyed by source name. Kept per-source rather than
    # averaged: the disagreement is the signal, and collapsing it to one number is the
    # thing this project deliberately refuses to do.
    source_ranks: dict = field(default_factory=dict)

    @property
    def name(self) -> str:
        return self.player.name

    @property
    def position(self) -> str:
        return _norm(self.player.position)

    @property
    def points(self) -> float:
        return self.player.points

    @property
    def value_gap(self) -> float | None:
        """ADP minus VOR rank. Positive = the market undervalues him *for this league*.

        This is where a league's scoring quirks turn into actual draft edge: a player
        the field prices at pick 60 who is worth pick 35 here.
        """
        return None if self.adp is None else self.adp - self.vor_rank


def compute_replacement_levels(
    board: ScoredBoard, roster_positions: list[str], teams: int
) -> dict[str, ReplacementLevel]:
    """Replacement level per position, with flex allocated to whoever is actually best."""
    dedicated: dict[str, int] = {}
    flex_counts: dict[frozenset[str], int] = {}

    for slot in roster_positions:
        slot = slot.upper()
        if slot in BENCH_SLOTS:
            continue
        if slot in DEDICATED:
            dedicated[_norm(slot)] = dedicated.get(_norm(slot), 0) + 1
        elif slot in FLEX_SLOTS:
            key = FLEX_SLOTS[slot]
            flex_counts[key] = flex_counts.get(key, 0) + 1

    dedicated = {p: n * teams for p, n in dedicated.items()}

    by_pos: dict[str, list[ScoredPlayer]] = {}
    for pl in board.players:
        by_pos.setdefault(_norm(pl.position), []).append(pl)
    for lst in by_pos.values():
        lst.sort(key=lambda p: -p.points)

    # Players already claimed by dedicated slots are off the table for flex.
    taken = {p: dedicated.get(p, 0) for p in by_pos}
    flex_alloc: dict[str, int] = {p: 0 for p in by_pos}

    for eligible, count in flex_counts.items():
        slots = count * teams
        for _ in range(slots):
            best_pos, best_pts = None, None
            for pos in eligible:
                pos = _norm(pos)
                pool = by_pos.get(pos)
                if not pool:
                    continue
                idx = taken.get(pos, 0)
                if idx >= len(pool):
                    continue
                pts = pool[idx].points
                if best_pts is None or pts > best_pts:
                    best_pos, best_pts = pos, pts
            if best_pos is None:
                break
            taken[best_pos] += 1
            flex_alloc[best_pos] += 1

    levels: dict[str, ReplacementLevel] = {}
    for pos, pool in by_pos.items():
        ded = dedicated.get(pos, 0)
        flx = flex_alloc.get(pos, 0)
        if ded == 0 and flx == 0:
            continue  # position has no starting slot in this league (e.g. DEF in League A)
        idx = min(ded + flx, len(pool) - 1)
        levels[pos] = ReplacementLevel(
            position=pos,
            dedicated_starters=ded,
            flex_starters=flx,
            replacement_index=idx,
            replacement_points=pool[idx].points if pool else 0.0,
            replacement_player=pool[idx].name if pool else None,
        )
    return levels


def build_vor_board(
    board: ScoredBoard,
    roster_positions: list[str],
    teams: int,
    *,
    adp_field: str = "adp_ppr",
    rankings=None,
    signals=None,
    normalize=None,
    blend=None,
    volatility=None,
    sharks=None,
    players_meta=None,
) -> tuple[list[VORPlayer], dict[str, ReplacementLevel]]:
    """Rank every player by value over replacement for this league."""
    levels = compute_replacement_levels(board, roster_positions, teams)

    out: list[VORPlayer] = []
    for pl in board.players:
        pos = _norm(pl.position)
        lvl = levels.get(pos)
        if lvl is None:
            continue  # unstartable here — League A defenses, IDP, etc.
        adp = pl.stats.get(adp_field)
        if adp is not None and adp >= 999:
            adp = None
        r = rankings.get(pl.name) if rankings else None
        sg = signals.get(normalize(pl.name)) if (signals and normalize) else None
        bl = blend.get(normalize(pl.name)) if (blend and normalize) else None
        vl = volatility.get(normalize(pl.name)) if (volatility and normalize) else None
        sk = sharks.get(normalize(pl.name)) if (sharks and normalize) else None
        meta_row = (players_meta or {}).get(str(pl.player_id)) or {}
        out.append(
            VORPlayer(
                player=pl,
                vor=round(pl.points - lvl.replacement_points, 2),
                vor_rank=0,
                adp=adp,
                tier=r.tier if r else None,
                bye=r.bye if r else None,
                # Tiers/bye come from the primary (tier-carrying) export; ECR must come
                # from a consensus source or the label lies. See uploads.consensus().
                ecr=(cons.rank if (cons := (rankings.consensus(pl.name) if rankings
                                            else None)) else None),
                spread=rankings.disagreement(pl.name) if rankings else None,
                source_ranks=rankings.ranks(pl.name) if rankings else {},
                signal=sg,
                blend=bl,
                vol=vl,
                sharks=sk,
                status=(meta_row.get("injury_status") or "").strip(),
            )
        )

    out.sort(key=lambda v: -v.vor)
    for i, v in enumerate(out, 1):
        v.vor_rank = i

    # Ceiling/youth, for the rounds where the median projection has stopped saying
    # anything useful. Attached to every player; the caller decides when it should lead.
    if normalize:
        from .upside import build_upside
        up = build_upside(out, rankings, players_meta or {}, sharks or {}, normalize)
        for v in out:
            v.upside = up.get(normalize(v.name))
    return out, levels


def snake_picks(slot: int, teams: int, rounds: int) -> list[int]:
    """Overall pick numbers for a draft slot in a snake draft."""
    return [
        (r - 1) * teams + (slot if r % 2 else teams - slot + 1)
        for r in range(1, rounds + 1)
    ]
