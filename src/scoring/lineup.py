"""Rosters and the weekly lineup decision.

Two things live here: reading who you actually own, and choosing who starts.

## Reading a roster

Sleeper is automatic — `GET /league/{id}/rosters` needs no auth and returns player ids,
which map to the same player records everything else here uses.

**ESPN is not, and will not be.** League C is private, and reading it would need
account cookies this project refuses to handle (see CLAUDE.md). Its roster is therefore
a plain text file in `leagues/rosters/`, one player per line, which the user edits after
a waiver move. That is a real cost — a stale file produces a confident lineup for a team
you no longer have — so `load_roster` reports the file's age and every name it could not
resolve, rather than dropping them.

## Choosing a lineup

Dedicated slots fill before FLEX, and FLEX takes whoever is left over — the same greedy
order `advice.lineup_total` uses, so the draft board and the weekly lineup cannot
disagree about what a roster is worth.

Two things are surfaced that a bare "best lineup" would hide:

- **Close calls.** When the starter and the best benched alternative for a slot are
  within `CLOSE_CALL`, the decision is inside the noise of any projection and should be
  presented as a coin flip, not an instruction.
- **Matchup flips.** When the matchup adjustment changes who starts — the league-exact
  baseline preferred one player and FantasyPros' view of the week preferred another —
  that divergence is named explicitly. It is the weekly form of Rule 3: when the
  re-weighting changes the answer, say so.

## A player who has been ruled out is not a lineup option

Neither projection source zeroes a player who will not play. Sleeper still projected
A.J. Brown at 16.9 the morning after he left a game with a high ankle sprain and was
designated Out, and FantasyPros still ranked him. The optimizer started him, printed
`[Out]` next to his name, and reported the lineup as optimal — a confident wrong answer
of exactly the kind this project exists to avoid, and one that would have cost a real
starting slot in week 2.

So `SIDELINED` designations are removed from the startable pool rather than annotated.
They are not dropped silently: they come back on `Lineup.sidelined` with the projection
they would have carried, so the exclusion is visible as a decision.

`Doubtful` is included, matching `waivers.SEVERITY` — the same line CLAUDE.md already
draws with `!!`. `Questionable` is not: it is 4% of offensive players and most of them
play, so benching on it would churn a lineup every week.

## A player in an IR slot cannot start, whatever his designation says

Sleeper's `GET /league/{id}/rosters` puts reserve players in the `players` array AND in
`reserve`. Reading `players` alone therefore hands the optimizer men who are not on the
active roster at all — and the failure is silent and specific: it only shows once a
player is upgraded off `Out`, because until then `SIDELINED` was filtering him for the
wrong reason.

Caught in week 3 with Zay Flowers, upgraded to Questionable while still in the IR slot.
He is startable in every sense the projection can see, and cannot be put in a lineup.
`load_roster` now returns active players only and reports the reserve list separately.

## A player whose game has kicked off is fixed where he stands

Both platforms lock a player at kickoff, in a starting slot or on the bench. Until
week 4 the optimizer did not know. After Thursday's Browns game it still told the
League B to bench Harold Fannin for Jordan Addison. Fannin was already locked into
FLEX, so the platform would refuse the move. The lineup also misstated the decision
that was still open, which was Wilson vs Addison for the second WR slot.

`week_locks` reads which teams have kicked off from Sleeper's schedule feed (no auth,
NFL-wide, so it serves the ESPN league too) and turns your roster into **pins**:

- **Sleeper**: the roster's `starters` array says exactly where each locked player sits,
  so locked starters are pinned to their slot and locked bench players stay benched.
- **ESPN**: there is no API to say where they sit. Locked players are **assumed benched**,
  the assumption is printed, and `started` (the CLI's `--started`) moves named players
  into the lineup. A silent guess either way is how a lineup ends up describing a team
  you do not have.

`optimize` places the pins first and optimizes only the slots still open. A locked
starter carries no alternative or margin, since there is no decision left, and
`waivers.find_upgrades` skips his slot.

A game counts as kicked off when Sleeper's `status` leaves `pre_game`, or when its date
is already past, which guards against a feed that never flipped. Sleeper flips the
status at kickoff, so a run in the first minutes of a game can still see it open. Re-run
after kickoff.
"""

from __future__ import annotations

from scoring.season import SEASON, PRIOR

import datetime
from dataclasses import dataclass, field
from pathlib import Path

from .uploads import normalize_name
from .vor import FLEX_SLOTS, _norm

ROSTER_DIR = Path("leagues/rosters")

# Rosters are read with ttl=0 — ALWAYS a live fetch, never the HTTP cache.
#
# The client's default TTL is an hour, which is right for projections and for the 5MB
# player blob and exactly wrong here: the roster is the one thing that changes when the
# user acts. A waiver claim processed at 3am was invisible until the cache expired, and
# the tool went on confidently setting a lineup containing a player who had been
# dropped. It is a small request; correctness beats the round trip.
ROSTER_TTL = 0

# Two starters this close are a coin flip, not a recommendation.
CLOSE_CALL = 1.5

BENCH_SLOTS = {"BN", "IR", "TAXI"}

# Pin values for `optimize(pins=...)`. Anything else is a slot name ("FLEX", "RB").
PIN_BENCH = "BN"      # locked on the bench
PIN_ANY = "*"         # locked in the lineup, slot unknown (ESPN, via --started)

# Schedule status flips at kickoff on Sunday afternoons; an hour-old cache would not.
SCHEDULE_TTL = 120
NOT_STARTED = {"pre_game", "canceled", "cancelled", "postponed"}

# Designations that mean "will not play". Kept in step with waivers.SEVERITY >=
# ACTIONABLE, which is the same line CLAUDE.md draws with `!!`. Questionable is
# deliberately absent — most Questionable players play.
SIDELINED = {"OUT", "DOUBTFUL", "IR", "PUP", "SUSP", "SUSPENDED", "DNR", "NA"}


def is_sidelined(player) -> bool:
    return (getattr(player, "status", "") or "").strip().upper() in SIDELINED


@dataclass
class Slot:
    slot: str
    player: object | None = None
    alternative: object | None = None   # best benched player eligible here
    margin: float | None = None
    flipped: bool = False               # matchup adjustment changed the choice
    locked: bool = False                # his game kicked off; not a decision any more


@dataclass
class Lineup:
    league: str
    week: int
    slots: list[Slot] = field(default_factory=list)
    bench: list = field(default_factory=list)
    missing: list[str] = field(default_factory=list)   # roster names not projected
    sidelined: list = field(default_factory=list)      # ruled out, held back from the pool

    @property
    def total(self) -> float:
        return round(sum(s.player.proj for s in self.slots if s.player), 2)

    @property
    def holes(self) -> list[str]:
        return [s.slot for s in self.slots if s.player is None]

    @property
    def close_calls(self) -> list[Slot]:
        return [s for s in self.slots
                if s.margin is not None and s.margin <= CLOSE_CALL]


def roster_file(league_slug: str) -> Path:
    return ROSTER_DIR / f"{league_slug}.txt"


def load_manual_roster(league_slug: str) -> tuple[list[str], float | None]:
    """Names from `leagues/rosters/<slug>.txt`. Returns (names, age_in_days)."""
    path = roster_file(league_slug)
    if not path.exists():
        raise FileNotFoundError(
            f"{path} not found. This league has no API, so its roster is a file — "
            f"one player per line. Create it and re-run."
        )
    names = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            names.append(line)
    age = (datetime.datetime.now().timestamp() - path.stat().st_mtime) / 86400
    return names, age


def load_roster(client, league_slug: str, cfg: dict, *, username: str = "",
                ttl: int | None = ROSTER_TTL) -> tuple[list[str], dict]:
    """Player ids (Sleeper) or names (manual) for the user's team, plus a report.

    `ttl` defaults to ROSTER_TTL (0 — live). Callers should not override it.
    """
    if cfg.get("platform") == "sleeper" and cfg.get("league_id"):
        ttl = ROSTER_TTL if ttl is None else ttl
        rosters = client.rosters(cfg["league_id"], ttl=ttl).payload or []
        users = client.users(cfg["league_id"], ttl=ttl).payload or []
        want = (username or cfg.get("my_username") or "").strip().lower()
        uid = None
        for u in users:
            if (u.get("display_name") or "").lower() == want:
                uid = u.get("user_id")
                break
        if uid is None and len(rosters) and cfg.get("draft_slot"):
            # Fall back to the draft order, which maps user id -> slot.
            uid = None
        mine = next((r for r in rosters if str(r.get("owner_id")) == str(uid)), None)
        if mine is None:
            raise ValueError(
                f"could not find your roster in {league_slug}. Pass --username, or set "
                f"my_username in the league file. Known: "
                + ", ".join(sorted((u.get("display_name") or "?") for u in users))
            )
        # `players` includes everyone in `reserve`. An IR player cannot be started, so
        # he must not reach the optimizer — see the module docstring.
        reserve = {str(p) for p in (mine.get("reserve") or [])}
        active = [str(p) for p in (mine.get("players") or []) if str(p) not in reserve]
        return active, {
            "source": "sleeper", "age_days": 0.0,
            "reserve": sorted(reserve),
            # Who is in each starting slot right now, in roster_positions order ("0" =
            # empty). Only read for players whose game has kicked off — see week_locks.
            "starters": [str(p) for p in (mine.get("starters") or [])],
        }

    names, age = load_manual_roster(league_slug)
    return names, {"source": str(roster_file(league_slug)), "age_days": age}


def roster_positions_for(client, league_slug: str, cfg: dict,
                         ttl: int | None = None) -> list[str]:
    """Starting slots for a league. Live from Sleeper, from the file otherwise.

    The league payload is authoritative for the two Sleeper leagues — a commissioner can
    change a FLEX count mid-season and the committed file would not know. League C has
    no API, so its file is all there is.
    """
    if cfg.get("platform") == "sleeper" and cfg.get("league_id"):
        lg = client.league(cfg["league_id"], ttl=ttl).payload or {}
        pos = lg.get("roster_positions")
        if pos:
            return list(pos)
    pos = cfg.get("roster_positions")
    if not pos:
        raise ValueError(f"{league_slug}: no roster_positions in the league config")
    return list(pos)


# Sleeper code -> (city, nickname). Defenses are written many ways in a hand-kept roster
# file: "Baltimore Ravens", "Ravens D/ST", "BAL DEF".
TEAM_NAMES = {
    "ARI": ("Arizona", "Cardinals"), "ATL": ("Atlanta", "Falcons"),
    "BAL": ("Baltimore", "Ravens"), "BUF": ("Buffalo", "Bills"),
    "CAR": ("Carolina", "Panthers"), "CHI": ("Chicago", "Bears"),
    "CIN": ("Cincinnati", "Bengals"), "CLE": ("Cleveland", "Browns"),
    "DAL": ("Dallas", "Cowboys"), "DEN": ("Denver", "Broncos"),
    "DET": ("Detroit", "Lions"), "GB": ("Green Bay", "Packers"),
    "HOU": ("Houston", "Texans"), "IND": ("Indianapolis", "Colts"),
    "JAX": ("Jacksonville", "Jaguars"), "KC": ("Kansas City", "Chiefs"),
    "LV": ("Las Vegas", "Raiders"), "LAC": ("Los Angeles", "Chargers"),
    "LAR": ("Los Angeles", "Rams"), "MIA": ("Miami", "Dolphins"),
    "MIN": ("Minnesota", "Vikings"), "NE": ("New England", "Patriots"),
    "NO": ("New Orleans", "Saints"), "NYG": ("New York", "Giants"),
    "NYJ": ("New York", "Jets"), "PHI": ("Philadelphia", "Eagles"),
    "PIT": ("Pittsburgh", "Steelers"), "SF": ("San Francisco", "49ers"),
    "SEA": ("Seattle", "Seahawks"), "TB": ("Tampa Bay", "Buccaneers"),
    "TEN": ("Tennessee", "Titans"), "WAS": ("Washington", "Commanders"),
}
_DEF_MARKERS = {"DST", "D/ST", "DEF", "DEFENSE", "D"}


def defense_team(entry: str) -> str | None:
    """The team a roster line names as a DEFENSE, or None.

    Whole words only. The first version matched a team code anywhere in the string, so
    once Jadarian Price went on IR and lost his projection, "JADARIAN PRICE" fell through
    to this fallback, matched ARI, and put the Cardinals defense on the bench. NE, NO,
    TEN and BAL sit inside plenty of other surnames. A nickname is enough on its own
    ("Ravens"). A code or city has to be the whole line, or come with a marker ("BAL
    DEF", "Baltimore D/ST").
    """
    up = " ".join(entry.upper().split())
    words = set(up.replace("-", " ").split())
    marked = bool(words & _DEF_MARKERS) or "D/ST" in up
    for code, (_city, nick) in TEAM_NAMES.items():
        if nick.upper() in words:                  # nicknames are unique per team
            return code
    for code, (city, _nick) in TEAM_NAMES.items():
        if up == code or (marked and code in words):
            return code
    for code, (city, _nick) in TEAM_NAMES.items():
        # "Los Angeles" and "New York" each name two teams, so a city alone cannot.
        if marked and city.upper() in up and city not in {"Los Angeles", "New York"}:
            return code
    return None


def resolve(roster: list[str], players: list, source: str) -> tuple[list, list[str]]:
    """Match roster entries to projected players. Returns (found, unresolved)."""
    by_id = {p.player_id: p for p in players}
    by_name = {normalize_name(p.name): p for p in players}
    by_team_def = {p.team: p for p in players if p.position == "DEF"}

    found, missing = [], []
    for entry in roster:
        hit = by_id.get(entry) if source == "sleeper" else None
        if hit is None:
            key = normalize_name(entry)
            hit = by_name.get(key)
        if hit is None:
            team = defense_team(entry)
            hit = by_team_def.get(team) if team else None
        if hit is None:
            missing.append(entry)
        else:
            found.append(hit)
    return found, missing


def rank_disagreements(lineup) -> list[tuple]:
    """Slots where FantasyPros ranks a benched player above the one you are starting.

    The consensus weekly rank is a genuinely different opinion from the league-scored
    projection, and worth surfacing — but it is NOT independent of it. `weekly.py`
    scales every projection by `fp_proj / sleeper_ppr`, and `fp_proj` comes from the
    same FantasyPros export as the rank. So agreement is partly built in, and only
    DISagreement carries information: it means this league's scoring, or Sleeper's stat
    line, moved a player past where the consensus has him.

    Returns (slot, starter, bench_alternative) for each, comparing within a position —
    ranks are positional and a WR12 cannot be compared to a TE5.
    """
    out = []
    for s in lineup.slots:
        p = s.player
        if p is None or s.locked or not getattr(p, "ecr", None):
            continue
        for b in lineup.bench:
            if getattr(b, "locked", False):
                continue
            if b.position == p.position and getattr(b, "ecr", None) and b.ecr < p.ecr:
                out.append((s.slot, p, b))
    return out


def kicked_off(schedule: list[dict], week: int, today: datetime.date) -> set[str]:
    """Team codes whose game this week has started (or finished)."""
    out: set[str] = set()
    for g in schedule or []:
        if g.get("week") != week:
            continue
        status = (g.get("status") or "").strip().lower()
        try:
            past = datetime.date.fromisoformat(g.get("date") or "") < today
        except ValueError:
            past = False
        if status in {"canceled", "cancelled", "postponed"}:
            continue
        if status not in NOT_STARTED or past:
            out.update(t for t in (g.get("home"), g.get("away")) if t)
    return out


# The NFL's final injury report, the one that carries official game designations, lands
# two days before kickoff (Friday for a Sunday game). An "Out" read earlier than that is
# carried over from last week's game or is somebody's guess, not a ruling.
#
# Week 5: Justin Jefferson read "Out" on Tuesday, left over from week 4. The board held him
# out and the advice repeated it. He cleared late and scored 18.8 on the League C bench
# while Metcalf scored 5.3 in his place. It didn't decide that game, but it would have
# decided a closer one.
FINAL_REPORT_DAYS = 2
PROVISIONAL_STATUSES = {"OUT", "DOUBTFUL"}


def game_dates(schedule: list[dict], week: int) -> dict[str, datetime.date]:
    """Team -> this week's game date, from the same schedule feed as the locks."""
    out: dict[str, datetime.date] = {}
    for g in schedule or []:
        if g.get("week") != week:
            continue
        try:
            d = datetime.date.fromisoformat(g.get("date") or "")
        except ValueError:
            continue
        for t in (g.get("home"), g.get("away")):
            if t:
                out[t] = d
    return out


def provisional_out(status: str, team: str, dates: dict, today: datetime.date) -> bool:
    """An Out/Doubtful read before the final injury report could have been issued."""
    if (status or "").strip().upper() not in PROVISIONAL_STATUSES:
        return False
    d = dates.get(team)
    return d is not None and today < d - datetime.timedelta(days=FINAL_REPORT_DAYS)


# Sleeper's per-league IR eligibility: settings.reserve_allow_<key> = 1 allows it.
# "IR" itself is always eligible. Anything not listed (Questionable, healthy) never is.
_IR_KEYS = {"OUT": "out", "DOUBTFUL": "doubtful", "SUS": "sus", "SUSPENDED": "sus",
            "NA": "na", "DNR": "dnr", "COV": "cov", "PUP": "na"}


def ir_eligible(status: str, settings: dict) -> bool:
    """Can a player with this designation sit in this Sleeper league's IR slot?

    An ineligible player in the slot is not just wasted: Sleeper blocks EVERY add until
    he is moved. League A allows Out but not Doubtful, so Breece Hall going Out -> Doubtful
    in week 6 silently locked the roster on the day Jalen Hurts went Out and a QB was
    needed. Week 4 was the same trap (Hall upgraded to Questionable).
    """
    st = (status or "").strip().upper()
    if st == "IR":
        return True
    key = _IR_KEYS.get(st)
    return bool(key and (settings or {}).get(f"reserve_allow_{key}"))


def bye_teams(schedule: list[dict], week: int) -> set[str]:
    """Teams with no game this week, from the same schedule feed as the locks."""
    every = {g.get(k) for g in schedule or [] for k in ("home", "away") if g.get(k)}
    playing = {g.get(k) for g in schedule or [] if g.get("week") == week
               for k in ("home", "away") if g.get(k)}
    return every - playing if playing else set()


def ir_slot_count(client, cfg: dict, roster_positions: list[str], *,
                  ttl: int | None = None) -> int:
    """How many IR slots a league has.

    Sleeper does NOT list reserve slots in `roster_positions`; they live in
    `settings.reserve_slots`. Reading roster_positions alone said League A (1 IR) and
    League B (2 IR) had none. For a file-configured league, the slot list is all there is.
    """
    if cfg.get("platform") == "sleeper" and cfg.get("league_id"):
        lg = client.league(cfg["league_id"], ttl=ttl).payload or {}
        return int((lg.get("settings") or {}).get("reserve_slots") or 0)
    return sum(1 for x in roster_positions if x.upper() == "IR")


def build_pins(mine: list, locked_teams: set[str], *, starters: list[str] | None = None,
               starting_slots: list[str] | None = None,
               started: list[str] | tuple = ()) -> tuple[dict[str, str], list]:
    """Pins for every rostered player whose team has kicked off.

    With `starters` (Sleeper), the slot is read off the platform. Without it (ESPN),
    a locked player is benched unless his name matches one in `started`. Returns
    (pins, assumed_bench), the second listing the players placed by assumption.
    """
    pins: dict[str, str] = {}
    assumed: list = []
    locked = [p for p in mine if p.team in locked_teams]
    if starters is not None:
        at = {pid: slot for pid, slot in zip(starters, starting_slots or [])
              if pid and pid != "0"}
        return {p.player_id: at.get(p.player_id, PIN_BENCH) for p in locked}, []

    # Full name or surname, among LOCKED players only, and ambiguity raises: the same
    # rule as live manual entry — guessing wrong mid-week is worse than retyping.
    starting: set[str] = set()
    for raw in started:
        term = normalize_name(raw)
        if not term:
            continue
        hits = [p for p in locked if normalize_name(p.name) == term] or \
               [p for p in locked if normalize_name(p.name).split()[-1:] == [term]]
        if not hits:
            # A defense is named "BAL DEF", so its surname is "def"; let "Ravens" or
            # "BAL" find it the way the roster file does.
            team = defense_team(raw)
            hits = [p for p in locked if p.position == "DEF" and team and p.team == team]
        if len(hits) != 1:
            names = ", ".join(p.name for p in locked) or "nobody"
            raise ValueError(
                f"--started {raw!r} matches {len(hits)} locked players "
                f"({', '.join(p.name for p in hits) or 'none'}). Locked: {names}.")
        starting.add(hits[0].player_id)
    for p in locked:
        if p.player_id in starting:
            pins[p.player_id] = PIN_ANY
        else:
            pins[p.player_id] = PIN_BENCH
            assumed.append(p)
    return pins, assumed


def week_locks(client, cfg: dict, week: int, mine: list, rr: dict,
               roster_positions: list[str], *, started: list[str] | tuple = (),
               season: int | str = SEASON, today: datetime.date | None = None,
               ttl: int = SCHEDULE_TTL) -> dict:
    """Which of your players are locked this week, and where. Shared by CLI and web.

    Returns {"teams", "pins", "assumed_bench", "slot_source"}. A failed schedule read
    is reported, not swallowed: no locks then means "unknown", which the caller prints.
    """
    if today is None:
        try:
            from zoneinfo import ZoneInfo
            today = datetime.datetime.now(ZoneInfo("America/New_York")).date()
        except Exception:
            today = datetime.date.today()
    try:
        sched = client.schedule(season, ttl=ttl).payload or []
    except Exception as exc:          # never let the lock check take the lineup down
        return {"teams": [], "pins": {}, "assumed_bench": [], "byes": [],
                "game_dates": {}, "today": today,
                "slot_source": "", "error": f"{type(exc).__name__}: {exc}"}
    teams = kicked_off(sched, week, today)
    byes = bye_teams(sched, week)
    sleeper = rr.get("source") == "sleeper"
    slots = [x.upper() for x in roster_positions if x.upper() not in BENCH_SLOTS]
    pins, assumed = build_pins(
        mine, teams,
        starters=rr.get("starters") if sleeper else None,
        starting_slots=slots if sleeper else None,
        started=started)
    return {"teams": sorted(teams), "pins": pins, "assumed_bench": assumed,
            "byes": sorted(byes), "game_dates": game_dates(sched, week), "today": today,
            "slot_source": "sleeper" if sleeper else "assumed"}


def optimize(players: list, roster_positions: list[str], league: str, week: int,
             *, missing: list[str] | None = None,
             pins: dict[str, str] | None = None) -> Lineup:
    """Best legal lineup, with close calls and matchup flips surfaced.

    `pins` maps player_id to the slot he is locked into, `PIN_BENCH`, or `PIN_ANY`
    (see the module docstring). Pinned players are placed first and never moved.
    """
    pins = pins or {}
    slots = [s.upper() for s in roster_positions if s.upper() not in BENCH_SLOTS]
    # Dedicated slots first; FLEX takes the leftovers.
    slots.sort(key=lambda s: s in FLEX_SLOTS)
    recs = [Slot(slot=s) for s in slots]

    for p in players:
        if p.player_id in pins:
            p.locked = True
    pinned = [p for p in players if p.player_id in pins]
    free = [p for p in players if p.player_id not in pins]

    # Ruled out is not a projection problem to annotate around — it is a fact that
    # removes a player from the pool. See the module docstring. A locked player is
    # past that question: he is wherever the platform has him.
    benched = [p for p in free if is_sidelined(p)]
    available = [p for p in free if not is_sidelined(p)]

    def place(p, want: str | None) -> bool:
        for rec in recs:
            if rec.player is not None:
                continue
            ok = (rec.slot == want) if want else \
                p.position in FLEX_SLOTS.get(rec.slot, {_norm(rec.slot)})
            if ok:
                rec.player, rec.locked = p, True
                return True
        return False

    locked_bench = []
    # Exact slots before PIN_ANY, so an unknown-slot pin cannot take a named one.
    for p in sorted(pinned, key=lambda p: pins[p.player_id] == PIN_ANY):
        want = pins[p.player_id]
        if want == PIN_BENCH:
            locked_bench.append(p)
        elif not place(p, None if want == PIN_ANY else want):
            if want == PIN_ANY or not place(p, None):
                locked_bench.append(p)    # no slot left for him; report, never drop

    remaining = sorted(available, key=lambda p: -p.proj)
    used: set[int] = set()
    out = Lineup(league=league, week=week, missing=list(missing or []),
                 sidelined=sorted(benched, key=lambda p: -p.proj))

    for rec in recs:
        if rec.player is None:
            eligible = FLEX_SLOTS.get(rec.slot, {_norm(rec.slot)})
            pool = [p for p in remaining if id(p) not in used and p.position in eligible]
            if pool:
                rec.player = pool[0]
                used.add(id(pool[0]))
                if len(pool) > 1:
                    rec.alternative = pool[1]
                    rec.margin = round(pool[0].proj - pool[1].proj, 2)
                    # Did the matchup adjustment change the answer? Compare on `base`,
                    # which is the same number with the matchup taken back out.
                    if pool[1].base > pool[0].base:
                        rec.flipped = True
        out.slots.append(rec)

    out.bench = sorted([p for p in available if id(p) not in used] + locked_bench,
                       key=lambda p: -p.proj)
    return out
