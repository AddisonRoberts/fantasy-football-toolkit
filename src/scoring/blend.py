"""Blend multiple projection sources into one stat line per player.

Every number on the board used to rest on Sleeper's projection feed alone. That feed had
already been caught publishing impossible first-down values, which is reason enough not
to trust any single source with the whole board.

ESPN is now blended in (validated first — see `sources/validate_espn.py`, 8/8 checks,
Spearman 0.942 against Sleeper). The blend is deliberately conservative:

- **Sleeper is the base.** It carries stats ESPN does not expose at all — `rush_fd`
  (which League A scores), `bonus_rec_*`, kicker distance buckets, DST detail. Dropping to
  a strict intersection would throw away scoring the leagues actually use.
- **Shared stats are averaged**; Sleeper-only stats pass through untouched.
- **Disagreement is measured, not hidden.** Where the two models diverge on a player,
  that shows on the board. A blended midpoint between 250 and 180 is not the same
  quality of estimate as one between 215 and 212, and the board should say so.

Players in only one source are kept and marked single-source rather than dropped.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Positions ESPN's stat map cannot score at all (it covers offense only). Used to
# distinguish "the models disagree" from "one model has no data here".
NO_ESPN_COVERAGE = frozenset({"K", "DEF", "DST"})

# Stats worth blending: volume and production both sources project independently.
# Deliberately excludes derived/precomputed fields (pts_ppr, adp_*) and anything only
# one source has.
BLENDABLE = frozenset({
    "pass_att", "pass_cmp", "pass_yd", "pass_td", "pass_int",
    "rush_att", "rush_yd", "rush_td",
    "rec", "rec_yd", "rec_td", "rec_tgt",
    "fum_lost",
})


@dataclass
class BlendedPlayer:
    player_id: str
    name: str
    position: str
    team: str | None
    stats: dict[str, float]
    sources: list[str] = field(default_factory=list)
    per_source_points: dict[str, float] = field(default_factory=dict)

    @property
    def single_source(self) -> bool:
        return len(self.sources) < 2

    @property
    def disagreement(self) -> float | None:
        """Absolute gap in league-scored points between sources."""
        v = list(self.per_source_points.values())
        return round(max(v) - min(v), 1) if len(v) > 1 else None

    @property
    def disagreement_pct(self) -> float | None:
        """Gap as a share of the mean — comparable across the scoring range."""
        v = list(self.per_source_points.values())
        if len(v) < 2:
            return None
        mean = sum(v) / len(v)
        return round(100 * (max(v) - min(v)) / mean, 1) if mean > 1 else None


def blend_projections(
    sleeper_rows: list[dict],
    espn_players: list,
    normalize,
    *,
    weights: dict[str, float] | None = None,
) -> tuple[list[dict], dict[str, BlendedPlayer]]:
    """Merge ESPN stat lines into Sleeper rows.

    Returns projection rows in Sleeper's shape (so the existing scoring engine consumes
    them unchanged) plus a per-player blend record carrying provenance and disagreement.
    """
    weights = weights or {"sleeper": 0.5, "espn": 0.5}
    w_sl, w_es = weights.get("sleeper", 0.5), weights.get("espn", 0.5)
    total_w = w_sl + w_es or 1.0

    espn_by_name = {}
    for p in espn_players:
        key = normalize(p.name)
        # Keep the higher-projected entry when ESPN lists a name twice.
        prev = espn_by_name.get(key)
        if prev is None or (p.applied_total or 0) > (prev.applied_total or 0):
            espn_by_name[key] = p

    out_rows: list[dict] = []
    records: dict[str, BlendedPlayer] = {}

    for row in sleeper_rows:
        stats = dict(row.get("stats") or {})
        player = row.get("player") or {}
        name = " ".join(
            x for x in (player.get("first_name"), player.get("last_name")) if x
        )
        if not name:
            out_rows.append(row)
            continue

        key = normalize(name)
        e = espn_by_name.get(key)
        sources = ["sleeper"]

        if e is not None and e.stats:
            sources.append("espn")
            for stat in BLENDABLE:
                sv, ev = stats.get(stat), e.stats.get(stat)
                if sv is None or ev is None:
                    # One-sided stats stay as they are — a missing projection is not a
                    # projection of zero.
                    continue
                stats[stat] = (sv * w_sl + ev * w_es) / total_w

        merged = dict(row)
        merged["stats"] = stats
        out_rows.append(merged)

        records[key] = BlendedPlayer(
            player_id=str(row.get("player_id")),
            name=name,
            position=(player.get("position") or "?").upper(),
            team=player.get("team"),
            stats=stats,
            sources=sources,
        )

    return out_rows, records


def score_per_source(
    sleeper_rows: list[dict],
    espn_players: list,
    rules: dict[str, float],
    records: dict[str, BlendedPlayer],
    normalize,
    corrections=None,
) -> None:
    """Score each source separately under the league's rules, to measure disagreement.

    Both are scored with the *same* league rules, so any gap is a genuine difference of
    opinion about the player rather than a scoring artifact.
    """
    for row in sleeper_rows:
        player = row.get("player") or {}
        name = " ".join(
            x for x in (player.get("first_name"), player.get("last_name")) if x
        )
        rec = records.get(normalize(name)) if name else None
        if rec is None:
            continue
        stats = row.get("stats") or {}
        if corrections is not None:
            fix = corrections.for_player(row.get("player_id"))
            if fix:
                stats = {**stats, **fix}
        rec.per_source_points["sleeper"] = round(
            sum(v * rules[k] for k, v in stats.items() if k in rules), 1
        )

    # ESPN reports no first downs at all. In a league that pays for them (League A: 0.5 per
    # rushing first down), scoring ESPN's raw line against those rules would dock it
    # points for a missing field and report that as model disagreement. Give ESPN the
    # same position-average estimate so the comparison measures opinion, not coverage.
    needs_fd = any(rules.get(k) for k in ("rush_fd", "rec_fd"))

    for p in espn_players:
        rec = records.get(normalize(p.name))
        if rec is None or not p.stats:
            continue
        stats = p.stats
        if needs_fd and corrections is not None:
            from .corrections import estimate_fd_from_stats

            stats = {**stats, **estimate_fd_from_stats(stats, p.position, corrections)}

        scored = [k for k in stats if k in rules]
        total = round(sum(stats[k] * rules[k] for k in scored), 1)

        # ESPN's stat map covers offense only — no kicking or defensive fields. Scoring
        # a kicker against kicking rules ESPN never reports yields 0, which would read
        # as total disagreement when it is really zero coverage. Record a score only
        # where the source actually has something to say.
        if not scored or (total <= 0 and p.position in NO_ESPN_COVERAGE):
            continue
        rec.per_source_points["espn"] = total
