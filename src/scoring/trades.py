"""Who to trade with, what to offer, and — the harder question — when.

## A trade must improve both lineups or it will not be accepted

The naive search ranks offers by what *you* gain, which produces a list of things
nobody will agree to. Every candidate here is scored on the change to **both** teams'
projected starting totals under this league's own scoring, and ranked by the
**smaller** of the two gains. A deal where you gain 50 and they gain 0.4 is not a deal;
ranking on the minimum surfaces the balanced ones instead.

This is also why a trade is measured on **season** projections rather than the weekly
matchup-adjusted number. A trade is a rest-of-season bet, and one soft matchup is not a
reason to move an asset.

## Surplus is a lineup fact, not a count

Six receivers is not surplus if only four are startable and the lineup uses four. What
matters is startable bodies *beyond what the lineup can play* — computed by filling the
league's own slots greedily, then asking who is left over and still above replacement.
Under League B's two FLEX seats a fifth good receiver is genuinely spare; under League C's
single FLEX the same roster is not.

## The `when` is the part that is usually missed

A roster's willingness to trade is not constant. It spikes when something breaks, and
those moments are visible in data this project already pulls:

- **An injured starter** at a position where you have spare startable bodies. They need
  a body this week, which is the only time a fair price is available for depth.
- **A bye-week crunch** — an upcoming week where their lineup cannot be filled. Found
  with the same `bye_report` the weekly board uses, so it agrees with it by construction.
- **A structural hole** — a starting slot they are filling with a below-replacement
  player, all season, with no free agent who fixes it.

A team with none of these is not a trade partner however well the rosters fit on paper,
and saying so is more useful than another list of offers that will be declined.

## Season projections do not know who is hurt

A full-season number is what a healthy player scores. Four days after knee surgery the
feed still had Brock Bowers at 239.5 and a receiver designated Out at 249.9, and the
search happily built offers around both — telling the user that the other manager would
*gain* 12.8 points by taking an injured tight end.

Discounting the projection would need a return date nobody has, so it is **not**
modelled. Instead every sidelined player in an offer is marked, on both sides, with the
plain statement that his number is a healthy-season projection. That keeps the failure
visible rather than priced wrongly: the user can see they are shopping an injured asset,
and can see when an incoming piece is one.

**Marking the players in the offer is not enough.** An offer can be propped up by an
injured man who never appears in it — trade away your only healthy tight end and the
greedy fill quietly promotes the one on IR, at his full healthy season total, and the
deal scores +18.3. Real case: sending Harold Fannin for David Montgomery, with Brock
Bowers sitting on IR after knee surgery and counted at 226 points. The season total is
not wrong about the season; it is silent about the three weeks with nobody to start.

So each side's post-trade lineup is re-filled and checked for a **hollow slot**: a
starting slot that ends up occupied by somebody who is not playing. That is reported as
what it is — a hole the projection cannot see — rather than folded into the gain.
"""

from __future__ import annotations

import collections
import itertools
from dataclasses import dataclass, field

from .vor import FLEX_SLOTS, _norm

BENCH_SLOTS = {"BN", "IR", "TAXI"}

# A two-sided gain smaller than this is inside projection noise on both sides.
MIN_MUTUAL_GAIN = 5.0

# How bad an upcoming week has to be before it counts as a reason to deal.
BYE_CRUNCH = 12.0

STREAMING = {"K", "DEF", "DST"}


def sidelined_in(players: list) -> list:
    """Those in this group who are currently ruled out. See the module docstring."""
    from .lineup import is_sidelined
    return [p for p in players if is_sidelined(p)]


@dataclass
class TeamShape:
    """What a roster can play, what it cannot, and what it has going spare."""

    team: str
    total: float = 0.0
    starters: list = field(default_factory=list)
    bench: list = field(default_factory=list)
    surplus: dict[str, list] = field(default_factory=dict)   # startable and unused
    weak_slots: list[str] = field(default_factory=list)      # started below replacement
    injured: list = field(default_factory=list)
    bye_crunch: list[tuple[int, float]] = field(default_factory=list)
    hollow: list[str] = field(default_factory=list)   # slots filled by a non-playing man

    @property
    def triggers(self) -> list[str]:
        out = []
        for p in self.injured:
            out.append(f"{p.name} ({p.position}) {p.status}")
        for wk, delta in self.bye_crunch:
            out.append(f"week {wk} short by {abs(delta):.0f}")
        for s in self.weak_slots:
            out.append(f"{s} started below replacement")
        return out


@dataclass
class TradeIdea:
    partner: str
    give: list
    get: list
    my_gain: float
    their_gain: float
    reasons: list[str] = field(default_factory=list)
    # Slots that a NOT-PLAYING player would fill after this trade, per side. The gain
    # above counts him at his healthy season total; these weeks have nobody.
    hollow_mine: list = field(default_factory=list)
    hollow_theirs: list = field(default_factory=list)

    @property
    def balance(self) -> float:
        """The smaller of the two gains — how likely this is to be accepted."""
        return min(self.my_gain, self.their_gain)


def _fill(players: list, roster_positions: list[str]):
    """Greedy lineup fill. Returns (total, starters, leftovers, unfilled slot names)."""
    slots = [s.upper() for s in roster_positions if s.upper() not in BENCH_SLOTS]
    slots.sort(key=lambda s: s in FLEX_SLOTS)
    pool = sorted(players, key=lambda p: -p.points)
    used, total, starters, holes = set(), 0.0, [], []
    for slot in slots:
        eligible = FLEX_SLOTS.get(slot, {_norm(slot)})
        hit = next((i for i, p in enumerate(pool)
                    if i not in used and p.position in eligible), None)
        if hit is None:
            holes.append(slot)
            continue
        used.add(hit)
        total += pool[hit].points
        starters.append((slot, pool[hit]))
    return total, starters, [p for i, p in enumerate(pool) if i not in used], holes


def lineup_total(players: list, roster_positions: list[str]) -> float:
    return _fill(players, roster_positions)[0]


def hollow_slots(players: list, roster_positions: list[str]) -> list[str]:
    """Starting slots that would be filled by somebody who is not playing.

    The season projection counts a sidelined starter at his healthy total, so a lineup
    can look complete while having nobody to start. See the module docstring.
    """
    from .lineup import is_sidelined

    _t, starters, _l, _h = _fill(players, roster_positions)
    return [f"{slot} ({p.name})" for slot, p in starters if is_sidelined(p)]


def shape(team: str, players: list, roster_positions: list[str], levels: dict,
          *, bye_report=None) -> TeamShape:
    """What this roster can play, what it is missing, and why it might deal."""
    total, starters, leftovers, _holes = _fill(players, roster_positions)
    sh = TeamShape(team=team, total=round(total, 1),
                   starters=[p for _s, p in starters], bench=leftovers)

    def repl(pos: str) -> float:
        lv = levels.get(pos)
        return getattr(lv, "replacement_points", 0.0) if lv else 0.0

    # Surplus: startable, and the lineup has no seat for him.
    by_pos: dict[str, list] = collections.defaultdict(list)
    for p in leftovers:
        if p.position in STREAMING:
            continue
        if p.points >= repl(p.position):
            by_pos[p.position].append(p)
    sh.surplus = {k: sorted(v, key=lambda p: -p.points) for k, v in by_pos.items() if v}

    # A slot filled by a below-replacement player is a hole the season will not fix.
    for slot, p in starters:
        if p.position in STREAMING:
            continue
        if p.points < repl(p.position):
            sh.weak_slots.append(slot)

    sh.injured = [p for p in sh.starters
                  if (getattr(p, "status", "") or "").upper()
                  in {"OUT", "IR", "PUP", "DOUBTFUL", "SUSPENDED"}]
    sh.hollow = hollow_slots(players, roster_positions)

    if bye_report is not None:
        try:
            _full, weeks = bye_report(players, roster_positions)
            sh.bye_crunch = [(w.week, w.delta) for w in weeks
                             if w.delta <= -BYE_CRUNCH]
        except Exception:
            pass
    return sh


def find_trades(me: str, rosters: dict[str, list], roster_positions: list[str],
                levels: dict, *, shapes: dict[str, TeamShape] | None = None,
                max_out: int = 2, limit: int = 10,
                per_partner: int = 2) -> list[TradeIdea]:
    """Offers that raise BOTH teams' projected starting totals.

    Searches 1-for-1 and 2-for-2 (and the uneven 2-for-1). Ranked by the smaller of the
    two gains, because that is what decides whether the other manager says yes.
    """
    mine = rosters[me]
    base_me = lineup_total(mine, roster_positions)
    shapes = shapes or {}
    out: list[TradeIdea] = []

    def combos(players):
        for n in range(1, max_out + 1):
            yield from itertools.combinations(players, n)

    # Streaming positions are never worth trading; drop them from both sides.
    my_pool = [p for p in mine if p.position not in STREAMING]

    for partner, theirs in rosters.items():
        if partner == me:
            continue
        base_them = lineup_total(theirs, roster_positions)
        their_pool = [p for p in theirs if p.position not in STREAMING]

        for give in combos(my_pool):
            keep_me = [p for p in mine if p not in give]
            for get in combos(their_pool):
                if abs(len(give) - len(get)) > 1:
                    continue
                keep_them = [p for p in theirs if p not in get]
                after_me = keep_me + list(get)
                after_them = keep_them + list(give)
                dm = lineup_total(after_me, roster_positions) - base_me
                if dm < MIN_MUTUAL_GAIN:
                    continue
                dt = lineup_total(after_them, roster_positions) - base_them
                if dt < MIN_MUTUAL_GAIN:
                    continue
                why = list(shapes.get(partner, TeamShape(partner)).triggers)
                # A slot left to an injured man is a hole the season total cannot see,
                # and it need not involve anybody named in the offer.
                #
                # Reported unconditionally, NOT as a diff against the pre-trade lineup.
                # A first attempt suppressed slots that were already hollow, which threw
                # away the exact case that prompted this: the TE slot was already going
                # to an injured Brock Bowers on paper, so trading Fannin — the only man
                # who could actually start there — suppressed its own warning.
                out.append(TradeIdea(
                    partner=partner, give=list(give), get=list(get),
                    my_gain=round(dm, 1), their_gain=round(dt, 1), reasons=why,
                    hollow_mine=hollow_slots(after_me, roster_positions),
                    hollow_theirs=hollow_slots(after_them, roster_positions)))

    # Collapse equivalents to the simplest form. Adding a worthless throw-in changes
    # neither side's lineup, so the naive search returns the same deal seven times with
    # different filler attached. Two offers producing the same pair of gains against the
    # same partner ARE the same offer; keep the one moving the fewest players.
    best: dict[tuple, TradeIdea] = {}
    for t in out:
        key = (t.partner, round(t.my_gain, 1), round(t.their_gain, 1))
        cur = best.get(key)
        if cur is None or (len(t.give) + len(t.get)) < (len(cur.give) + len(cur.get)):
            best[key] = t

    ranked = sorted(best.values(), key=lambda t: -t.balance)
    # And at most `per_partner` from any one team, so the list reads as "here are your
    # realistic partners" rather than one roster's entire trade surface.
    count: dict[str, int] = collections.Counter()
    unique = []
    for t in ranked:
        if count[t.partner] >= per_partner:
            continue
        count[t.partner] += 1
        unique.append(t)
    return unique[:limit]
