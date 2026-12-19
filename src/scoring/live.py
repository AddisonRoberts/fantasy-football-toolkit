"""Live draft assistant — the board, updated as picks actually happen.

The pre-draft board answers "who is worth what." On the clock the questions are
different and they change every pick:

- Who is *actually* still available?
- What do I still need to start?
- If I skip this position now, who is realistically left at my next pick?
- Is a tier about to empty?

## Two modes, because the leagues differ

**Sleeper (League A, League B) — automatic.** `GET /draft/{draft_id}/picks` returns every pick
as it lands, with `player_id`, `round`, `draft_slot`, and metadata. Polling it needs no
auth and no browser. Your own picks are identified by `draft_slot`.

**League C (ESPN) — manual.** ESPN has no supported public API, and this league is
private ("Viewable to Public: No"), so reading its draft would require account cookies.
That is not something this project will handle. Instead, manual mode takes typed player
names — last name is usually enough — and does the same bookkeeping. It drafts first
(8/26) and has a 60-second pick timer, so keep entry to surnames.

## What "live VONA" adds over the pre-draft version

Pre-draft VONA estimates who survives to your next pick using ADP alone. During a draft
you *know* who is gone, so the estimate only has to cover the picks between now and your
next one. That is a much shorter extrapolation and a much sharper number.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .draft import STREAMING_POSITIONS
from .vor import VORPlayer, snake_picks


@dataclass
class DraftState:
    """Who is gone, what you have, and what you still need."""

    teams: int
    rounds: int
    my_slot: int
    roster_positions: list[str]
    drafted_ids: set[str] = field(default_factory=set)
    drafted_names: set[str] = field(default_factory=set)
    my_players: list[VORPlayer] = field(default_factory=list)
    pick_log: list[tuple[int, str, str]] = field(default_factory=list)  # (pick_no, name, pos)

    @property
    def picks_made(self) -> int:
        return len(self.pick_log)

    @property
    def my_picks(self) -> list[int]:
        return snake_picks(self.my_slot, self.teams, self.rounds)

    @property
    def on_the_clock(self) -> int:
        return self.picks_made + 1

    def next_pick(self) -> int | None:
        """My next pick number, or None if I'm done."""
        return next((p for p in self.my_picks if p >= self.on_the_clock), None)

    def pick_after_next(self) -> int | None:
        upcoming = [p for p in self.my_picks if p >= self.on_the_clock]
        return upcoming[1] if len(upcoming) > 1 else None

    @property
    def is_my_turn(self) -> bool:
        return self.next_pick() == self.on_the_clock

    @property
    def picks_until_my_turn(self) -> int | None:
        n = self.next_pick()
        return None if n is None else n - self.on_the_clock

    def starter_needs(self) -> dict[str, int]:
        """Starting slots still unfilled, flex resolved last."""
        from .vor import FLEX_SLOTS, _norm

        need: dict[str, int] = {}
        flex_slots = 0
        for slot in self.roster_positions:
            slot = slot.upper()
            if slot in {"BN", "IR", "TAXI"}:
                continue
            if slot in FLEX_SLOTS:
                flex_slots += 1
            else:
                need[_norm(slot)] = need.get(_norm(slot), 0) + 1

        have: dict[str, int] = {}
        for p in self.my_players:
            have[p.position] = have.get(p.position, 0) + 1

        remaining = {}
        leftover = dict(have)
        for pos, n in need.items():
            used = min(n, leftover.get(pos, 0))
            leftover[pos] = leftover.get(pos, 0) - used
            if n - used > 0:
                remaining[pos] = n - used
        # Whatever is left over can fill flex.
        spare = sum(v for k, v in leftover.items() if k in {"RB", "WR", "TE"} and v > 0)
        if flex_slots - spare > 0:
            remaining["FLEX"] = flex_slots - spare
        return remaining

    def recent_runs(self, window: int = 8) -> dict[str, int]:
        """Positional counts in the last N picks — catches a run in progress."""
        counts: dict[str, int] = {}
        for _, _, pos in self.pick_log[-window:]:
            counts[pos] = counts.get(pos, 0) + 1
        return counts


def available(rows: list[VORPlayer], state: DraftState) -> list[VORPlayer]:
    from .uploads import normalize_name

    return [
        r for r in rows
        if str(r.player.player_id) not in state.drafted_ids
        and normalize_name(r.name) not in state.drafted_names
    ]


def survivors(rows: list[VORPlayer], upto_pick: int, *, cushion: int = 0) -> list[VORPlayer]:
    """Undrafted players likely to still be there at `upto_pick`, by ADP.

    ADP is a distribution, not a schedule. `cushion` shifts the threshold to be more or
    less conservative; the default takes ADP at face value.
    """
    return [r for r in rows if r.adp is None or r.adp >= upto_pick - cushion]


def live_vona(rows: list[VORPlayer], state: DraftState) -> list[tuple[str, VORPlayer, VORPlayer | None, float]]:
    """Per position: best at MY next pick vs best at the pick after that.

    When it is not yet your turn, "best available" is the wrong baseline — the top of
    the board will be gone before you pick. The comparison that matters is between your
    two upcoming picks, so both sides are filtered by ADP to who realistically survives.

    Drafted players are removed here rather than assumed removed by the caller. The CLI
    passed `available(...)` and the web front end passed the raw board, so the web panel
    named a player who was already gone — in the exact panel used to decide which
    position to take. Filtering internally makes the call site impossible to get wrong;
    it is idempotent when the caller has already filtered.
    """
    rows = available(rows, state)
    mine = state.next_pick()
    after = state.pick_after_next()
    out = []
    for pos in ("RB", "WR", "TE", "QB"):
        pool = [r for r in rows if r.position == pos]
        if not pool:
            continue
        # On the clock: the board is literally what's there. Otherwise project forward.
        now_pool = pool if state.is_my_turn or mine is None else survivors(pool, mine)
        if not now_pool:
            continue
        best_now = now_pool[0]
        if after is None:
            out.append((pos, best_now, None, 0.0))
            continue
        later = survivors(pool, after)
        best_later = later[0] if later else None
        cost = (best_now.vor - best_later.vor) if best_later else best_now.vor
        out.append((pos, best_now, best_later, cost))
    out.sort(key=lambda t: -t[3])
    return out


def _starts_per_position(roster_positions: list[str]) -> dict[str, int]:
    from .vor import FLEX_SLOTS, _norm

    out: dict[str, int] = {}
    for slot in roster_positions:
        slot = slot.upper()
        if slot in {"BN", "IR", "TAXI"} or slot in FLEX_SLOTS:
            continue
        out[_norm(slot)] = out.get(_norm(slot), 0) + 1
    return out


def _bench_cap(position: str, starts: int) -> int:
    """How many of a position is sensible to roster in total.

    Positions you start one of need at most a backup — a third quarterback never plays.
    Positions you start several of carry real bye and injury exposure, so depth there is
    what a bench is actually for.
    """
    if position in {"K", "DEF", "DST"}:
        return starts          # never carry a spare kicker or defense
    if starts <= 1:
        return starts + 1      # QB, TE: one backup
    return 99                  # RB, WR: depth is the point


def recommend(
    rows: list[VORPlayer], state: DraftState, *, top: int = 5
) -> list[tuple[VORPlayer, str]]:
    """What to take now, given roster state — not just the highest VOR.

    Raw VOR is not a draft strategy. Taking the best VOR every pick produces rosters
    with four kickers and no quarterback, because a K1 has positive value over K10 while
    the 200th running back has negative value over his replacement. VOR ranks *players*;
    drafting requires also filling *slots*.

    So the recommendation weights VOR by roster context:

    - **Unfilled starting slots** get a large boost — an empty QB slot is worth more
      than a fourth bench RB regardless of raw VOR.
    - **K and DEF are suppressed** until the final rounds. They are startable-slot
      requirements, not value picks, and taking one early wastes a pick.
    - **Positional scarcity** (how few remain in the best tier) breaks ties.

    Returns (player, reason) pairs so the suggestion can be explained rather than
    obeyed blindly.
    """
    avail = available(rows, state)
    if not avail:
        return []

    needs = state.starter_needs()
    # K and DEF sit in `needs` for almost the whole draft but are endgame picks, so
    # they must not keep the bench logic switched off. "Am I done with starters?" means
    # done with the skill positions.
    skill_needs = {k: v for k, v in needs.items() if k not in STREAMING_POSITIONS}
    rounds_left = state.rounds - (len(state.my_players))
    endgame = rounds_left <= 2
    tiers = tier_status(avail)

    scored: list[tuple[float, VORPlayer, str]] = []
    for p in avail[:120]:
        score = p.vor
        why = []

        if p.position in STREAMING_POSITIONS:
            if not endgame:
                continue  # never a real pick before the last couple of rounds
            if p.position in needs or "FLEX" not in needs:
                score += 60
                why.append("fills a required slot late")

        direct = needs.get(p.position, 0)
        if direct:
            score += 45
            why.append(f"fills {p.position} starter")
        elif p.position in {"RB", "WR", "TE"} and needs.get("FLEX"):
            score += 18
            why.append("fills FLEX")
        elif not skill_needs:
            # Starters are set; this is a bench pick, and bench picks follow different
            # logic. Raw VOR keeps recommending a third QB and fourth TE because their
            # value over a single-slot replacement stays positive, while RB/WR depth
            # goes negative. That is backwards: depth matters most where you start
            # multiple, where byes and injuries actually hurt, and where upside lives.
            have = {}
            for mp in state.my_players:
                have[mp.position] = have.get(mp.position, 0) + 1
            starts = _starts_per_position(state.roster_positions)
            held = have.get(p.position, 0)
            cap = _bench_cap(p.position, starts.get(p.position, 0))
            if held >= cap:
                continue  # already have enough of this position
            if p.position in {"RB", "WR"}:
                score += 25
                why.append("bench depth where it matters")
            else:
                why.append(f"depth ({held + 1} of max {cap})")

        n_left, tier_no = tiers.get(p.position, (99, None))
        if n_left <= 2 and tier_no is not None:
            score += 12
            why.append(f"only {n_left} left in tier {tier_no}")

        if p.sharks and p.sharks.injury_risk and p.sharks.injury_risk >= 70:
            score -= 8
            why.append(f"injury risk {p.sharks.injury_risk:.0f}%")

        scored.append((score, p, "; ".join(why) or "best available"))

    scored.sort(key=lambda t: -t[0])
    return [(p, why) for _, p, why in scored[:top]]


# Noise that surrounds a player name when pasted from a draft log: pick numbers,
# team abbreviations, position tags, round markers.
_PASTE_NOISE = re.compile(
    r"""^\s*(?:\d+\.?\d*\s*)?          # leading "12." or "1.03"
        (?:R\d+\s*)?                     # "R3"
        (?:pick\s*\d+\s*)?              # "pick 42"
    """,
    re.I | re.X,
)
_TRAILING_TAGS = re.compile(
    r"\s*[\(\[]?\b(?:QB|RB|WR|TE|K|D/ST|DST|DEF)\b[\)\]]?\s*$", re.I
)
_TEAM_TAG = re.compile(
    r"\s+\b(?:ARI|ATL|BAL|BUF|CAR|CHI|CIN|CLE|DAL|DEN|DET|GB|HOU|IND|JAX|JAC|KC|LV|LVR|"
    r"LAC|LAR|LA|MIA|MIN|NE|NO|NYG|NYJ|PHI|PIT|SF|SEA|TB|TEN|WAS|WSH|FA)\b", re.I
)


# ESPN's picks feed is two lines per pick:
#     * Jahmyr Gibbs / DET RB
#     R1, P2 - Lamb Chops
# The second line is metadata and MUST NOT be treated as a name. Fantasy team names
# routinely contain player surnames -- "Lamb Chops", "Mixon It Up", "Achane Reaction" --
# so parsing it as a pick would silently mark CeeDee Lamb or Joe Mixon as drafted and
# corrupt every recommendation afterwards.
ESPN_PICK = re.compile(
    r"^\s*\*?\s*(?P<name>.+)\s*/\s*(?P<team>[A-Za-z]{2,3})\s+"
    r"(?P<pos>QB|RB|WR|TE|K|D/ST|DST|DEF)\s*$",
    re.I,
)
ESPN_META = re.compile(
    r"^\s*R(?P<round>\d+)\s*,\s*P(?P<pick>\d+)\s*-\s*(?P<team_name>.+?)\s*$", re.I
)


def is_espn_metadata_only(text: str) -> bool:
    """True if the line is only an ESPN "R1, P2 - Team Name" marker.

    Terminals deliver a multi-line paste to input() one line at a time, so the metadata
    lines arrive on their own. They carry no player and must be dropped silently — not
    reported as errors, and never parsed for names, since team names embed surnames.
    """
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return bool(lines) and all(ESPN_META.match(ln) for ln in lines)


def parse_espn_feed(text: str, teams: int) -> tuple[list[dict], bool]:
    """Parse ESPN's picks feed. Returns (picks, looked_like_espn_feed).

    Each pick becomes {pick_no, name, position, nfl_team, fantasy_team}. The round and
    pick-in-round from the metadata line give an exact absolute pick number, which is
    more reliable than assuming the paste is in order or complete. ESPN numbers P1..Pn
    in draft order within each round, so the snake is already applied:

        absolute = (round - 1) * teams + pick_in_round

    Metadata lines are used only for that, never as player names.
    """
    lines = [ln for ln in text.splitlines() if ln.strip()]
    picks: list[dict] = []
    saw_pick_line = False

    for i, line in enumerate(lines):
        m = ESPN_PICK.match(line)
        if not m:
            continue
        saw_pick_line = True
        entry = {
            "name": m.group("name").strip(" *"),
            "position": m.group("pos").upper(),
            "nfl_team": m.group("team").upper(),
            "pick_no": None,
            "fantasy_team": None,
        }
        # The metadata line follows the pick line.
        if i + 1 < len(lines):
            meta = ESPN_META.match(lines[i + 1])
            if meta:
                rnd = int(meta.group("round"))
                pk = int(meta.group("pick"))
                entry["pick_no"] = (rnd - 1) * teams + pk
                entry["fantasy_team"] = meta.group("team_name").strip()
        picks.append(entry)

    picks.sort(key=lambda e: (e["pick_no"] is None, e["pick_no"] or 0))
    return picks, saw_pick_line


# ESPN's draft-RESULTS table, which is what you get when the pick feed stops being
# copyable mid-draft. One pick spans several lines:
#
#     119
#     (blank)
#     Brian Thomas Jr.
#     Q                 <- optional injury tag
#     JAX
#     WR
#     Lamb Chops
#     138.8  176.6  80
#
# Anchored on the POSITION line because it is the only unambiguous token: the team code
# sits directly above it, the fantasy team directly below, and the name is one or two
# lines up depending on whether an injury tag is present.
TABLE_POS = re.compile(r"^(QB|RB|WR|TE|K|D/ST|DST|DEF)$", re.I)
INJ_TAG = re.compile(r"^[QODP]$|^IR$", re.I)
TEAM_CODE = re.compile(r"^[A-Z]{2,3}$")


def parse_espn_table(text: str, teams: int) -> tuple[list[dict], bool]:
    """Parse the results table. Returns (picks, looked_like_a_table)."""
    lines = [ln.strip() for ln in text.splitlines()]
    out: list[dict] = []
    for i, ln in enumerate(lines):
        if not TABLE_POS.match(ln or ""):
            continue
        if i < 2 or i + 1 >= len(lines):
            continue
        team = lines[i - 1]
        if not TEAM_CODE.match(team or ""):
            continue
        j = i - 2
        if j >= 0 and INJ_TAG.match(lines[j] or ""):
            j -= 1
        if j < 0:
            continue
        name = lines[j]
        if not name or name.isdigit():
            continue
        fantasy = lines[i + 1] if i + 1 < len(lines) else ""
        # Walk back for the pick number that opens the block.
        pick_no = None
        for k in range(j - 1, max(-1, j - 4), -1):
            if lines[k].isdigit():
                pick_no = int(lines[k]); break
        out.append({"name": name, "position": ln.upper(), "nfl_team": team.upper(),
                    "pick_no": pick_no, "fantasy_team": fantasy})
    out.sort(key=lambda e: (e["pick_no"] is None, e["pick_no"] or 0))
    return out, len(out) >= 3


def split_entries(raw: str) -> list[str]:
    """Split a pasted blob into individual player names.

    Manual entry is the whole cost of using this with ESPN — 150 picks typed by hand
    against a 60-second clock. Being able to paste several at once from the draft log,
    noise and all, is the difference between usable and not. Handles commas, newlines,
    semicolons, and strips pick numbers, team codes, and position tags.
    """
    parts = re.split(r"[,;\n]+", raw)
    out = []
    for part in parts:
        t = _PASTE_NOISE.sub("", part.strip())
        t = _TRAILING_TAGS.sub("", t)
        t = _TEAM_TAG.sub("", t)
        t = re.sub(r"\s{2,}", " ", t).strip(" .-\t")
        if t:
            out.append(t)
    return out


def resolve_name(query: str, candidates: list[VORPlayer], normalize) -> tuple[list[VORPlayer], str]:
    """Resolve typed input to a player, preferring the most specific interpretation.

    Manual entry happens against a 60-second pick clock, so this tries hard to land on
    one player before giving up and asking. Precedence:

    1. exact full name
    2. unique **surname** match — "chase" is Ja'Marr Chase, not Chase Brown
    3. unique first-name match — "bijan"
    4. unique prefix match on any token

    Ambiguity is reported rather than guessed: taking the wrong player off the board
    mid-draft is worse than one extra keystroke.
    """
    q = normalize(query)
    if not q:
        return [], "empty"

    exact = [c for c in candidates if normalize(c.name) == q]
    if len(exact) == 1:
        return exact, "exact"

    surname = [c for c in candidates if normalize(c.name).split()[-1:] == [q]]
    if len(surname) == 1:
        return surname, "surname"

    first = [c for c in candidates if normalize(c.name).split()[:1] == [q]]
    if len(first) == 1:
        return first, "first name"

    prefix = [c for c in candidates
              if any(t.startswith(q) for t in normalize(c.name).split())]
    if len(prefix) == 1:
        return prefix, "prefix"

    # Prefer showing surname collisions — usually what the user meant.
    return (surname or prefix or exact), "ambiguous"


def tier_status(rows: list[VORPlayer], *, positions=("RB", "WR", "TE", "QB")) -> dict[str, tuple[int, int]]:
    """Per position: (players left in the best remaining tier, that tier number).

    An emptying tier is the real signal to act — the cliff is between tiers, not between
    adjacent players.
    """
    out = {}
    for pos in positions:
        pool = [r for r in rows if r.position == pos and r.tier is not None]
        if not pool:
            continue
        best_tier = min(r.tier for r in pool)
        out[pos] = (sum(1 for r in pool if r.tier == best_tier), best_tier)
    return out


def render(rows: list[VORPlayer], state: DraftState, *, top: int = 12) -> str:
    """The whole on-the-clock view as one string."""
    avail = available(rows, state)
    lines: list[str] = []

    nxt = state.next_pick()
    until = state.picks_until_my_turn
    header = f"Pick {state.on_the_clock} of {state.teams * state.rounds}  |  "
    if state.is_my_turn:
        header += ">>> YOU ARE ON THE CLOCK <<<"
    elif nxt is None:
        header += "your draft is complete"
    else:
        header += f"your next pick: {nxt}  ({until} away)"
    lines.append(header)

    if state.my_players:
        roster = ", ".join(f"{p.name} ({p.position})" for p in state.my_players)
        lines.append(f"your team ({len(state.my_players)}): {roster}")
    needs = state.starter_needs()
    if needs:
        lines.append("still need: " + ", ".join(f"{k}x{v}" for k, v in sorted(needs.items())))
    else:
        lines.append("still need: starters filled — draft for upside/depth")

    runs = state.recent_runs()
    if runs:
        hot = ", ".join(f"{k} {v}" for k, v in sorted(runs.items(), key=lambda kv: -kv[1]))
        lines.append(f"last 8 picks: {hot}")

    ts = tier_status(avail)
    if ts:
        cliff = ", ".join(
            f"{pos}: {n} left in tier {t}" + ("  <-- THIN" if n <= 2 else "")
            for pos, (n, t) in ts.items()
        )
        lines.append(f"tiers: {cliff}")

    if state.pick_after_next():
        lines.append("")
        label = ("cost of waiting" if state.is_my_turn
                 else f"projected at your picks (ADP-filtered, you are {until} away)")
        lines.append(f"{label} — pick {nxt} vs {state.pick_after_next()}:")
        for pos, now, later, cost in live_vona(avail, state):
            if later is None:
                lines.append(f"   {pos}  {now.name:22} ({now.vor:6.1f})   nothing projected to survive")
            else:
                flag = "  <-- steep" if cost >= 20 else ""
                lines.append(
                    f"   {pos}  {now.name:22} ({now.vor:6.1f})  ->  "
                    f"{later.name:22} ({later.vor:6.1f})   -{cost:5.1f}{flag}"
                )

    if state.is_my_turn:
        from .advice import suggest

        recs = suggest(rows, state, getattr(state, 'levels', None), top=5)
        if recs:
            lines.append("")
            lines.append("SUGGESTED (by how much each adds to your STARTING lineup)")
            for sg in recs:
                lines.append(f"   {sg.player.name:24} {sg.player.position:4} "
                             f"VOR {sg.player.vor:>6.1f}   {sg.reason}")

    skill_full = all(
        sum(1 for q in state.my_players if q.position == pos)
        >= sum(1 for x in state.roster_positions if x.upper() == pos)
        for pos in ("RB", "WR", "TE")
    )
    if skill_full:
        # Sorted by VOR, these players are invisible by construction — a low median is
        # exactly why they are still here. Give them their own block once the starting
        # lineup is set and picks are actually bench picks.
        sleepers = sorted(
            (r for r in avail
             if getattr(r, "upside", None) and r.upside.score >= 40
             and r.position not in STREAMING_POSITIONS),
            key=lambda r: -r.upside.score,
        )[:5]
        if sleepers:
            lines.append("")
            lines.append("HIGH-CEILING BENCH FLIERS (low median is why they're still here)")
            for r in sleepers:
                lines.append(f"   {r.name:22} {r.position:4} up {r.upside.score:>5.1f}  "
                             f"{'; '.join(r.upside.reasons)[:56]}")

    lines.append("")
    lines.append("BEST AVAILABLE")
    lines.append(f"  {'VOR#':>5} {'VOR':>7}  {'POS':4} {'TM':4} {'PLAYER':22} "
                 f"{'TIER':>4} {'ADP':>5} {'BYE':>4} {'INJ':>5} {'UP':>5}  NOTES")
    shown = [r for r in avail if r.position not in STREAMING_POSITIONS][:top]
    for r in shown:
        inj = ""
        if r.sharks and r.sharks.injury_risk is not None:
            inj = f"{r.sharks.injury_risk:.0f}%" + ("!" if r.sharks.injury_risk >= 70 else "")
        notes = []
        if r.signal and r.signal.regression_flag:
            notes.append(r.signal.regression_flag)
        if r.vol and r.vol.cv:
            notes.append(f"cv{r.vol.cv:.0%}")
        if r.value_gap is not None and r.value_gap >= 15:
            notes.append(f"falls +{r.value_gap:.0f}")
        up = getattr(r, "upside", None)
        up_s = ""
        if up and up.score >= 25:
            up_s = f"{up.score:.0f}" + ("!" if up.score >= 55 else "")
            if up.is_rookie:
                notes.append("rookie")
            elif up.age and up.age <= 23:
                notes.append(f"age{up.age}")
        lines.append(
            f"  {r.vor_rank:>5} {r.vor:>7.1f}  {r.position:4} {str(r.player.team or '-'):4} "
            f"{r.name:22} {str(r.tier or '-'):>4} "
            f"{(f'{r.adp:.0f}' if r.adp else '—'):>5} {str(r.bye or '-'):>4} {inj:>5} {up_s:>5}  "
            + " ".join(notes)
        )
    return "\n".join(lines)


def apply_espn_feed(state: "DraftState", text: str, rows: list[VORPlayer],
                    my_team_name: str, normalize) -> tuple[list[str], bool]:
    """Fold a pasted ESPN feed into the state. Returns (unmatched, looked_like_a_feed).

    **Stateless by contract**: the caller resets the state and passes the WHOLE feed every
    time. Accumulating picks incrementally was the original design and it drifted out of
    sync during a real draft — a wrong roster mid-draft is worse than a slow one.

    Shared with the CLI deliberately. Two front ends re-implementing pick attribution is
    how they end up disagreeing about who is on your team on draft night.
    """
    picks, is_feed = parse_espn_feed(text, state.teams)
    if not is_feed:
        # ESPN's results table is the other thing you can copy from a draft room, and
        # mid-draft it is sometimes the ONLY thing you can copy.
        picks, is_feed = parse_espn_table(text, state.teams)
    if not is_feed:
        return [], False

    my_name = (my_team_name or "").strip().lower()
    unmatched: list[str] = []
    for e in picks:
        # ESPN writes defences as "Broncos D/ST", the projection feed as "Denver
        # Broncos". Nothing about the names lines up, but the NFL team code does and is
        # unique, so resolve those by team rather than by name.
        if e["position"] in {"D/ST", "DST", "DEF"}:
            tm = (e.get("nfl_team") or "").upper()
            hit = next((r for r in rows
                        if r.position in {"DEF", "DST"}
                        and (r.player.team or "").upper() == tm
                        and normalize(r.name) not in state.drafted_names), None)
            if hit is not None:
                state.drafted_names.add(normalize(hit.name))
                pick_no = e["pick_no"] or (len(state.pick_log) + 1)
                state.pick_log.append((pick_no, hit.name, hit.position))
                ft = (e.get("fantasy_team") or "").strip().lower()
                if (ft == my_name) if (ft and my_name) else (pick_no in state.my_picks):
                    state.my_players.append(hit)
                continue
        key = normalize(e["name"])
        if key in state.drafted_names:
            continue
        match = next((r for r in rows if normalize(r.name) == key), None)
        if match is None:
            hits, _ = resolve_name(
                e["name"],
                [r for r in rows if normalize(r.name) not in state.drafted_names],
                normalize)
            match = hits[0] if len(hits) == 1 else None
        if match is None:
            unmatched.append(f"{e['name']} ({e['position']})")
            continue
        state.drafted_names.add(normalize(match.name))
        pick_no = e["pick_no"] or (len(state.pick_log) + 1)
        state.pick_log.append((pick_no, match.name, match.position))
        ft = (e.get("fantasy_team") or "").strip().lower()
        mine = (ft == my_name) if (ft and my_name) else (pick_no in state.my_picks)
        if mine:
            state.my_players.append(match)
    state.pick_log.sort(key=lambda t: t[0])
    return unmatched, True


def apply_sleeper_picks(state: DraftState, picks: list[dict], rows_by_id: dict[str, VORPlayer]) -> None:
    """Fold Sleeper's pick feed into the state. Idempotent — safe to call every poll."""
    from .uploads import normalize_name

    state.pick_log.clear()
    state.drafted_ids.clear()
    state.drafted_names.clear()
    state.my_players.clear()

    for p in sorted(picks, key=lambda x: x.get("pick_no", 0)):
        pid = str(p.get("player_id"))
        md = p.get("metadata") or {}
        name = " ".join(x for x in (md.get("first_name"), md.get("last_name")) if x)
        pos = (md.get("position") or "?").upper()
        state.drafted_ids.add(pid)
        if name:
            state.drafted_names.add(normalize_name(name))
        state.pick_log.append((p.get("pick_no", 0), name, pos))
        if p.get("draft_slot") == state.my_slot:
            vp = rows_by_id.get(pid)
            if vp is not None:
                state.my_players.append(vp)


def positional_rank_map(rows: list[VORPlayer]) -> dict[str, dict[str, int]]:
    """Positional rank by ADP — the WR1, WR2, … the market implies.

    Deliberately ADP-based rather than VOR-based. "WR12" is a market concept: it is what
    everyone else in the room thinks the order is. Ranking by our own VOR would answer a
    different question and make the comparison circular, since the whole point is to
    measure our board against the room's.
    """
    out: dict[str, dict[str, int]] = {}
    for pos in ("QB", "RB", "WR", "TE"):
        pool = sorted((r for r in rows if r.position == pos and r.adp),
                      key=lambda r: r.adp)
        out[pos] = {r.name: i for i, r in enumerate(pool, 1)}
    return out


def falling_players(rows: list[VORPlayer], state: "DraftState", *,
                    min_slip: int = 10, top: int = 8) -> list[dict]:
    """Players still on the board well past where the market says they go.

    `slip` is picks-past-ADP: at pick 40, a player with ADP 25 has slipped 15. Streaming
    positions are excluded — a kicker is always "falling" because his ADP is late and
    nobody wants him early, which is noise rather than value.
    """
    now = state.on_the_clock
    out = []
    for r in available(rows, state):
        if r.position in {"K", "DEF", "DST"} or not r.adp:
            continue
        slip = now - r.adp
        if slip >= min_slip:
            out.append({"name": r.name, "pos": r.position, "adp": round(r.adp),
                        "slip": round(slip), "vor": round(r.vor, 1),
                        "tier": r.tier, "ranks": getattr(r, "source_ranks", {}) or {}})
    out.sort(key=lambda d: -d["slip"])
    return out[:top]


def positional_edge(rows: list[VORPlayer], state: "DraftState") -> list[dict]:
    """Per position: the rank you can get now versus the rank this pick normally buys.

    This is the "WR12 where WR24 usually goes" measure. Expected rank is how many players
    at that position the market would have taken by this pick; actual is the positional
    rank of the best one still there. The difference is how many rungs of the positional
    ladder the room has left on the table.

    A positive edge is the reason to take that position NOW rather than the one your
    roster nominally needs more.
    """
    now = state.on_the_clock
    pmap = positional_rank_map(rows)
    avail = available(rows, state)
    out = []
    for pos in ("RB", "WR", "TE", "QB"):
        ranked = pmap.get(pos, {})
        if not ranked:
            continue
        # How many at this position the market expects to be gone by now.
        expected = sum(1 for r in rows
                       if r.position == pos and r.adp and r.adp <= now)
        best = next((r for r in avail if r.position == pos and r.name in ranked), None)
        if best is None or expected < 1:
            continue
        actual = ranked[best.name]
        out.append({
            "pos": pos, "best": best.name, "actual_rank": actual,
            "expected_rank": expected + 1, "edge": (expected + 1) - actual,
            "vor": round(best.vor, 1), "adp": round(best.adp) if best.adp else None,
        })
    out.sort(key=lambda d: -d["edge"])
    return out
