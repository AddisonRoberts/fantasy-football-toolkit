"""Corrections for projection fields that are demonstrably wrong.

## The `*_fd` problem

Sleeper's **projection** feed carries `rush_fd`, `rec_fd`, and `pass_fd`, and League A pays
0.5 per rushing first down — so these look like exactly what we need. They are not usable
as published.

Measured 2026-08-04, comparing the 2026 projections against 2025 actuals from Sleeper's
own stats endpoint:

| ratio | 2025 actual (median) | 2026 projected (median) |
|---|---|---|
| `rush_fd / rush_att` | 19.8% | 43.0% |
| `rec_fd / rec`       | 27.4% | **123.2%** |

A receiving first-down rate above 100% is impossible — a reception cannot produce more
than one first down. Whatever the projected `*_fd` fields represent, it is not a count of
first downs on the same basis as the actuals, and scoring them directly inflates League A's
rushing bonus by roughly 2.2x.

## What this module does instead

Estimates first downs from projected volume using each player's **own 2025 conversion
rate**, shrunk toward the position mean so that small samples and rookies don't produce
wild rates:

    rate = (player_fd + K * league_rate) / (player_attempts + K)
    estimated_fd = rate * projected_attempts

K is a prior weight in "attempts" — with K=60, a player needs ~60 carries of history
before his own rate outweighs the league baseline.

**These are estimates, not projections.** They are tagged as such and surfaced in output,
per CLAUDE.md Rule 6: never present a modeled number in the register of a projected one.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Prior weight in attempts. Higher = more regression toward the league rate.
RUSH_PRIOR = 60.0
REC_PRIOR = 30.0

# Fallback league rates, measured from 2025 actuals. Recomputed live when possible.
FALLBACK_RUSH_FD_RATE = 0.198
FALLBACK_REC_FD_RATE = 0.274

CORRECTED_FIELDS = ("rush_fd", "rec_fd")


@dataclass
class CorrectionSet:
    """Per-player corrected stat values, keyed by Sleeper player_id."""

    values: dict[str, dict[str, float]] = field(default_factory=dict)
    rush_rate: float = FALLBACK_RUSH_FD_RATE
    rec_rate: float = FALLBACK_REC_FD_RATE
    players_with_history: int = 0
    rush_rate_by_pos: dict[str, float] = field(default_factory=dict)
    rec_rate_by_pos: dict[str, float] = field(default_factory=dict)
    note: str = ""

    def for_player(self, player_id: str) -> dict[str, float]:
        return self.values.get(str(player_id), {})

    def describe(self) -> str:
        rates = ", ".join(
            f"{p} {r:.0%}" for p, r in sorted(self.rush_rate_by_pos.items()) if p in ("QB", "RB", "WR")
        )
        return (
            "first downs are ESTIMATED, not projected — the feed's *_fd fields are "
            "unusable (rec_fd projects at 123% of receptions, which is impossible). "
            f"Method: each player's 2025 conversion rate shrunk toward his position's "
            f"mean [rush: {rates}]; {self.players_with_history} players have history."
        )


def _median(xs: list[float], default: float) -> float:
    if not xs:
        return default
    xs = sorted(xs)
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def build_corrections(
    projections: list[dict], actuals: list[dict]
) -> CorrectionSet:
    """Estimate first downs for every projected player from 2025 conversion rates."""
    hist: dict[str, dict[str, float]] = {}
    # Rates are position-specific: a RB converts ~27% of catches to first downs (short,
    # behind the sticks) while a WR converts ~50%. One blended rate would badly
    # misestimate both.
    rush_rates: dict[str, list[float]] = {}
    rec_rates: dict[str, list[float]] = {}

    for row in actuals:
        s = row.get("stats") or {}
        pid = str(row.get("player_id"))
        pos = ((row.get("player") or {}).get("position") or "?").upper()
        att, rfd = s.get("rush_att", 0), s.get("rush_fd")
        rec, cfd = s.get("rec", 0), s.get("rec_fd")
        entry: dict[str, float] = {}
        if att and rfd is not None:
            entry["rush_att"], entry["rush_fd"] = att, rfd
            if att >= 100:
                rush_rates.setdefault(pos, []).append(rfd / att)
        if rec and cfd is not None:
            entry["rec"], entry["rec_fd"] = rec, cfd
            if rec >= 30:
                rec_rates.setdefault(pos, []).append(cfd / rec)
        if entry:
            hist[pid] = entry

    all_rush = [r for v in rush_rates.values() for r in v]
    all_rec = [r for v in rec_rates.values() for r in v]
    league_rush = _median(all_rush, FALLBACK_RUSH_FD_RATE)
    league_rec = _median(all_rec, FALLBACK_REC_FD_RATE)
    rush_by_pos = {p: _median(v, league_rush) for p, v in rush_rates.items()}
    rec_by_pos = {p: _median(v, league_rec) for p, v in rec_rates.items()}

    values: dict[str, dict[str, float]] = {}
    with_history = 0

    for row in projections:
        s = row.get("stats") or {}
        pid = str(row.get("player_id"))
        pos = ((row.get("player") or {}).get("position") or "?").upper()
        h = hist.get(pid, {})
        out: dict[str, float] = {}

        proj_att = s.get("rush_att")
        if proj_att:
            prior = rush_by_pos.get(pos, league_rush)
            rate = (h.get("rush_fd", 0.0) + RUSH_PRIOR * prior) / (
                h.get("rush_att", 0.0) + RUSH_PRIOR
            )
            out["rush_fd"] = round(rate * proj_att, 2)

        proj_rec = s.get("rec")
        if proj_rec:
            prior = rec_by_pos.get(pos, league_rec)
            rate = (h.get("rec_fd", 0.0) + REC_PRIOR * prior) / (
                h.get("rec", 0.0) + REC_PRIOR
            )
            out["rec_fd"] = round(rate * proj_rec, 2)

        if out:
            values[pid] = out
            if h:
                with_history += 1

    return CorrectionSet(
        values=values,
        rush_rate=league_rush,
        rec_rate=league_rec,
        players_with_history=with_history,
        rush_rate_by_pos=rush_by_pos,
        rec_rate_by_pos=rec_by_pos,
    )


def estimate_fd_from_stats(
    stats: dict[str, float], position: str, corr: CorrectionSet
) -> dict[str, float]:
    """First-down estimates for a stat line with no player history to key on.

    Needed for sources that don't expose first downs at all — ESPN reports carries and
    receptions but no `rush_fd`. Without this, comparing an ESPN score to a Sleeper
    score in a league that pays for first downs (League A) would measure ESPN's missing
    field rather than any real disagreement between the two models.

    Uses the position's league-average conversion rate, with no per-player adjustment,
    since the point here is a like-for-like comparison rather than a best estimate.
    """
    pos = (position or "?").upper()
    out: dict[str, float] = {}
    att = stats.get("rush_att")
    if att:
        out["rush_fd"] = round(corr.rush_rate_by_pos.get(pos, corr.rush_rate) * att, 2)
    rec = stats.get("rec")
    if rec:
        out["rec_fd"] = round(corr.rec_rate_by_pos.get(pos, corr.rec_rate) * rec, 2)
    return out


def apply_corrections(stats: dict[str, float], corrections: dict[str, float]) -> dict[str, float]:
    """Overlay corrected values onto a projected stat line."""
    if not corrections:
        return stats
    merged = dict(stats)
    merged.update(corrections)
    return merged
