"""Monday/Tuesday: who is available, and who just got hurt.

Three questions, deliberately kept apart because they have different answers and
different urgency:

1. **Does a free agent beat somebody in my starting lineup this week?** Weekly
   projection, league-scored and matchup-adjusted. Acting on this is a start/sit
   decision that happens to require an add.
2. **Is a free agent worth rostering for the rest of the season?** Season VOR, not
   weekly points — a player with one soft matchup is not an add, and a player who has
   just taken over a backfield is, even in a bye week.
3. **Did an injury just make somebody's backup valuable?** The whole league's rosters
   are readable on Sleeper, so a handcuff that is still a free agent is findable before
   the room reacts.

## Ownership is knowable on Sleeper and not on ESPN

`GET /league/{id}/rosters` returns every team's players, so "free agent" is a fact for
League A and League B. League C is private and has no API, so the best that can be said there
is "not on *your* roster" — which over-reports badly, since nine other teams hold ~150
players. That difference is reported rather than smoothed over: a confident waiver list
naming players who were rostered in August is worse than no list.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# A weekly gain smaller than this is inside the noise of any projection.
MEANINGFUL_UPGRADE = 1.5

# Season VOR at which a free agent is worth a bench seat regardless of this week.
STASH_VOR = -40.0

STREAMING = {"K", "DEF", "DST"}

# Upside high enough that a stash is worth a seat even below the player you'd drop —
# the bet IS the ceiling. Below this, a worse player is simply a worse player.
CEILING_EXEMPT = 35.0

# Upside gap at which a "better" player is worse for a BENCH seat than the man he'd
# replace. A bench slot only pays out on a breakout or an injury, so median is the
# wrong axis when the incumbent has the bigger tail.
CEILING_TRADEOFF = 15.0

# Positions where you start exactly one, no FLEX can absorb a second, and the wire is
# deep enough that a backup is worth close to nothing — the week you actually need him,
# you can claim someone comparable.
#
# Measured, not assumed. League B, week 1: **17 free-agent quarterbacks**, the top
# ten of them inside 3.3 projected points of each other (18.6 down to 15.3) against a
# rostered starter at 19.5. A bench QB behind Josh Allen therefore buys about one point
# in the one week it is ever used, at the cost of a roster spot for seventeen.
#
# Without this the bench-upgrade list ranked on raw season VOR, which is a *within
# position* number and says nothing about whether a player can reach the lineup. It
# offered Brock Purdy "+85.3 season" to replace a tight end, and four of the six
# rest-of-season stashes were backup quarterbacks.
#
# K and DEF need no entry: STREAMING already excludes them everywhere here.
ONE_SLOT_STREAMABLE = {"QB"}


def unreachable(position: str, have: dict | None, starts: dict | None,
                *, best_free: str = "", player_id: str = "") -> bool:
    """True when adding this position is roster filler rather than a decision.

    Applies only to ONE_SLOT_STREAMABLE — everywhere else depth is genuinely worth
    something, because FLEX can start it or the position gets hurt often enough.

    **The single best free agent at the position is never filtered**, and that
    exception is the whole point. The original rule was measured in League B —
    17 free quarterbacks, the top ten inside 3.3 projected points — and generalised to
    "a backup QB is worth nothing anywhere". League C is not that league: 19 of its
    quarterbacks are rostered against 10 starting slots, because nobody there has an IR
    slot and everybody carries depth, and its free pool falls off a **23-point VOR
    cliff** after one man (Caleb Williams -4.6, then Tyler Shough -27.7).

    Holding the only good one is a real decision; holding the fourth-best is filler.
    So the cliff decides it per league, per week, from that league's own pool, instead
    of a constant baked in from whichever league happened to be measured first.
    """
    if position not in ONE_SLOT_STREAMABLE:
        return False
    if player_id and player_id == best_free:
        return False
    need = (starts or {}).get(position, 0)
    return need <= 1 and (have or {}).get(position, 0) >= need > 0


def best_free_at(free_agents: list, season_rows: dict) -> dict[str, str]:
    """player_id of the highest-VOR free agent at each position."""
    best: dict[str, tuple[float, str]] = {}
    for fa in free_agents:
        v = getattr(season_rows.get(fa.player_id), "vor", None)
        if v is None:
            continue
        cur = best.get(fa.position)
        if cur is None or v > cur[0]:
            best[fa.position] = (v, fa.player_id)
    return {k: v[1] for k, v in best.items()}


@dataclass
class Upgrade:
    """A free agent who would start over somebody you already have."""

    slot: str
    add: object
    drop_from_lineup: object       # None when the slot is EMPTY
    gain: float
    reasons: list[str] = field(default_factory=list)


@dataclass
class Stash:
    """A free agent worth a bench seat on rest-of-season value, not this week."""

    player: object
    season_vor: float
    upside: float
    reasons: list[str] = field(default_factory=list)


@dataclass
class InjuryHit:
    """An injured player, and the handcuff who inherits if he sits."""

    player_name: str
    position: str
    team: str
    status: str
    owner: str                       # "you", another team's name, or "free agent"
    handcuff: object | None = None
    handcuff_free: bool = False


def league_ownership(client, cfg: dict, *, ttl: int | None = None,
                     players: list | None = None, league_slug: str = ""
                     ) -> tuple[dict[str, str], bool]:
    """player_id -> owning team name. Second value is False when ownership is unknown.

    Read live for the same reason rosters are — see lineup.ROSTER_TTL. Ownership is
    what a waiver claim changes, so a cached copy recommends players who are gone.

    For a league with no API there is a second path: a transcription of the platform's
    own "League Rosters" page, which is a COMPLETE ownership map and therefore retires
    the ADP heuristic entirely. It needs `players` to resolve names to ids, so callers
    that want it must pass the weekly board.
    """
    from .lineup import ROSTER_TTL

    if not (cfg.get("platform") == "sleeper" and cfg.get("league_id")):
        if players is not None and league_slug:
            from .espn_activity import load_league_rosters
            from .uploads import normalize_name

            lr, _age = load_league_rosters(league_slug)
            if lr.complete:
                owned: dict[str, str] = {}
                for p in players:
                    who = lr.owner(normalize_name(p.name), p.team or "", p.position)
                    if who:
                        owned[p.player_id] = who
                return owned, True
        return {}, False
    lid = cfg["league_id"]
    ttl = ROSTER_TTL if ttl is None else ttl
    rosters = client.rosters(lid, ttl=ttl).payload or []
    users = {u.get("user_id"): ((u.get("metadata") or {}).get("team_name")
                                or u.get("display_name") or "?")
             for u in (client.users(lid, ttl=ttl).payload or [])}
    owned: dict[str, str] = {}
    for r in rosters:
        who = users.get(r.get("owner_id"), "?")
        for pid in (r.get("players") or []):
            owned[str(pid)] = who
    return owned, True


def presume_available(free_agents: list, season_rows: dict, teams: int,
                      rounds: int, activity=None, fa_list=None
                      ) -> tuple[list, int, dict]:
    """Drop players who are certainly rostered, when ownership cannot be read.

    For the ESPN league there is no rosters endpoint, so "not on your roster" is the
    only fact available — and it returns Jahmyr Gibbs as a free agent, which makes the
    list worthless. A `teams x rounds` draft consumed that many players, and draft
    capital is the best available proxy for who holds them: anyone whose ADP sits inside
    the drafted range is almost certainly owned.

    That inference has two known failure modes, and the pasted **activity log** fixes
    exactly those two, because a transaction is a fact rather than a guess:

    - a player whose latest move was a **drop** is a free agent, whatever his ADP —
      this is the "hides a genuinely dropped star" case
    - a player whose latest move was an **add** is rostered, however late he went —
      this is the "offers someone rostered in August" case

    Explicit transactions therefore win, and ADP only fills the silence. Returns
    `(kept, drafted_cutoff, report)`; `report` counts what each rule decided so the
    caller can say which players were known rather than assumed.
    """
    from .uploads import normalize_name

    drafted = teams * rounds
    added, dropped = {}, {}
    if activity is not None:
        added, dropped = activity.added, activity.dropped

    def keys(p):
        yield normalize_name(p.name)
        if p.position in {"DEF", "DST"} and p.team:
            yield p.team.upper()

    fa_names = getattr(fa_list, "names", set()) or set()
    fa_defs = getattr(fa_list, "def_teams", set()) or set()
    fa_complete = getattr(fa_list, "complete", set()) or set()
    fa_wait = getattr(fa_list, "on_waivers", set()) or set()
    fa_wait_defs = getattr(fa_list, "waiver_defs", set()) or set()

    kept = []
    report = {"listed_free": 0, "listed_waivers": 0, "known_rostered": 0,
              "known_free": 0, "assumed_rostered": 0,
              "moves": len(getattr(activity, "moves", []) or []),
              "fa_rows": getattr(fa_list, "rows", 0)}
    for fa in free_agents:
        ks = list(keys(fa))
        # Strongest signal first: the app itself listed him as a free agent. The list
        # is paginated, so being absent proves nothing and falls through.
        on_list = normalize_name(fa.name) in fa_names or (
            fa.position in {"DEF", "DST"} and (fa.team or "").upper() in fa_defs)
        waiting = normalize_name(fa.name) in fa_wait or (
            fa.position in {"DEF", "DST"} and (fa.team or "").upper() in fa_wait_defs)
        if waiting:
            # Unowned, but not addable today — the claim processes on the league's
            # waiver day and can be outbid. Saying "grab him now" about one of these
            # is wrong in a way the user only discovers after the deadline.
            report["listed_waivers"] += 1
            fa.reasons.append("WAIVER CLAIM — not an instant add")
            kept.append(fa)
            continue
        if on_list:
            report["listed_free"] += 1
            kept.append(fa)
            continue
        # The list declared itself exhaustive here, so absence is proof, not silence.
        if fa.position in fa_complete or (
                fa.position in {"DEF", "DST"} and "DEF" in fa_complete):
            report["known_rostered"] += 1
            continue
        if any(k in added for k in ks):          # fact: someone claimed him
            report["known_rostered"] += 1
            continue
        if any(k in dropped for k in ks):        # fact: someone let him go
            report["known_free"] += 1
            kept.append(fa)
            continue
        row = season_rows.get(fa.player_id)
        adp = getattr(row, "adp", None) if row is not None else None
        if adp is not None and adp <= drafted:   # inference
            report["assumed_rostered"] += 1
            continue
        kept.append(fa)
    return kept, drafted, report


def find_upgrades(lineup, free_agents: list, *, limit: int = 6) -> list[Upgrade]:
    """Free agents who out-project a current starter at a slot they can fill.

    Streaming positions are included — a better kicker or defense this week is a real
    and cheap gain, and unlike at other positions there is no cost to churning them.
    """
    from .lineup import is_sidelined
    from .vor import FLEX_SLOTS, _norm

    out: list[Upgrade] = []
    for slot in lineup.slots:
        # A locked starter has played or is playing: nobody can be swapped in for him.
        if getattr(slot, "locked", False):
            continue
        eligible = FLEX_SLOTS.get(slot.slot, {_norm(slot.slot)})
        if slot.player is None:
            # An EMPTY slot is the most urgent upgrade there is, and the first version
            # skipped it outright: in week 6 League C had no QB or K (Burrow and
            # Reichard on bye) and the board said "none". Offer the best few fillers.
            pool = sorted((fa for fa in free_agents if fa.position in eligible
                           and not is_sidelined(fa) and fa.proj > 0),
                          key=lambda fa: -fa.proj)
            for fa in pool[:3]:
                why = ["fills an EMPTY slot"]
                if fa.ecr:
                    why.append(f"weekly {fa.position}{fa.ecr}")
                out.append(Upgrade(slot=slot.slot, add=fa, drop_from_lineup=None,
                                   gain=round(fa.proj, 2), reasons=why))
            continue
        for fa in free_agents:
            if fa.position not in eligible:
                continue
            # He is on the wire and projected, but he has been ruled out. Neither feed
            # zeroes such a player, so without this the list recommends claiming an
            # injured man to start him this week.
            if is_sidelined(fa):
                continue
            gain = round(fa.proj - slot.player.proj, 2)
            if gain < MEANINGFUL_UPGRADE:
                continue
            why = []
            if fa.matchup >= 1.08:
                why.append(f"matchup x{fa.matchup:.2f} vs {fa.opponent}")
            if fa.ecr:
                why.append(f"weekly {fa.position}{fa.ecr}")
            if slot.player.status:
                why.append(f"{slot.player.name} listed {slot.player.status}")
            out.append(Upgrade(slot=slot.slot, add=fa,
                               drop_from_lineup=slot.player, gain=gain, reasons=why))
    out.sort(key=lambda u: -u.gain)
    # One entry per added player: the best slot he improves.
    seen, unique = set(), []
    for u in out:
        if u.add.player_id in seen:
            continue
        seen.add(u.add.player_id)
        unique.append(u)
    return unique[:limit]


def find_stashes(free_agents: list, season_rows: dict, my_ids: set, *,
                 limit: int = 8, have: dict | None = None,
                 starts: dict | None = None, rounds: int = 16,
                 drop_line: float | None = None) -> list[Stash]:
    """Free agents worth holding on rest-of-season value, ranked by ceiling.

    Deliberately ranked on season VOR and the upside model rather than this week's
    points: a stash is a bet on a role, and one good matchup is not a role. Streaming
    positions are excluded — a kicker is never a stash.

    **Roster-aware, and it has to be.** Ranking ceiling alone returns a third tight end
    in a one-TE league — the identical failure CLAUDE.md records for `scoring upside`
    without `--have`, and for the web app's high-ceiling panel. A ceiling you cannot
    start is not upside. `position_cap` is applied against what the user already holds,
    so a position that is full stops being suggested.
    """
    from .advice import position_cap

    have = have or {}
    starts = starts or {}
    top = best_free_at(free_agents, season_rows)
    # A stash has to be worth the seat it takes. The only honest bar is the player you
    # would actually drop for him: beat that on rest-of-season value, or carry enough
    # ceiling that the bet is the point. Without this the list fills with tight ends
    # thirty points below replacement whose only qualification is a high upside score.
    out: list[Stash] = []
    for fa in free_agents:
        if fa.position in STREAMING or fa.player_id in my_ids:
            continue
        if unreachable(fa.position, have, starts,
                       best_free=top.get(fa.position, ""), player_id=fa.player_id):
            continue
        cap = position_cap(fa.position, starts.get(fa.position, 0), rounds)
        if have.get(fa.position, 0) >= cap:
            continue
        row = season_rows.get(fa.player_id)
        if row is None:
            continue
        vor = getattr(row, "vor", None)
        if vor is None or vor < STASH_VOR:
            continue
        up = getattr(getattr(row, "upside", None), "score", 0) or 0
        why = []
        if up > 15:
            why.append(f"upside {up:.0f}")
        sh = getattr(row, "sharks", None)
        if sh and getattr(sh, "injury_risk", None):
            why.append(f"inj {sh.injury_risk:.0f}%")
        if drop_line is not None and vor <= drop_line and up < CEILING_EXEMPT:
            continue
        out.append(Stash(player=fa, season_vor=round(vor, 1), upside=round(up, 1),
                         reasons=why))
    out.sort(key=lambda s: -(s.upside * 2 + s.season_vor / 10))
    return out[:limit]


@dataclass
class Surplus:
    """A spare kicker or defense: a roster spot you already own and are not using."""

    keep: object
    drop: object
    season_gap: float
    week_gap: float


def surplus_streamers(roster: list, starts: dict, season_rows: dict) -> list[Surplus]:
    """Extra kickers and defenses, which are a free roster spot rather than a swap.

    This category was invisible, and structurally so: `find_bench_upgrades` and
    `find_stashes` both skip STREAMING on *both* sides, so a second defense could
    neither be suggested nor suggested-against. A real League B roster carried HOU and LAC
    D/ST for a week while the tool reported no available move — and CLAUDE.md's own
    draft rule ("K and DEF never get a spare") had said not to for months.

    A spare here is worth strictly less than any other spare, because you can only
    start one and the wire always has another. So it is reported as a spot to reclaim,
    not as a player to compare.
    """
    out: list[Surplus] = []
    for pos in ("K", "DEF", "DST"):
        held = [q for q in roster if q.position == pos]
        want = starts.get(pos, 0) or starts.get("DEF" if pos == "DST" else pos, 0)
        if want <= 0 or len(held) <= want:
            continue

        def season(q):
            return getattr(season_rows.get(q.player_id), "points", None) or 0.0

        # Rest-of-season points decide which to keep. This week's number is one game
        # and would have you drop the better defense over a soft opponent.
        held.sort(key=season, reverse=True)
        keep = held[0]
        for extra in held[want:]:
            out.append(Surplus(keep=keep, drop=extra,
                               season_gap=round(season(keep) - season(extra), 1),
                               week_gap=round(keep.proj - extra.proj, 1)))
    return out


@dataclass
class BenchUpgrade:
    """A free agent who is simply better than somebody you are already carrying."""

    add: object
    drop: object
    season_gain: float
    week_gain: float
    reasons: list[str] = field(default_factory=list)


def find_bench_upgrades(free_agents: list, roster: list, season_rows: dict, *,
                        have: dict | None = None, starts: dict | None = None,
                        rounds: int = 16, limit: int = 6,
                        starting: set | None = None) -> list[BenchUpgrade]:
    """Straight swaps: a free agent better than a player you hold, on both horizons.

    This is the category the other two miss. `find_upgrades` only fires when a free
    agent beats a STARTER this week; `find_stashes` only fires on ceiling. A veteran
    who is plainly better than the worst man on your bench — Chris Godwin sitting
    unclaimed while a -47 VOR running back holds a seat — belongs to neither, and was
    silently invisible.

    Requires a gain on **both** season VOR and this week's projection, so a soft
    matchup cannot dress up a worse player as an upgrade.
    """
    from .advice import position_cap

    have = have or {}
    starts = starts or {}
    starting = starting or set()
    top = best_free_at(free_agents, season_rows)
    drops = []
    for q in roster:
        # Never offer this week's starter as the drop. Season VOR is the August
        # forecast and is blind to role changes: in week 6 it put Emanuel Wilson, the
        # League A RB1 that week, at -122 and offered him up for a backup quarterback.
        if q.player_id in starting:
            continue
        row = season_rows.get(q.player_id)
        v = getattr(row, "vor", None)
        if v is not None and q.position not in STREAMING:
            drops.append((v, q))
    if not drops:
        return []
    drops.sort(key=lambda t: t[0])

    out: list[BenchUpgrade] = []
    for fa in free_agents:
        if fa.position in STREAMING:
            continue
        # A backup at a one-slot position you already fill never starts, so a "this
        # week" gain for him is not a gain at all. He collects season VOR in one week,
        # the starter's bye (see CLAUDE.md). He stays visible under stashes.
        if fa.position in ONE_SLOT_STREAMABLE and \
                have.get(fa.position, 0) >= starts.get(fa.position, 1):
            continue
        # A player who cannot reach the lineup is not an upgrade to it, whatever his
        # VOR says — VOR ranks within a position, not against your depth chart.
        if unreachable(fa.position, have, starts,
                       best_free=top.get(fa.position, ""), player_id=fa.player_id):
            continue
        row = season_rows.get(fa.player_id)
        v = getattr(row, "vor", None)
        if v is None:
            continue
        # Adding him must not break a position cap once the drop is accounted for.
        cap = position_cap(fa.position, starts.get(fa.position, 0), rounds)
        for dv, dq in drops:
            after = have.get(fa.position, 0) + (0 if dq.position == fa.position else 1)
            if after > cap:
                continue
            sg, wg = v - dv, fa.proj - dq.proj
            if sg <= 0 or wg <= 0:
                continue
            why = []
            up = getattr(getattr(row, "upside", None), "score", 0) or 0
            drop_up = getattr(getattr(season_rows.get(dq.player_id), "upside", None),
                              "score", 0) or 0
            if up > 15:
                why.append(f"upside {up:.0f}")
            # Season VOR and weekly points are MEDIAN metrics, and a bench seat is
            # often a ceiling bet rather than insurance. When the player being dropped
            # has the higher ceiling, say so — the swap gains points and loses upside,
            # and hiding that is how the tool talked itself into trading a depth-1
            # 25-year-old for a depth-2 30-year-old on projected points alone.
            if drop_up > up + CEILING_TRADEOFF:
                why.append(f"NOTE {dq.name.split()[-1]} has the higher ceiling "
                           f"({drop_up:.0f} vs {up:.0f}) — this trades upside for median")
            if fa.ecr:
                why.append(f"weekly {fa.position}{fa.ecr}")
            out.append(BenchUpgrade(add=fa, drop=dq, season_gain=round(sg, 1),
                                    week_gain=round(wg, 1), reasons=why))
            break   # pair him with the worst droppable he beats, not every one
    out.sort(key=lambda b: -b.season_gain)
    seen, uniq = set(), []
    for b in out:
        if b.add.player_id in seen:
            continue
        seen.add(b.add.player_id)
        uniq.append(b)
    return uniq[:limit]


# Ranked by how likely the player is to actually miss the game. "Questionable" is the
# mildest designation and most of them play, so it is reported but never treated as
# actionable — acting on every Questionable would churn a roster every Wednesday.
SEVERITY = {"IR": 5, "PUP": 4, "OUT": 4, "DOUBTFUL": 3, "SUSPENDED": 3,
            "QUESTIONABLE": 1}
ACTIONABLE = 3   # severity at or above this is worth a roster move


def _severity(status: str) -> int:
    return SEVERITY.get((status or "").strip().upper(), 2)


def injury_watch(client, players: list, owned: dict[str, str], my_ids: set, *,
                 ttl: int | None = None, limit: int = 12) -> list[InjuryHit]:
    """Injured players across the league, and who inherits the work.

    The valuable case is not your own injury — you already know about that. It is a
    *rival's* starter going down while the player who inherits is still unowned, which
    is findable only because Sleeper exposes every roster.

    Two things this deliberately does not do. It does not call the next-best player at a
    position a "handcuff" regardless of who he is: the replacement must project *below*
    the injured player, or a hurt WR2 returns his own team's WR1 as the beneficiary,
    which is how the first version suggested claiming Ja'Marr Chase to cover Tee
    Higgins. And it does not treat every designation alike — see SEVERITY.
    """
    by_team_pos: dict[tuple, list] = {}
    for p in players:
        by_team_pos.setdefault((p.team, p.position), []).append(p)
    for v in by_team_pos.values():
        v.sort(key=lambda p: -p.base)

    hits: list[InjuryHit] = []
    for p in players:
        status = (p.status or "").strip()
        if not status or status.upper() in {"ACTIVE", "NA"}:
            continue
        pid = p.player_id
        who = "you" if pid in my_ids else owned.get(pid, "free agent")
        if who == "free agent":
            continue
        # The replacement must be BEHIND him, or this returns the team's starter.
        backup = next((q for q in by_team_pos.get((p.team, p.position), [])
                       if q.player_id != pid and q.base < p.base), None)
        hits.append(InjuryHit(
            player_name=p.name, position=p.position, team=p.team, status=status,
            owner=who, handcuff=backup,
            handcuff_free=bool(backup and backup.player_id not in owned
                               and backup.player_id not in my_ids),
        ))
    hits.sort(key=lambda h: (-_severity(h.status), h.owner != "you",
                             not h.handcuff_free,
                             -(h.handcuff.base if h.handcuff else 0)))
    return hits[:limit]
