"""Role, from what actually happened — the thing preseason projections cannot see.

Six days after week 1, Devaughn Vele was the most-added player in fantasy football
with 1.38 million claims and this project's season board still had him at VOR −64,
essentially unmoved. That is not a bug in the board; a season projection is a forecast
of a season and it does not lurch on one game. But it means the tool was structurally
blind to the only question that matters in September: **whose role is bigger than
anyone expected?**

## Targets are the signal, and they are free

Sleeper's season stats carry `rec_tgt`, `off_snp`, `tm_off_snp`, `rec_rz_tgt` and
`rec_air_yd` per player. Summed by team they give target share, snap share and air-yards
share — the same family of metrics `sources/fpnotes.py` has to scrape out of analyst
prose, except measured rather than mentioned, for every player, updated weekly.

**Opportunity is not production, and that is the point.** Points conflate role with
touchdown luck; a target is charged to a player whether he catches it or not. Two real
week-1 lines make the case:

- **Isaiah Likely** — 8 targets on **49%** of snaps. A pure receiving role.
- **Harold Fannin** — 3 targets on **82%** of snaps. He was on the field to block.

Both are "the starting tight end". Only one is a fantasy asset, and points alone took a
week to say so while the split was visible immediately.

## What it cannot tell you

**One game is one game.** Snap share stabilises within a few weeks; target share takes
longer; efficiency (yards per target) barely stabilises at all within a season. So this
reports the *rate* and the sample size it came from, and refuses to rank on efficiency.
`games` is on every record — read it before believing anything here.

It is also **cumulative**, not per-week: Sleeper's season endpoint returns totals to
date, so everything is divided by games played rather than pulled per week.

The honest use is to find players whose ROLE is out of line with their draft cost, then
look at them. It is not a projection and nothing here feeds the board's ordering.
"""

from __future__ import annotations

from scoring.season import SEASON, PRIOR

from dataclasses import dataclass

# Below this many offensive snaps a rate is arithmetic noise — a player with 3 snaps
# and 1 target is not a 33% target-share monster.
MIN_SNAPS = 12

# How far above his POSITION'S median share a player has to sit to be worth a look,
# in share points. Centred rather than absolute — see `find_roles`.
NOTABLE_EDGE = 0.05


@dataclass
class Usage:
    """One player's measured role, to date."""

    player_id: str
    name: str
    position: str
    team: str
    games: int = 0
    snaps: float = 0.0
    team_snaps: float = 0.0
    targets: float = 0.0
    team_targets: float = 0.0
    rz_targets: float = 0.0
    air_yards: float = 0.0
    team_air_yards: float = 0.0
    carries: float = 0.0
    team_carries: float = 0.0
    ppr: float = 0.0

    def _share(self, mine: float, team: float) -> float | None:
        return round(mine / team, 3) if team else None

    @property
    def snap_share(self) -> float | None:
        return self._share(self.snaps, self.team_snaps)

    @property
    def target_share(self) -> float | None:
        return self._share(self.targets, self.team_targets)

    @property
    def air_share(self) -> float | None:
        return self._share(self.air_yards, self.team_air_yards)

    @property
    def carry_share(self) -> float | None:
        return self._share(self.carries, self.team_carries)

    @property
    def targets_per_game(self) -> float:
        return round(self.targets / self.games, 1) if self.games else 0.0

    @property
    def opportunity_share(self) -> float | None:
        """Targets plus carries against the team's total, for comparing RBs to WRs."""
        tot = self.team_targets + self.team_carries
        return self._share(self.targets + self.carries, tot)

    @property
    def blocking_tell(self) -> bool:
        """High snaps, low targets — on the field, but not to catch the ball.

        The Fannin case: 82% of snaps, 3 targets. A player like this is being used,
        which reads as a role, and is not a fantasy asset.
        """
        ss, ts = self.snap_share, self.target_share
        return bool(ss and ts and ss >= 0.65 and ts <= 0.12
                    and self.position in {"TE", "WR"})


def build(client, *, season: int = SEASON, ttl: int | None = None) -> dict[str, Usage]:
    """Measured usage for every player with a stat line this season."""
    rows = client.stats(season, ttl=ttl).payload or []
    meta = client.players(ttl=ttl).payload or {}

    out: dict[str, Usage] = {}
    team_tgt: dict[str, float] = {}
    team_car: dict[str, float] = {}
    team_air: dict[str, float] = {}
    for r in rows:
        pid = str(r.get("player_id"))
        s = r.get("stats") or {}
        m = meta.get(pid) or {}
        pos = (m.get("position") or "").upper()
        if pos not in {"QB", "RB", "WR", "TE"}:
            continue
        team = (r.get("team") or m.get("team") or "").upper()
        u = Usage(
            player_id=pid,
            name=m.get("full_name") or pid,
            position=pos, team=team,
            games=int(s.get("gp") or 0),
            snaps=float(s.get("off_snp") or 0),
            team_snaps=float(s.get("tm_off_snp") or 0),
            targets=float(s.get("rec_tgt") or 0),
            rz_targets=float(s.get("rec_rz_tgt") or 0),
            air_yards=float(s.get("rec_air_yd") or 0),
            carries=float(s.get("rush_att") or 0),
            ppr=float(s.get("pts_ppr") or 0),
        )
        out[pid] = u
        if team:
            # Team snap totals arrive per player and are the SAME number for teammates,
            # so they cannot be summed. Targets and carries genuinely have to be.
            team_tgt[team] = team_tgt.get(team, 0) + u.targets
            team_car[team] = team_car.get(team, 0) + u.carries
            team_air[team] = team_air.get(team, 0) + u.air_yards
    for u in out.values():
        u.team_targets = team_tgt.get(u.team, 0)
        u.team_carries = team_car.get(u.team, 0)
        u.team_air_yards = team_air.get(u.team, 0)
    return out


@dataclass
class RoleFind:
    """A player whose measured role outruns what he cost."""

    usage: Usage
    vor: float | None
    ecr: int | None
    owner: str          # "you", a team name, or "FREE"
    why: list
    edge: float = 0.0   # opportunity share above his position's median


def find_roles(usage: dict[str, Usage], season_rows: dict, owned: dict[str, str],
               my_ids: set, *, free_only: bool = False, limit: int = 15,
               min_share: float = NOTABLE_EDGE) -> list[RoleFind]:
    """Players carrying a real share of an offence that the market had not priced.

    Ranked on opportunity share **centred on the position's own median**, NOT on points
    — the whole point is to find the role before the production shows up, and
    efficiency is deliberately not part of the sort.

    **The centring is not cosmetic.** Opportunity share puts targets and carries over
    the team's total of both, so a receiver's number is diluted by every handoff his
    team makes: a 25%-target-share WR scores about 14%, while a committee back clears
    20% on carries alone. Ranked raw, the first build returned three running backs and
    no receivers at all — it was measuring the position, not the player. This is the
    identical failure `scoring/upside.py` records for dynasty rank and ceiling-minus-
    median, and it takes the identical fix.
    """
    import statistics

    pool = [u for u in usage.values() if u.snaps >= MIN_SNAPS and u.games
            and u.opportunity_share is not None]
    median: dict[str, float] = {}
    for pos in {u.position for u in pool}:
        vals = [u.opportunity_share for u in pool if u.position == pos]
        if vals:
            median[pos] = statistics.median(vals)

    out: list[RoleFind] = []
    for pid, u in usage.items():
        if u.snaps < MIN_SNAPS or not u.games:
            continue
        who = "you" if pid in my_ids else owned.get(pid, "FREE")
        if free_only and who != "FREE":
            continue
        share = u.opportunity_share
        if share is None:
            continue
        edge = share - median.get(u.position, 0.0)
        if edge < min_share:
            continue
        row = season_rows.get(pid)
        vor = getattr(row, "vor", None)
        why = []
        if u.target_share and u.target_share >= 0.20:
            why.append(f"{u.target_share:.0%} of targets")
        if u.snap_share and u.snap_share >= 0.75:
            why.append(f"{u.snap_share:.0%} of snaps")
        if u.rz_targets >= 2:
            why.append(f"{u.rz_targets:.0f} red-zone targets")
        if u.carry_share and u.carry_share >= 0.45:
            why.append(f"{u.carry_share:.0%} of carries")
        if u.blocking_tell:
            why.append("BLOCKING TELL — on the field but not targeted")
        out.append(RoleFind(usage=u, vor=vor, ecr=getattr(row, "ecr", None),
                            owner=who, why=why, edge=round(edge, 3)))
    out.sort(key=lambda f: -f.edge)
    return out[:limit]
