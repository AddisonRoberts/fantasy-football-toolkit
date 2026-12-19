"""Mock draft — practice against simulated opponents.

The live assistant is only useful if you can drive it under time pressure. This runs a
full draft against nine bots so you can rehearse the real interface: same board, same
VONA, same tier warnings, same keystrokes.

## How the bots pick

Deliberately imperfect, because perfect opponents make for useless practice:

- **ADP with noise.** Each bot samples from the top few available by ADP rather than
  always taking the best. Real drafters reach and fall; a board that always goes chalk
  teaches you nothing about what to do when someone doesn't.
- **Roster sanity.** Bots fill starting slots before luxury picks and won't stack six
  quarterbacks.
- **K and DST last.** Nobody takes a kicker in round 4, and if the bots did, the
  practice would be misleading about who is actually available late.

`--seed` makes a run reproducible, so you can replay the same draft and try a different
strategy against identical opposition.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from .live import DraftState
from .vor import VORPlayer, snake_picks

# Bots avoid these until the endgame — same reasoning as excluding them from VOR values.
LATE_ONLY = frozenset({"K", "DEF", "DST"})

# Roughly how many of each a sane 15-round roster carries.
BOT_POSITION_CAPS = {"QB": 2, "TE": 2, "K": 1, "DEF": 1, "RB": 7, "WR": 8}


@dataclass
class BotTeam:
    slot: int
    players: list[VORPlayer] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        c: dict[str, int] = {}
        for p in self.players:
            c[p.position] = c.get(p.position, 0) + 1
        return c

    def needs_starter(self, roster_positions: list[str]) -> set[str]:
        from .vor import FLEX_SLOTS, _norm

        need: dict[str, int] = {}
        for slot in roster_positions:
            slot = slot.upper()
            if slot in {"BN", "IR", "TAXI"} or slot in FLEX_SLOTS:
                continue
            need[_norm(slot)] = need.get(_norm(slot), 0) + 1
        have = self.counts()
        return {pos for pos, n in need.items() if have.get(pos, 0) < n}


def bot_pick(
    available: list[VORPlayer],
    team: BotTeam,
    roster_positions: list[str],
    rnd: int,
    total_rounds: int,
    rng: random.Random,
    *,
    reach: int = 4,
) -> VORPlayer | None:
    """Choose a player for a bot. ADP-driven, with roster sanity and a little chaos."""
    counts = team.counts()
    endgame = rnd > total_rounds - 3

    pool = [
        p for p in available
        if counts.get(p.position, 0) < BOT_POSITION_CAPS.get(p.position, 99)
        and (endgame or p.position not in LATE_ONLY)
    ]
    if not pool:
        pool = list(available)
    if not pool:
        return None

    # In the last rounds, fill any missing mandatory starter (K/DEF) first.
    missing = team.needs_starter(roster_positions)
    if endgame and missing:
        forced = [p for p in pool if p.position in missing]
        if forced:
            pool = forced

    # ADP order, unknown ADP treated as late.
    pool.sort(key=lambda p: (p.adp if p.adp is not None else 500.0))
    window = pool[: max(1, reach)]
    # Weight toward the top of the window so chalk is likely but not guaranteed.
    weights = [1.0 / (i + 1) for i in range(len(window))]
    return rng.choices(window, weights=weights, k=1)[0]


def run_mock(
    rows: list[VORPlayer],
    state: DraftState,
    *,
    on_my_pick,
    render_fn,
    seed: int | None = None,
    verbose: bool = True,
) -> dict[int, BotTeam]:
    """Run a full mock. `on_my_pick(available)` returns the VORPlayer you choose."""
    rng = random.Random(seed)
    teams = {s: BotTeam(slot=s) for s in range(1, state.teams + 1)}
    order = _pick_order(state.teams, state.rounds)
    taken: set[str] = set()

    for pick_no, (rnd, slot) in enumerate(order, start=1):
        avail = [r for r in rows if r.name not in taken]
        if not avail:
            break

        if slot == state.my_slot:
            if verbose:
                print(render_fn(rows, state))
            choice = on_my_pick(avail)
            if choice is None:
                return teams
            state.my_players.append(choice)
        else:
            choice = bot_pick(avail, teams[slot], state.roster_positions,
                              rnd, state.rounds, rng)
            if choice is None:
                break

        taken.add(choice.name)
        teams[slot].players.append(choice)
        state.drafted_names.add(_norm_name(choice.name))
        state.drafted_ids.add(str(choice.player.player_id))
        state.pick_log.append((pick_no, choice.name, choice.position))

    return teams


def _norm_name(n: str) -> str:
    from .uploads import normalize_name

    return normalize_name(n)


def _pick_order(teams: int, rounds: int) -> list[tuple[int, int]]:
    """(round, slot) for every pick in a snake draft."""
    out = []
    for r in range(1, rounds + 1):
        slots = range(1, teams + 1) if r % 2 else range(teams, 0, -1)
        out.extend((r, s) for s in slots)
    return out


def summarize_roster(players: list[VORPlayer], roster_positions: list[str]) -> str:
    """Fill the starting lineup greedily and report the projected total."""
    from .vor import FLEX_SLOTS, _norm

    remaining = sorted(players, key=lambda p: -p.points)
    used: set[int] = set()
    lines: list[str] = []
    total = 0.0

    def take(eligible: set[str]) -> VORPlayer | None:
        for i, p in enumerate(remaining):
            if i not in used and p.position in eligible:
                used.add(i)
                return p
        return None

    for slot in roster_positions:
        slot = slot.upper()
        if slot in {"BN", "IR", "TAXI"}:
            continue
        eligible = FLEX_SLOTS.get(slot, {_norm(slot)})
        pick = take(set(eligible))
        if pick:
            total += pick.points
            lines.append(f"  {slot:6} {pick.name:24} {pick.position:4} {pick.points:7.1f}")
        else:
            lines.append(f"  {slot:6} {'— EMPTY —':24}")

    bench = [p for i, p in enumerate(remaining) if i not in used]
    lines.append(f"\n  projected starting total: {total:.1f}")
    if bench:
        lines.append("  bench: " + ", ".join(f"{p.name} ({p.position})" for p in bench))
    return "\n".join(lines)
