"""Validation for ESPN projections, run before they are allowed onto a board.

Sleeper's feed publishes `rec_fd` at 123% of receptions — an impossible value that would
have silently inflated League A's rushing bonus by ~2.2x had it not been checked against
actuals. That was found by comparing projections to reality, not by reading docs.

This module applies the same scrutiny to ESPN before blending:

1. **Internal consistency** — ratios that cannot exceed their bounds (completions per
   attempt, receptions per target, yards per carry) checked against plausible ranges.
2. **Against 2025 actuals** — do projected rates resemble what actually happened?
3. **Against Sleeper** — do two independent models roughly agree on the same players?
   Systematic divergence means one of them is wrong or measuring something else.

Run: python -m sources.validate_espn
"""

from __future__ import annotations

from scoring.season import SEASON, PRIOR

import statistics
from dataclasses import dataclass


@dataclass
class Check:
    name: str
    passed: bool
    detail: str

    def render(self) -> str:
        return f"  [{'PASS' if self.passed else 'FAIL'}] {self.name}\n         {self.detail}"


def _median(xs, default=0.0):
    return statistics.median(xs) if xs else default


def _ratio(rows, num, den, *, min_den=1.0):
    out = []
    for s in rows:
        d, n = s.get(den), s.get(num)
        if d and d >= min_den and n is not None:
            out.append(n / d)
    return out


def check_internal(players) -> list[Check]:
    """Bounds that cannot be violated by any real stat line."""
    checks = []
    stats = [p.stats for p in players if p.stats]

    cmp_rate = _ratio(stats, "pass_cmp", "pass_att", min_den=50)
    if cmp_rate:
        m = _median(cmp_rate)
        over = sum(1 for r in cmp_rate if r > 1.0)
        checks.append(Check(
            "completion rate <= 1.0",
            over == 0 and 0.55 <= m <= 0.75,
            f"median {m:.1%}, {over} players above 100% (n={len(cmp_rate)})",
        ))

    catch = _ratio(stats, "rec", "rec_tgt", min_den=20)
    if catch:
        m = _median(catch)
        over = sum(1 for r in catch if r > 1.0)
        checks.append(Check(
            "catch rate <= 1.0",
            over == 0 and 0.5 <= m <= 0.9,
            f"median {m:.1%}, {over} players above 100% (n={len(catch)})",
        ))

    ypc = _ratio(stats, "rush_yd", "rush_att", min_den=50)
    if ypc:
        m = _median(ypc)
        checks.append(Check(
            "yards per carry plausible",
            3.0 <= m <= 6.0,
            f"median {m:.2f} ypc (n={len(ypc)})",
        ))

    tdr = _ratio(stats, "rush_td", "rush_att", min_den=50)
    if tdr:
        m = _median(tdr)
        checks.append(Check(
            "rush TD rate plausible",
            0.005 <= m <= 0.10,
            f"median {m:.2%} of carries (n={len(tdr)})",
        ))

    ypr = _ratio(stats, "rec_yd", "rec", min_den=20)
    if ypr:
        m = _median(ypr)
        checks.append(Check(
            "yards per reception plausible",
            6.0 <= m <= 18.0,
            f"median {m:.1f} ypr (n={len(ypr)})",
        ))
    return checks


def check_against_actuals(players, actuals_by_name, normalize) -> list[Check]:
    """Projected rates should resemble last season's realised rates."""
    proj, act = [], []
    for p in players:
        a = actuals_by_name.get(normalize(p.name))
        if not a:
            continue
        if p.stats.get("rush_att", 0) >= 80 and a.get("rush_att", 0) >= 80:
            proj.append(p.stats["rush_yd"] / p.stats["rush_att"])
            act.append(a["rush_yd"] / a["rush_att"])
    if not proj:
        return [Check("ypc vs 2025 actuals", False, "no overlapping players found")]
    pm, am = _median(proj), _median(act)
    return [Check(
        "projected ypc tracks 2025 actual ypc",
        abs(pm - am) < 1.0,
        f"projected median {pm:.2f} vs actual median {am:.2f} (n={len(proj)})",
    )]


def check_against_sleeper(players, sleeper_rows, normalize) -> list[Check]:
    """Two independent models should broadly agree on the same players."""
    sl = {}
    for row in sleeper_rows:
        pl = row.get("player") or {}
        n = normalize(f"{pl.get('first_name','')} {pl.get('last_name','')}")
        s = row.get("stats") or {}
        if s.get("pts_ppr"):
            sl[n] = s

    pairs = []
    for p in players:
        s = sl.get(normalize(p.name))
        if s and p.applied_total and p.applied_total > 20:
            pairs.append((p.applied_total, s["pts_ppr"], p.name))
    if len(pairs) < 30:
        return [Check("ESPN vs Sleeper agreement", False, f"only {len(pairs)} overlapping players")]

    ratios = [e / s for e, s, _ in pairs]
    m = _median(ratios)
    # Rank correlation matters more than absolute points, since the two use different
    # baseline scoring. Spearman via rank positions.
    e_rank = {n: i for i, (_, _, n) in enumerate(sorted(pairs, key=lambda x: -x[0]))}
    s_rank = {n: i for i, (_, _, n) in enumerate(sorted(pairs, key=lambda x: -x[1]))}
    d2 = sum((e_rank[n] - s_rank[n]) ** 2 for _, _, n in pairs)
    n = len(pairs)
    rho = 1 - (6 * d2) / (n * (n**2 - 1))

    return [
        Check(
            "ESPN/Sleeper point scale comparable",
            0.6 <= m <= 1.6,
            f"median ESPN/Sleeper total ratio {m:.2f} (n={n}) — differing baselines are fine, "
            "an extreme ratio is not",
        ),
        Check(
            "ESPN/Sleeper rank correlation",
            rho >= 0.80,
            f"Spearman rho = {rho:.3f} across {n} players. Below ~0.8 would mean the two "
            "models disagree so much that blending them averages noise.",
        ),
    ]


def run() -> int:
    from scoring.uploads import normalize_name
    from sleeper.client import SleeperClient

    from . import espn

    print("Validating ESPN projections before use\n")
    proj = espn.load()
    print(f"# {proj.citation()}\n")

    client = SleeperClient()
    actuals = {}
    for row in client.stats(PRIOR).payload:
        pl = row.get("player") or {}
        actuals[normalize_name(f"{pl.get('first_name','')} {pl.get('last_name','')}")] = (
            row.get("stats") or {}
        )
    sleeper_proj = client.projections(SEASON).payload

    checks: list[Check] = []
    print("== internal consistency ==")
    for c in check_internal(proj.players):
        checks.append(c)
        print(c.render())

    print("\n== against 2025 actuals ==")
    for c in check_against_actuals(proj.players, actuals, normalize_name):
        checks.append(c)
        print(c.render())

    print("\n== against Sleeper projections ==")
    for c in check_against_sleeper(proj.players, sleeper_proj, normalize_name):
        checks.append(c)
        print(c.render())

    failed = [c for c in checks if not c.passed]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} checks passed")
    if failed:
        print("\nDO NOT BLEND until these are understood:")
        for c in failed:
            print(f"  - {c.name}: {c.detail}")
        return 1
    print("ESPN projections are safe to blend.")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
