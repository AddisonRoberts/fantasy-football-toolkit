"""Pick recommendations: VOR as the base, roster fit as the adjustment.

VOR ranks players against a season-long replacement. That prices **scarcity**, which is
what the middle rounds are really about — and it is why VOR stays the foundation here.
But VOR cannot see your roster, so on its own it will suggest a fifth running back over
the receiver who would actually start, or a second tight end in a one-TE league.

So each candidate is scored as VOR, then adjusted:

- **+45 fills an empty starting slot.** An unfilled WR2 beats a bench upgrade.
- **+22 genuinely upgrades the lineup** — measured as marginal starting-lineup gain over
  a replacement-level player at that slot, so the claim is computed rather than assumed.
- **x0.55 for a pure bench pick**, which only pays out on an injury or a bye.
- **-9 per starter already on that bye week.** Ignoring this produced two nearly
  unwinnable weeks in a League C mock.
- **A graduated injury fade above 70%** (0.5 VOR per point of risk), and a nudge up when
  a tier is nearly empty.
- **Upside is added on bench picks only** — see below.
- **Position caps**: a one-slot position gets at most one backup; K and DST never get a
  spare, because they are streamed. And if the incumbent at a one-slot position is
  already **elite**, the cap drops to one — see below.

## Why marginal lineup value is the adjustment and not the base

A version scored purely on "how much does my starting lineup gain" was built and
**measured worse — 1943 projected points against 2033 on the same seed.** The reason is
that it is myopic: filling a slot later scores the same as filling it now, so it defers
whichever position is thinning, right up until the good players there are gone. Scarcity
has to lead. Do not reintroduce it as the primary metric.

## Why upside applies to bench picks and nowhere earlier

A pick that will not crack your starting lineup this week only ever pays out on a
breakout, an injury, or a bye. Its value is therefore its **ceiling, not its median** —
and the median is exactly what VOR measures. Worse, the median is structurally
pessimistic about the players you most want here: a rookie's projection is low because
the model has nothing to go on, not because it has judged him.

So `scoring.upside` is added on the bench branch, where the question really is "who could
become something," and nowhere earlier. In the rounds where a pick will start, scarcity
and the median still lead — chasing ceiling in round 3 would be a straightforward
mistake.

VOR is still in the bench score rather than replaced by it, because distance from
startable is real information: a receiver 150 points below replacement is not one
breakout away, however much his ceiling flatters him.

## Injury risk fades, it does not cliff

This was a flat -10 at 70%, which had two problems. It made 69.9% free and 70.1% cost a
full ten points of VOR, and it treated Brock Bowers at 81% exactly like a player at 70%.
More importantly it contradicted the stated principle for this field: *a high number is a
reason to weigh the floor, not an automatic fade*. A ten-point cliff that demotes the
best tight end on the board below the second best is an automatic fade.

It is now 0.5 VOR per point above 70, so 74% costs 2, 81% costs 5.5, and 90% costs 10.
Bowers keeps his place over McBride — 77.6 to 75.0 — while still being marked down for
being genuinely fragile, which is what the number is for.

Note the two were 1.9 points apart under the old rule. That is well inside the noise
between two projection models that disagree by 13.7% at the median, so presenting it as a
confident ordering was overstating what the data supports either way.

## An elite starter at a one-slot position needs no backup

Reported from a real draft: with Brock Bowers rostered and every starting slot filled,
all five suggestions were tight ends. The mechanism is that once starters are full every
pick takes the bench branch, where ceiling leads — and the highest upside scores on the
board skew to **one-slot positions**, because that is where a low median and a big
dynasty delta coincide. So the engine recommended backups exactly where a backup is worth
least.

The owner's rule, which is correct: fill the lineup, carry at most two tight ends, and if
you land an elite one carry a single TE plus an upside flier elsewhere. A TE2 behind
Bowers is 120 points of VOR below him and can never start over him — he plays on an
injury or a single bye week, and a bye is a waiver-wire problem, not a draft-pick problem.

So `ELITE_STARTER_VOR` collapses the cap to one at any single-slot position whose
incumbent clears it. It is expressed in VOR, which is already measured against that
league's own replacement level, so it travels between leagues without retuning.

## When to take a K or DST

Timed by **supply, not round number**. `streaming_urgency()` counts how many startable
ones remain, measures the rate they are going from the recent pick log, projects that
across the gap to your *next* pick, and raises priority only when waiting would risk
being left short. It also forces the pick on your final selection. Measured result: zero
empty K/DEF slots across five seeded mocks in all three leagues.
"""

from __future__ import annotations

from dataclasses import dataclass

from .vor import FLEX_SLOTS, VORPlayer, _norm

STREAMING = frozenset({"K", "DEF", "DST"})

# A bench player's points are worth this fraction of a starter's — they only score if
# someone ahead of them is hurt, on bye, or busts.
BENCH_DISCOUNT = 0.22

# Points deducted per additional starter already on bye that week.
BYE_COLLISION_PENALTY = 9.0

# How hard ceiling counts on a bench pick. Tuned by seeded mock, not by taste.
UPSIDE_WEIGHT = 0.8

# A starter this far above replacement at a ONE-SLOT position makes a backup nearly
# worthless: he cannot start over him, so he only plays on injury or a single bye. Set
# just under the elite tier — in every league here the top two tight ends sit at 75-83
# VOR and the third is at 47, so this separates "I have the position solved" from "my
# starter is merely fine".
ELITE_STARTER_VOR = 55.0

# Injury risk fades a player rather than cliff-editing him off the board. See above.
INJURY_FADE_FROM = 70.0
INJURY_FADE_PER_POINT = 0.5


def lineup_total(players: list[VORPlayer], roster_positions: list[str]) -> float:
    """Best starting lineup from these players, filled greedily by points."""
    remaining = sorted(players, key=lambda p: -p.points)
    used: set[int] = set()
    total = 0.0
    # Dedicated slots first, then flex — flex should take whoever is left over.
    slots = [s.upper() for s in roster_positions if s.upper() not in {"BN", "IR", "TAXI"}]
    slots.sort(key=lambda s: s in FLEX_SLOTS)
    for slot in slots:
        eligible = FLEX_SLOTS.get(slot, {_norm(slot)})
        for i, p in enumerate(remaining):
            if i not in used and p.position in eligible:
                used.add(i)
                total += p.points
                break
    return total


@dataclass
class ByeWeek:
    """One week's outlook once byes are taken out."""

    week: int
    points: float                 # projected points that week
    delta: float                  # vs a full-strength week
    out: list[str]                # your players on bye
    streamed: dict[str, float]    # slot -> points supplied off the wire


def bye_report(
    my_players: list[VORPlayer],
    roster_positions: list[str],
    levels: dict | None = None,
    *,
    games: int = 17,
    weeks: range = range(1, 19),
) -> tuple[float, list[ByeWeek]]:
    """Weekly outlook through the byes. A slot you cannot fill is STREAMED, not zeroed.

    Zeroing an unfillable slot is the obvious implementation and it is badly wrong.
    Nobody plays a bye week with an empty roster spot — they add the best free agent on
    Wednesday. Scoring the slot as 0 therefore prices a hole that never happens, and it
    overstates the cost enormously at exactly the positions where the wire is deepest:
    in a 10-team League A mock only 18 of 77 quarterbacks were drafted, so a missing QB week
    costs the gap to a streamer (~4 points), not a starter's whole output (~22).

    The streamer is valued at the position's **replacement level**, which is already
    defined as the best freely available player at that position — the same number VOR
    is measured against. That keeps one definition of "freely available" across the
    project instead of inventing a second one here.

    Two honest limits. Replacement level is computed from the full preseason pool, so
    mid-season the wire is thinner than this assumes; and a streamer is a season-long
    average, not a matchup-aware pickup. Both make this an optimistic floor rather than
    a forecast — but a far better one than zero.
    """
    full = lineup_total(my_players, roster_positions) / games

    def repl(eligible: set[str]) -> float:
        if not levels:
            return 0.0
        vals = [levels[p].replacement_points for p in eligible
                if p in levels and levels[p] is not None]
        return (max(vals) / games) if vals else 0.0

    slots = [s.upper() for s in roster_positions if s.upper() not in {"BN", "IR", "TAXI"}]
    slots.sort(key=lambda s: s in FLEX_SLOTS)   # flex takes whoever is left over

    out_weeks: list[ByeWeek] = []
    for wk in weeks:
        bench = [p for p in my_players if p.bye == wk]
        if not bench:
            continue
        avail = sorted((p for p in my_players if p.bye != wk), key=lambda p: -p.points)
        used: set[int] = set()
        total = 0.0
        streamed: dict[str, float] = {}
        for slot in slots:
            eligible = FLEX_SLOTS.get(slot, {_norm(slot)})
            hit = next((i for i, p in enumerate(avail)
                        if i not in used and p.position in eligible), None)
            if hit is None:
                got = repl(eligible)
                streamed[slot] = streamed.get(slot, 0.0) + got
                total += got
            else:
                used.add(hit)
                total += avail[hit].points / games
        out_weeks.append(ByeWeek(week=wk, points=round(total, 1),
                                 delta=round(total - full, 1),
                                 out=sorted(p.name for p in bench),
                                 streamed=streamed))
    return round(full, 1), out_weeks


def _bye_load(my_players: list[VORPlayer], roster_positions: list[str]) -> dict[int, int]:
    """How many of my likely starters are already out each bye week."""
    starters = _likely_starters(my_players, roster_positions)
    out: dict[int, int] = {}
    for p in starters:
        if p.bye:
            out[p.bye] = out.get(p.bye, 0) + 1
    return out


def _likely_starters(players: list[VORPlayer], roster_positions: list[str]) -> list[VORPlayer]:
    remaining = sorted(players, key=lambda p: -p.points)
    used: set[int] = set()
    picked: list[VORPlayer] = []
    slots = [s.upper() for s in roster_positions if s.upper() not in {"BN", "IR", "TAXI"}]
    slots.sort(key=lambda s: s in FLEX_SLOTS)
    for slot in slots:
        eligible = FLEX_SLOTS.get(slot, {_norm(slot)})
        for i, p in enumerate(remaining):
            if i not in used and p.position in eligible:
                used.add(i)
                picked.append(p)
                break
    return picked


# A backup at a one-slot position is worth a bench seat only if the wire will NOT cover
# the bye. Measured as the ONE-WEEK gap it closes, in points per week.
#
# Counting "players at or above replacement" was the obvious test and it is circular:
# replacement level IS roughly the 10th-best QB in a 10-team league, so once ten are
# drafted the count is zero by construction and the test always says the wire is empty.
# What a backup actually buys is the difference between your starter and the best player
# you could add that week — so measure exactly that.
BACKUP_WORTH_WEEKLY = 6.0


def wire_covers(position: str, avail: list[VORPlayer], incumbent_points: float,
                *, games: int = 17) -> tuple[bool, str]:
    """Would a free agent cover this position's bye about as well as a drafted backup?

    Measured case: a 10-team League A mock drafted 18 of 77 quarterbacks. Drake Maye
    projects 21.9/wk and undrafted Kyler Murray 18.0/wk, so a QB2 bought 3.9 points for
    one week of one season — for a bench seat that could hold a running back who wins a
    starting job, which is uncapped. That trade is the reason this exists.
    """
    best = max((p.points for p in avail if p.position == position), default=None)
    if best is None:
        return False, ""
    gap = (incumbent_points - best) / games
    if gap <= BACKUP_WORTH_WEEKLY:
        return True, f"free {position} within {gap:.1f}/wk of your starter"
    return False, ""


def position_cap(position: str, starts: int, total_rounds: int) -> int:
    """How many of a position is worth rostering at all.

    A one-slot position needs at most one backup; a third is dead weight. K and DST are
    streamed weekly, so a spare is never worth a pick.
    """
    if position in STREAMING:
        return starts
    if starts <= 1:
        return starts + 1
    return 99


def _starts_at(state, position: str) -> int:
    """How many starting slots this roster has at a position."""
    n = 0
    for slot in state.roster_positions:
        slot = slot.upper()
        if slot in {"BN", "IR", "TAXI"} or slot in FLEX_SLOTS:
            continue
        if _norm(slot) == position:
            n += 1
    return n


def streaming_urgency(
    position: str,
    available: list[VORPlayer],
    state,
    *,
    startable_margin: float = 0.0,
) -> tuple[bool, str]:
    """Should a K/DST be taken now? Judged on supply, not on round number.

    Returns (urgent, reason). The logic: count startable ones left, estimate how many
    disappear before your next turn from the rate they have been going, and act only if
    waiting would leave you short.
    """
    pool = [p for p in available if p.position == position and p.vor >= startable_margin]
    left = len(pool)

    # How many have already gone, and how fast.
    taken = sum(1 for _, _, pos in state.pick_log if pos == position)
    teams_needing = max(0, state.teams - taken)

    # On the clock, "picks until my turn" is 0, which made the supply projection always
    # come out at zero and the urgency check effectively never fire. What matters is the
    # gap to the NEXT chance to take one.
    if state.is_my_turn:
        nxt = state.pick_after_next()
        gap = (nxt - state.on_the_clock) if nxt else 0
    else:
        gap = state.picks_until_my_turn or 0
    # Rate over the recent window, projected across the gap to my next pick.
    window = state.pick_log[-20:]
    rate = sum(1 for _, _, pos in window if pos == position) / max(1, len(window))
    expected_gone = rate * gap

    remaining_picks = len([p for p in state.my_picks if p >= state.on_the_clock])

    # Last realistic chance: this is one of my final picks.
    # Budget picks against ALL unfilled streaming slots, not just this one. Asking
    # "is this my last pick?" per position independently means K and DEF both declare
    # themselves urgent on the same final pick — and one pick cannot fill two slots, so
    # whichever scores higher wins and the other starts the season empty. Measured at
    # 35% of League B mocks (7 of 20) and 10% of League C; League A has no DEF slot and never
    # saw it. Forcing one pick earlier per additional unfilled slot fixes it.
    unfilled = 0
    for pos in STREAMING:
        need = _starts_at(state, pos) - sum(1 for q in state.my_players if q.position == pos)
        unfilled += max(0, need)
    if remaining_picks <= max(1, unfilled):
        return True, (f"last pick — must fill {position}" if remaining_picks <= 1
                      else f"{remaining_picks} picks left, {unfilled} streaming slots to fill")
    # Supply about to run dry relative to demand.
    if left - expected_gone < 2:
        return True, (f"only {left} startable {position} left, ~{expected_gone:.0f} go "
                      f"before your next pick")
    # A run is on.
    if rate >= 0.25 and left < teams_needing:
        return True, f"{position} run underway ({taken} gone), supply below demand"
    return False, ""


@dataclass
class Suggestion:
    player: VORPlayer
    score: float
    reason: str
    marginal: float


class _Ghost:
    """Stand-in replacement-level player, used to price what a slot is really worth."""

    def __init__(self, position: str, points: float):
        self.position, self.points, self.bye = position, points, None
        self.vor, self.tier, self.sharks, self.name = 0.0, None, None, f"repl {position}"


def suggest(
    rows: list[VORPlayer],
    state,
    levels: dict | None = None,
    *,
    top: int = 5,
    consider: int = 90,
    upside_weight: float = UPSIDE_WEIGHT,
) -> list[Suggestion]:
    """Ranked picks for right now, given the roster you actually have.

    Scored as marginal starting-lineup gain **over a replacement-level player at the
    same position** — not over nothing. Measuring against nothing makes every pick worth
    its raw points while the roster is empty, which quietly turns round 1 into "take the
    highest scorer" and ignores that quarterbacks outscore running backs by default.
    Pricing against replacement restores positional scarcity early while keeping roster
    fit dominant later, which is the whole point.
    """
    from .live import available as _available

    avail = _available(rows, state)
    if not avail:
        return []

    roster = state.roster_positions
    starts: dict[str, int] = {}
    for slot in roster:
        slot = slot.upper()
        if slot in {"BN", "IR", "TAXI"} or slot in FLEX_SLOTS:
            continue
        starts[_norm(slot)] = starts.get(_norm(slot), 0) + 1

    have: dict[str, int] = {}
    for p in state.my_players:
        have[p.position] = have.get(p.position, 0) + 1

    base = lineup_total(state.my_players, roster)
    byes = _bye_load(state.my_players, roster)
    remaining_picks = len([p for p in state.my_picks if p >= state.on_the_clock])

    # Decide streaming urgency once, not per player.
    urgent: dict[str, str] = {}
    for pos in ("K", "DEF", "DST"):
        if starts.get(pos, 0) and have.get(pos, 0) < starts.get(pos, 0):
            go, why = streaming_urgency(pos, avail, state)
            if go:
                urgent[pos] = why

    pool = list(avail[:consider])
    seen = {id(x) for x in pool}
    for pos in ("K", "DEF", "DST"):
        for cand in [x for x in avail if x.position == pos][:3]:
            if id(cand) not in seen:
                pool.append(cand)
                seen.add(id(cand))

    # `consider` slices by VOR, and every high-ceiling young player sits below that line
    # BY CONSTRUCTION — a low median is the whole reason they are available late. Slicing
    # by VOR alone therefore truncates them out of the candidate pool before the upside
    # term can ever apply, which is exactly how the streaming positions were being missed.
    if upside_weight:
        by_upside = sorted(
            (x for x in avail if getattr(x, "upside", None) and x.upside.score >= 25),
            key=lambda x: -x.upside.score,
        )
        for cand in by_upside[:30]:
            if id(cand) not in seen:
                pool.append(cand)
                seen.add(id(cand))

    # FLEX eligibility does not vary by player, so compute it once. It also decides
    # whether a "backup" at a one-slot position is really a backup at all: a TE2 can
    # start in a FLEX seat, a QB2 cannot start anywhere.
    flex_slot_names = [x.upper() for x in roster if x.upper() in FLEX_SLOTS]
    flex_elig: set[str] = set()
    for fs in flex_slot_names:
        flex_elig |= FLEX_SLOTS[fs]

    out: list[Suggestion] = []
    for p in pool:
        pos = p.position
        cap = position_cap(pos, starts.get(pos, 0), state.rounds)
        # An elite incumbent at a one-slot position removes the case for a backup at all.
        if starts.get(pos, 0) == 1 and have.get(pos, 0) >= 1:
            incumbent = max((q.vor for q in state.my_players if q.position == pos),
                            default=0.0)
            if incumbent >= ELITE_STARTER_VOR:
                cap = 1
            elif pos not in flex_elig:
                # He could only ever cover a bye, and a bye is a waiver problem when the
                # wire is close. This applies ONLY to a position that cannot even fill a
                # FLEX seat — a TE2 in a 2-FLEX league is a starter, not a backup.
                inc_pts = max((q.points for q in state.my_players if q.position == pos),
                              default=0.0)
                deep, _why = wire_covers(pos, avail, inc_pts)
                if deep:
                    cap = 1
        if have.get(pos, 0) >= cap:
            continue  # already hold as many as could ever play

        if pos in STREAMING and pos not in urgent:
            continue  # only ever worth a pick when supply says so

        # VOR is the base because it prices SCARCITY, which is what the mid rounds are
        # actually about. A pure marginal-lineup score was measured worse (1943 vs 2033
        # on the same seed): it defers whichever position is thinning, because filling a
        # slot later looks equally good right up until the good ones are gone.
        score = p.vor
        reasons = []

        repl_pts = levels[pos].replacement_points if (levels and pos in levels) else 0.0
        with_p = lineup_total(state.my_players + [p], roster)
        with_repl = lineup_total(state.my_players + [_Ghost(pos, repl_pts)], roster)
        gain = with_p - with_repl

        # Roster fit then adjusts it: an empty starting slot is worth far more than a
        # marginal bench upgrade, which is what the old engine kept getting wrong.
        need = starts.get(pos, 0) - have.get(pos, 0)

        # Whether a FLEX seat is actually open, asked of the FLEX-eligible positions
        # only. The previous version compared total likely starters against total
        # starting slots, which counts K and DEF — and those stay empty until very late,
        # so it read "FLEX open" for nearly the whole draft. Every skill player then took
        # the +16 FLEX branch and the bench branch was effectively unreachable.
        seats = len(flex_slot_names) + sum(starts.get(e, 0) for e in flex_elig)
        held = sum(have.get(e, 0) for e in flex_elig)
        flex_open = bool(flex_slot_names) and pos in flex_elig and held < seats

        if need > 0:
            score += 45
            reasons.append(f"fills {pos} starter")
        elif gain > 2:
            score += 22
            reasons.append(f"upgrades your lineup +{gain:.0f}")
        elif flex_open:
            score += 16
            reasons.append("fills FLEX")
        else:
            score *= 0.55
            reasons.append("bench depth")
            # A bench pick pays out only on a breakout, an injury or a bye, so what it is
            # worth is its ceiling — and the median VOR above is structurally pessimistic
            # about exactly the young players worth taking here.
            up = getattr(p, "upside", None)
            if up and up.score > 0 and upside_weight:
                score += up.score * upside_weight
                if up.score >= 30:
                    lead = up.reasons[0] if up.reasons else "high ceiling"
                    reasons.append(f"UPSIDE {up.score:.0f} — {lead}")

        if pos in urgent:
            score += 60
            reasons.append(urgent[pos])

        if p.bye and byes.get(p.bye):
            n = byes[p.bye]
            score -= BYE_COLLISION_PENALTY * n
            reasons.append(f"bye wk{p.bye} — {n} starter(s) already out")

        if p.sharks and p.sharks.injury_risk and p.sharks.injury_risk >= INJURY_FADE_FROM:
            fade = (p.sharks.injury_risk - INJURY_FADE_FROM) * INJURY_FADE_PER_POINT
            score -= fade
            reasons.append(f"injury {p.sharks.injury_risk:.0f}% (-{fade:.0f})")

        same = [x for x in avail if x.position == pos and x.tier == p.tier and p.tier]
        if p.tier and len(same) <= 2:
            score += 8
            reasons.append(f"{len(same)} left in tier {p.tier}")

        out.append(Suggestion(p, score, "; ".join(reasons), gain))

    out.sort(key=lambda s: -s.score)

    # Never offer more candidates for a position than you could still roster. The cap
    # above decides how many of a position are worth *holding*; without this, one open
    # bench slot floods the whole list with candidates competing for it. A League A mock
    # produced six straight tight ends behind a rostered Kittle — six names for one
    # slot, crowding out every other position on the board.
    #
    # This is a selection rule, not a scoring change: the best player at a position is
    # always within its remaining-slot count (a position with none left is already
    # filtered out above), so the top suggestion is unchanged and the measured weights
    # are untouched. It only trims the duplicates below it.
    room: dict[str, int] = {}
    for pos in {s.player.position for s in out}:
        cap = position_cap(pos, starts.get(pos, 0), state.rounds)
        if starts.get(pos, 0) == 1 and have.get(pos, 0) >= 1:
            incumbent = max((q.vor for q in state.my_players if q.position == pos),
                            default=0.0)
            if incumbent >= ELITE_STARTER_VOR:
                cap = 1
        room[pos] = max(0, cap - have.get(pos, 0))

    diverse: list[Suggestion] = []
    shown: dict[str, int] = {}
    for s in out:
        pos = s.player.position
        if shown.get(pos, 0) >= room.get(pos, 0):
            continue
        shown[pos] = shown.get(pos, 0) + 1
        diverse.append(s)
    out = diverse
    return out[:top]
