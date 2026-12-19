"""Did last week's projections actually work? Measured against what happened.

Every weekly recommendation this project makes rests on a projected number, and until
a week has been played there is no way to know what those numbers are worth. Sleeper
reports actual scored points per player per week, under the league's own scoring, so
the check is free — and it answers two questions that matter more than any individual
start/sit call.

## How big is the error bar?

This is the one that should change behaviour. `waivers.MEANINGFUL_UPGRADE` is 1.5 and
`lineup.CLOSE_CALL` is 1.5, both chosen as plausible noise floors before any outcome
existed. If the real mean absolute error is several times that, then most of what the
tool calls an "upgrade" is inside the noise and should be presented as a coin flip too.

## Is the matchup adjustment earning its place?

`weekly.py` justifies the FantasyPros multiplier on the *residual clustering by
defense* measured before week 1 — a real signal in the inputs. That is not the same as
the adjustment improving accuracy against outcomes, which is the only thing that
matters. So both are scored on the same players: `proj` (matchup-adjusted) against
`base` (matchup-blind, league-exact only). If the adjustment does not beat the
baseline over a meaningful sample, it should be dropped, however good its rationale.

**One week is not a meaningful sample.** A single slate is roughly 150 player-weeks
with enormous per-player variance, so expect the two to be indistinguishable early.
Accumulate weeks before concluding anything; `weeks=` takes a list for exactly that.
"""

from __future__ import annotations

from scoring.season import SEASON, PRIOR

import statistics
from dataclasses import dataclass, field

# Below this projection a player is a bench body whose actual score is mostly zero, and
# including them flatters the error statistics with easy correct answers.
FLOOR = 3.0


@dataclass
class Shot:
    week: int
    name: str
    position: str
    proj: float          # matchup-adjusted
    base: float          # matchup-blind
    actual: float

    @property
    def error(self) -> float:
        return self.actual - self.proj

    @property
    def base_error(self) -> float:
        return self.actual - self.base


@dataclass
class Calibration:
    league: str
    weeks: list[int] = field(default_factory=list)
    shots: list[Shot] = field(default_factory=list)

    @property
    def n(self) -> int:
        return len(self.shots)

    def _stats(self, vals: list[float]) -> dict:
        if not vals:
            return {"mean": 0.0, "mae": 0.0, "median_ae": 0.0}
        return {
            "mean": round(statistics.mean(vals), 2),
            "mae": round(statistics.mean([abs(v) for v in vals]), 2),
            "median_ae": round(statistics.median([abs(v) for v in vals]), 2),
        }

    @property
    def adjusted(self) -> dict:
        return self._stats([s.error for s in self.shots])

    @property
    def blind(self) -> dict:
        return self._stats([s.base_error for s in self.shots])

    @property
    def matchup_helped(self) -> float:
        """Points of mean absolute error the matchup adjustment removes. Negative = it hurt."""
        return round(self.blind["mae"] - self.adjusted["mae"], 2)

    def by_position(self) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for pos in sorted({s.position for s in self.shots}):
            grp = [s for s in self.shots if s.position == pos]
            out[pos] = {
                "n": len(grp),
                "mae": round(statistics.mean([abs(s.error) for s in grp]), 2),
                "bias": round(statistics.mean([s.error for s in grp]), 2),
            }
        return out

    @property
    def worth_acting_on(self) -> float:
        """The smallest projected gap that is not obviously noise.

        Deliberately conservative: the standard error of a single difference between
        two independent projections, each carrying this measured error. A gap below it
        should be presented as a coin flip whatever the board says.
        """
        return round(self.adjusted["mae"] * 1.41, 1)


def calibrate(client, league_slug: str, rules: dict, league_id: str, *,
              weeks: list[int], season: int = SEASON, ttl: int | None = None,
              directory=None) -> Calibration:
    """Score this league's own projections for completed weeks against real results."""
    from .weekly import WEEKLY_DIR, weekly_board

    cal = Calibration(league=league_slug, weeks=list(weeks))
    for week in weeks:
        players, _rep = weekly_board(client, league_slug, week, rules, season=season,
                                     ttl=ttl, directory=directory or WEEKLY_DIR, apply_matchup=True)
        proj = {p.player_id: p for p in players}
        seen: set[str] = set()
        for m in (client.matchups(league_id, week, ttl=0).payload or []):
            for pid, actual in (m.get("players_points") or {}).items():
                # A player rostered by two teams cannot happen, but a defensive dedupe
                # keeps one bad payload from double-counting him into the statistics.
                if pid in seen:
                    continue
                p = proj.get(pid)
                if p is None or p.proj < FLOOR:
                    continue
                seen.add(pid)
                cal.shots.append(Shot(week=week, name=p.name, position=p.position,
                                      proj=p.proj, base=p.base, actual=float(actual)))
    return cal
