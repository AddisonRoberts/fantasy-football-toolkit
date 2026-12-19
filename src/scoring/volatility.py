"""Week-to-week volatility, from actual results rather than projections.

## Why not use the projections

ESPN publishes per-week projections, which looked like a free source of variance. They
are not: measured across 239 players, the coefficient of variation of a player's own
weekly projections has a **median of 4.2%** (Jahmyr Gibbs ranges 20.3–23.0 over 17
weeks). Real week-to-week fantasy scoring has a median CV of **56%**.

The weekly rows are a season total spread across the schedule with small adjustments —
not a forecast of any given week. Deriving floor/ceiling from them would produce
confident-looking numbers describing nothing. So volatility comes from 2025 *actuals*.

## What this measures, and what it doesn't

This is **realised** 2025 volatility, not a 2026 forecast. Consistency is moderately
sticky year to year — usage patterns persist, and a back who gets 18 touches every week
is structurally steadier than a receiver living on deep targets — but role changes,
new offenses, and injuries all break it. Treat it as a prior, and say that it is one.

## Why it matters differently per league

- **League B is winner-take-all.** Second place pays what tenth pays. When only
  first place counts, variance is an asset, not a risk: you need the tail outcome, and
  a high-floor roster that reliably finishes third wins nothing.
- **League A and League C pay for reaching and surviving the playoffs.** Floor matters more
  there — and League C's two-week playoff matchups reward consistency further, since a
  single spike week can't carry a round.

The board reports the number; the league file says which direction to read it.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass

MIN_GAMES = 8
MIN_PPG = 4.0


@dataclass
class Volatility:
    games: int
    mean: float
    stdev: float
    floor: float          # 20th percentile week
    ceiling: float        # 80th percentile week
    boom_rate: float      # share of games >= 1.5x his own mean
    bust_rate: float      # share of games <= 0.5x his own mean

    @property
    def cv(self) -> float:
        return self.stdev / self.mean if self.mean else 0.0

    def label(self, median_cv: float) -> str:
        """Consistency relative to the player pool, not an absolute scale."""
        if not self.mean:
            return ""
        d = self.cv - median_cv
        if d <= -0.12:
            return "steady"
        if d <= -0.05:
            return "steady-ish"
        if d >= 0.12:
            return "VOLATILE"
        if d >= 0.05:
            return "swingy"
        return ""


def fetch_weekly_series(
    client, season: int, *, weeks: range = range(1, 19), ttl: int | None = None
) -> dict[str, dict[int, float]]:
    """Per-player weekly PPR scores for a season, keyed by Sleeper player_id."""
    series: dict[str, dict[int, float]] = {}
    for wk in weeks:
        try:
            payload = client.get(
                f"stats/nfl/{season}/{wk}?season_type=regular"
                "&position[]=QB&position[]=RB&position[]=WR&position[]=TE"
                "&position[]=K&position[]=DEF&order_by=pts_ppr",
                ttl=ttl,
                versioned=False,
            ).payload
        except Exception:
            continue
        for row in payload or []:
            stats = row.get("stats") or {}
            pts = stats.get("pts_ppr")
            if pts is None:
                continue
            series.setdefault(str(row.get("player_id")), {})[wk] = float(pts)
    return series


def _pct(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int(round(q * (len(sorted_vals) - 1)))))
    return sorted_vals[idx]


def build_volatility(
    series: dict[str, dict[int, float]],
    id_to_name: dict[str, str],
    normalize,
) -> tuple[dict[str, Volatility], float]:
    """Volatility per player (keyed by normalized name) plus the pool median CV."""
    out: dict[str, Volatility] = {}
    for pid, weeks in series.items():
        vals = [v for v in weeks.values()]
        if len(vals) < MIN_GAMES:
            continue
        mean = statistics.mean(vals)
        if mean < MIN_PPG:
            continue
        name = id_to_name.get(pid)
        if not name:
            continue
        sv = sorted(vals)
        out[normalize(name)] = Volatility(
            games=len(vals),
            mean=round(mean, 2),
            stdev=round(statistics.pstdev(vals), 2),
            floor=round(_pct(sv, 0.20), 1),
            ceiling=round(_pct(sv, 0.80), 1),
            boom_rate=round(sum(1 for v in vals if v >= 1.5 * mean) / len(vals), 3),
            bust_rate=round(sum(1 for v in vals if v <= 0.5 * mean) / len(vals), 3),
        )

    cvs = [v.cv for v in out.values()]
    return out, (statistics.median(cvs) if cvs else 0.56)
