"""Per-league custom scoring applied to projections.

The whole premise of this project is Rule 3 in CLAUDE.md: consensus rankings are
league-agnostic and must be re-weighted against each league's actual scoring. This
module is that re-weighting.

It works because Sleeper's projection feed reports stats in the **same key namespace**
as Sleeper's league `scoring_settings` — `rush_fd`, `pass_int`, `rec_yd`, and so on.
So a league's projected points are a plain dot product:

    points = sum(projected_stat[k] * league_rule[k] for k in shared_keys)

Verified 2026-08-04: recomputing standard PPR this way reproduces Sleeper's own
`pts_ppr` to the cent (delta 0.00) across sampled players.

**Coverage is not total.** Some real scoring rules have no matching projection stat —
notably League C's yards-allowed DST tiers and the finer kicker distance buckets.
Those are reported as `unscored_rules`, never silently treated as zero. A projection
that ignores a rule is worse than no projection if you don't know it ignored it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

SCORING_DIR = Path("leagues/scoring")
OVERRIDE_DIR = SCORING_DIR / "overrides"

# Stat keys that are metadata, not scoring inputs. Excluded from coverage reporting
# so ADP noise doesn't look like a scoring gap.
NON_SCORING = {"gp", "cmp_pct"}


@dataclass
class ScoredPlayer:
    player_id: str
    name: str
    position: str
    team: str | None
    points: float
    stats: dict[str, float]
    rank: int = 0
    pos_rank: int = 0

    def contribution(self, rules: dict[str, float], key: str) -> float:
        """Points this player gets from one stat — for explaining a divergence."""
        return round(self.stats.get(key, 0.0) * rules.get(key, 0.0), 2)


@dataclass
class ScoredBoard:
    league: str
    players: list[ScoredPlayer]
    rules: dict[str, float]
    unscored_rules: list[str] = field(default_factory=list)
    unused_stats: list[str] = field(default_factory=list)

    def by_position(self, position: str) -> list[ScoredPlayer]:
        return [p for p in self.players if p.position == position.upper()]

    def find(self, name_fragment: str) -> list[ScoredPlayer]:
        f = name_fragment.lower()
        return [p for p in self.players if f in p.name.lower()]


def load_overrides(league_slug: str) -> tuple[dict[str, float], dict]:
    """Scoring the league has agreed but the platform has not applied yet.

    A commissioner can announce a rule change weeks before updating Sleeper. Until they
    do, the platform's `scoring_settings` is stale and every board built from it is
    quietly wrong. Overrides let the known-correct value win — but they are a claim that
    contradicts the authoritative source, so callers must surface them, never apply them
    silently. Returns (values, metadata).
    """
    path = OVERRIDE_DIR / f"{league_slug}.json"
    if not path.exists():
        return {}, {}
    raw = json.loads(path.read_text())
    values = {
        k: float(v) for k, v in raw.items()
        if not k.startswith("_") and isinstance(v, (int, float))
    }
    return values, raw.get("_meta", {})


def load_rules(league_slug: str, sleeper_league_payload: dict | None = None) -> dict[str, float]:
    """League scoring rules, keyed in Sleeper's stat namespace.

    Sleeper leagues use their own live `scoring_settings`. Non-Sleeper leagues (ESPN)
    read from `leagues/scoring/<slug>.json`, hand-translated from the league file.
    Both then have `leagues/scoring/overrides/<slug>.json` applied on top.
    """
    overrides, _ = load_overrides(league_slug)
    if sleeper_league_payload is not None:
        rules = {k: float(v) for k, v in sleeper_league_payload["scoring_settings"].items()}
        rules.update(overrides)
        return rules

    path = SCORING_DIR / f"{league_slug}.json"
    if not path.exists():
        # Leagues added through the web UI keep their hand-entered scoring in a writable
        # location. Curated files win, so a repo ruleset can never be shadowed.
        from pathlib import Path as _P
        user = _P(".cache/user_scoring") / f"{league_slug}.json"
        if user.exists():
            path = user
        else:
            raise FileNotFoundError(
                f"No scoring rules for {league_slug!r}. Sleeper leagues read live "
                f"settings; others need {path} or {user}."
            )
    raw = json.loads(path.read_text())
    rules = {
        k: float(v)
        for k, v in raw.items()
        if not k.startswith("_") and isinstance(v, (int, float))
    }
    rules.update(overrides)
    return rules


def score_projections(
    league_slug: str,
    rules: dict[str, float],
    projections: Iterable[dict[str, Any]],
    *,
    min_points: float = 0.0,
    corrections=None,
) -> ScoredBoard:
    """Apply a league's rules to Sleeper projection rows.

    `corrections` is an optional :class:`~scoring.corrections.CorrectionSet` replacing
    projection fields known to be wrong — currently the `*_fd` first-down fields, which
    the feed publishes at impossible rates. Pass it whenever a league scores first downs
    (League A does); the estimate is far closer than the raw field.
    """
    scored: list[ScoredPlayer] = []
    stats_seen: set[str] = set()

    for row in projections:
        stats = row.get("stats") or {}
        player = row.get("player") or {}
        if corrections is not None:
            fix = corrections.for_player(row.get("player_id"))
            if fix:
                stats = {**stats, **fix}
        # ADP-only rows carry no real projection; skip them rather than rank them at 0.
        if not any(k in stats for k in ("pts_ppr", "pts_std", "pts_half_ppr")):
            continue
        stats_seen.update(k for k in stats if not k.startswith("adp_"))

        pts = sum(v * rules[k] for k, v in stats.items() if k in rules)
        if pts < min_points:
            continue

        name = " ".join(
            x for x in (player.get("first_name"), player.get("last_name")) if x
        ) or str(row.get("player_id"))
        scored.append(
            ScoredPlayer(
                player_id=str(row.get("player_id")),
                name=name,
                position=(player.get("position") or "?").upper(),
                team=player.get("team"),
                points=round(pts, 2),
                # Keep adp_* here — VOR prices players against the market. They are
                # excluded from `stats_seen` above so they never look like scoring gaps.
                stats=dict(stats),
            )
        )

    scored.sort(key=lambda p: -p.points)
    pos_counts: dict[str, int] = {}
    for i, p in enumerate(scored, 1):
        p.rank = i
        pos_counts[p.position] = pos_counts.get(p.position, 0) + 1
        p.pos_rank = pos_counts[p.position]

    # Rules with no matching projection stat — reported, never silently zeroed.
    unscored = sorted(k for k, v in rules.items() if v and k not in stats_seen)
    unused = sorted(stats_seen - set(rules) - NON_SCORING)
    return ScoredBoard(league_slug, scored, rules, unscored, unused)


def compare(a: ScoredBoard, b: ScoredBoard, *, position: str | None = None, top: int = 15):
    """Players whose ranking moves most between two leagues.

    Returns (name, position, a_points, b_points, a_rank, b_rank, delta_rank),
    sorted by absolute rank movement. This is the output that answers "does the
    re-weighting change the answer?" — CLAUDE.md Rule 3.
    """
    ra = {p.name: p for p in a.players}
    rb = {p.name: p for p in b.players}
    rows = []
    for name in ra.keys() & rb.keys():
        pa, pb = ra[name], rb[name]
        if position and pa.position != position.upper():
            continue
        rows.append((name, pa.position, pa.points, pb.points, pa.rank, pb.rank, pb.rank - pa.rank))
    rows.sort(key=lambda r: -abs(r[6]))
    return rows[:top]
