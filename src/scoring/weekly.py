"""Weekly projections: league-exact scoring plus the matchup the feed cannot see.

The season board answers "who is worth more over a year". Setting a lineup asks a
different question — who scores more *this* week, against *this* defense — and neither
available source answers it alone.

## Why two sources are required, measured rather than assumed

**Sleeper's weekly projections are matchup-blind.** They carry full stat lines in the
same key namespace as the season feed, so a league's scoring applies exactly (the same
dot product `scoring.engine` already does). But a player's own week-to-week variation
across weeks 1-4 has a median CV of **2.0%** — flatter even than ESPN's 4.2%, which
CLAUDE.md already records as "a season total spread across the schedule". Sleeper
projects Gibbs the same against Philadelphia as against Washington. As a start/sit
signal that is worthless.

**FantasyPros' weekly export is matchup-aware but league-agnostic.** Its `PROJ. FPTS`
is in FantasyPros' own scoring, so it cannot answer a 6-point-passing-TD league. But
its residual against the Sleeper baseline clusters by opponent exactly as football says
it should — measured on week 1, mean residual by defense:

    toughest  PHI -1.89 · SEA -1.30 · BAL -1.21 · MIN -1.08 · LAR -1.02
    softest   WAS +0.89 · ARI +0.66 · CIN +0.51 · CLE +0.12 · TEN +0.12

a 2.78-point spread across defenses, with a defense-level stdev of 0.58 against a
player-level stdev of 1.54. That is a real signal, not noise.

So: **score Sleeper's weekly stat line under the league's own rules, then scale it by
FantasyPros' opinion of the matchup.** League-exact and matchup-aware.

## The adjustment is multiplicative, and that is deliberate

`matchup = fp_proj / sleeper_ppr`, applied to the league-scored number. An additive
residual is in FantasyPros' scoring and does not transport — a +2.0 bump earned by a
passing game is worth more in a 6-point-TD league than a 4-point one. A ratio scales
with whatever the league actually pays.

The ratio also carries plain model disagreement, not only matchup, and that is left in
on purpose: it is the same information the season board's `MODELS` column exposes. It
is clamped to `MATCHUP_CLAMP` so one bad row cannot swing a lineup, and `base`,
`fp_proj` and `matchup` are all kept on the record so the adjustment is never hidden.

## Two columns in the FantasyPros export are worthless

`START/SIT` is rank, bucketed and relabelled — A+ is ranks 1-2, A is 3-9, A- is 10-12,
and so on monotonically. It carries no information the rank does not.

`MATCHUP` stars do not correlate with the projection: at QB, 1-star averages 15.0
projected points and 4-star averages 12.0. Neither is parsed here.

## A clamped ratio can be a stale export, not a matchup — and then the base wins

The export is a snapshot; Sleeper's line is pulled live. Week 4 exposed the gap: Puka
Nacua was cleared on Friday, but the export was saved Tuesday, while he was hurt, and
priced him at 8.7 against Sleeper's 19.1. The ratio came out 0.45, the clamp made it
0.60, and an 11.5-point "matchup" put the league's WR4 on the bench. Nothing about the
Eagles' defense was in that number. It was an injury that had already healed.

Falling back to the base whenever the clamp fires would be wrong in the other
direction. The same floor catches Winston and Penix at x0.07, where FantasyPros knew
they were not starting and Sleeper had not caught up. What separates the two cases is
**freshness**: whether the player's news is newer than the export. If it is, the export
is stale on him and Sleeper's live line is the better number, so `matchup` is set back to 1.0
and `stale_export` says why. The exception is a player who carries an injury designation
*now*. A discount on him still prices something real, so it stays clamped and is labelled
as availability rather than matchup.

**Only the floor.** The first version applied it to both ends of the clamp. In week 4
it then stripped the matchup from 25 players, 16 of them *above* the ceiling: fringe
players such as Mumpfield (x3.4) whom FantasyPros rated well above Sleeper. A
ratio above the ceiling is not a discount, so no cause can have cleared, and Sleeper
touches `news_updated` so often that "news since Tuesday" proves nothing on its own. Those stay
clamped, as before.

Measured across weeks 2-4 (League B scoring), 33-52 ratios clamp per week. In week 4 the
rule fires on 9, all at the floor: Puka is the only one projecting above 8 points, then
Isaiah Davis, whose role grew when Breece Hall was ruled Out after the export, then
seven backups under 5 points. It does not fire on Jauan Jennings or Kendre Miller, whose
news predates the export, or on Nico Collins or Mike Evans, who are still Questionable.
"""

from __future__ import annotations

from scoring.season import SEASON, PRIOR

import csv
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .engine import score_projections
from .uploads import normalize_name

WEEKLY_DIR = Path("Weekly Rankings")

# A ratio this far from 1.0 is a parsing or identity problem, not a matchup. Clamping
# keeps one bad row from deciding a lineup.
MATCHUP_CLAMP = (0.60, 1.40)

# The matchup ratio is RECORDED on every player but no longer APPLIED to lineups.
#
# CLAUDE.md set the test in advance: if the adjustment had not beaten the matchup-blind
# base by week 6, drop it. Through week 5 it never did, in either league, in any week:
# League B 5.96 vs 5.91 mean absolute error (713 player-weeks), League A 6.54 vs 6.49 (693).
# The residual clustering by defense measured in the INPUTS was real, but it did not
# make the numbers closer to what happened.
#
# `calibrate` still asks for it (apply_matchup=True), so if a better matchup source turns
# up, the comparison is one flag away rather than a rebuild.
APPLY_MATCHUP = False


def is_stale_export(raw: float, status: str, news_ms: int | float | None,
                    exported_at: float | None) -> bool:
    """True when a clamped ratio reflects an export older than the player's news.

    `raw` is the unclamped `fp_proj / sleeper_ppr`; `news_ms` is Sleeper's
    `news_updated` (epoch milliseconds); `exported_at` is the export file's save time
    (epoch seconds). Inside the clamp a ratio is a matchup opinion and is never
    second-guessed here. See the module docstring for the measurement.
    """
    lo, _hi = MATCHUP_CLAMP
    if raw >= lo or not news_ms or not exported_at:
        return False          # only a DISCOUNT can have a cause that has since cleared
    if news_ms / 1000 <= exported_at:
        return False          # FantasyPros had the news; its discount stands
    if status:
        return False          # still designated: the discount prices availability
    return True

# FantasyPros and Sleeper disagree on three team codes. Everything else matches.
TEAM_ALIAS = {"JAC": "JAX", "WSH": "WAS", "LA": "LAR"}

POS_FILES = ("QB", "RB", "WR", "TE", "K", "DST", "FLX")

# A weekly export names BOTH the week and the position:
# `FantasyPros_2026_Week_2_WR_Rankings.csv`.
#
# Matching the position alone is not enough and nearly cost a week of lineups. The
# rest-of-season export ships one file per position too —
# `FantasyPros_2026_Ros_WR_Rankings.csv` — which matches `_WR_` perfectly, carries its
# own `PROJ. FPTS` column, and puts a SEASON total in it: Gibbs reads 379.1 there and
# 20.5 in the weekly file. Loaded as weekly, 130 players who appear only in the deeper
# ROS lists would have carried a season total as their week-2 projection, every one of
# them pinned to the top of MATCHUP_CLAMP and inflated 40%.
#
# The week number is the only thing that separates them, so it is required.
def weekly_file_re(week: int) -> "re.Pattern[str]":
    return re.compile(rf"_Week_{week}_(QB|RB|WR|TE|K|DST|FLX)_", re.I)

# Other FantasyPros exports land in the same folder and are NOT weekly rankings —
# rest-of-season lists come as `FantasyPros_2026_Ros_ALL_Rankings.csv`, with the
# position inside a `POS` column ("RB1") instead of the filename. Skipping them is
# correct; crashing on them is not, and a bare `.group(1)` on a failed match took the
# whole weekly board down with an AttributeError the moment one was dropped in.
#
# Anything else unrecognised still RAISES, per the rule in CLAUDE.md: a silently
# ignored export looks identical to "no export present".
OTHER_EXPORT = re.compile(r"_(ROS|ALL|DYNASTY|ROOKIE|BEST)[_.]", re.I)


def _team(code: str | None) -> str:
    c = (code or "").strip().upper()
    return TEAM_ALIAS.get(c, c)


@dataclass
class WeeklyRank:
    """One row of a FantasyPros weekly export."""

    rank: int
    name: str
    position: str
    team: str
    opponent: str
    proj_fpts: float | None
    exported_at: float | None = None   # export file's mtime, epoch seconds


@dataclass
class WeeklyPlayer:
    """A player's outlook for one week, under one league's scoring."""

    player_id: str
    name: str
    position: str
    team: str
    opponent: str = ""
    base: float = 0.0          # league-exact, matchup-blind
    proj: float = 0.0          # base * matchup
    matchup: float = 1.0       # FantasyPros' view of the week, as a ratio
    ecr: int | None = None     # FantasyPros weekly positional rank
    fp_proj: float | None = None
    status: str = ""           # injury designation from the player record
    stale_export: bool = False  # export predates his news; base used, not the ratio
    matchup_proj: float = 0.0   # base * matchup, kept even when not applied
    locked: bool = False        # his game kicked off; set by lineup.optimize(pins=)
    reasons: list[str] = field(default_factory=list)

    @property
    def adjusted(self) -> float:
        """Points gained or lost to the matchup adjustment."""
        return self.proj - self.base


def live_status(row: dict, meta: dict) -> str:
    """Injury designation, preferring the fresh projections row over the daily dump."""
    player = row.get("player") or {}
    st = player.get("injury_status") if "injury_status" in player else meta.get("injury_status")
    return (st or "").strip()


def _day(epoch_s: float) -> str:
    return datetime.fromtimestamp(epoch_s).strftime("%a %m-%d %H:%M")


def week_dir(week: int, directory: Path | str = WEEKLY_DIR) -> Path:
    return Path(directory) / f"Week {week}"


def load_weekly_ranks(week: int, directory: Path | str = WEEKLY_DIR
                      ) -> dict[str, WeeklyRank]:
    """Load every position file for a week, keyed by normalized name.

    Defenses are keyed by team code instead — FantasyPros writes "Jacksonville Jaguars"
    where Sleeper's defense rows carry no name at all, only the team.

    A missing directory raises: a silently empty ranking set looks identical to "no
    matchup data available" and would quietly turn every adjustment into 1.0.
    """
    d = week_dir(week, directory)
    if not d.exists():
        raise FileNotFoundError(
            f"{d}/ not found. Export the FantasyPros weekly rankings for week {week} "
            f"(one file per position) into that folder."
        )
    files = sorted(d.glob("*.csv"))
    if not files:
        raise FileNotFoundError(f"No .csv exports in {d}/.")

    out: dict[str, WeeklyRank] = {}
    skipped: list[str] = []
    want = weekly_file_re(week)
    for path in files:
        # FLX duplicates players already in the position files; skip it so a player is
        # not loaded twice with a different rank.
        if re.search(r"_FLX_", path.name, re.I):
            continue
        if not want.search(path.name):
            if OTHER_EXPORT.search(path.name) or re.search(r"_Week_\d+_", path.name, re.I):
                skipped.append(path.name)     # a different export, handled elsewhere
                continue
            raise ValueError(
                f"{path.name} is in {d}/ but carries no position in its filename, and "
                f"does not look like a rest-of-season/dynasty/rookie export either. "
                f"Weekly files are named like FantasyPros_2026_Week_{week}_WR_Rankings.csv "
                f"— the WEEK NUMBER is required, not just the position. "
                f"Rename it or move it out, rather than have it silently ignored."
            )
        # The save time is the only timestamp an export carries. It is when the file
        # was downloaded, which is what matters: FantasyPros' view as of that moment.
        saved = path.stat().st_mtime
        with path.open(newline="", encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                row = {(k or "").strip().strip('"'): v for k, v in row.items()}
                name = (row.get("PLAYER NAME") or "").strip()
                if not name:
                    continue
                try:
                    rank = int(re.sub(r"[^\d]", "", row.get("RK") or "") or 0)
                except ValueError:
                    continue
                raw = (row.get("PROJ. FPTS") or "").strip()
                try:
                    proj = float(raw) if raw else None
                except ValueError:
                    proj = None
                team = _team(row.get("TEAM"))
                pos = "DEF" if re.search(r"_DST_", path.name, re.I) else \
                    re.search(r"_(QB|RB|WR|TE|K)_", path.name, re.I).group(1).upper()
                key = team if pos == "DEF" else normalize_name(name)
                if not key:
                    continue
                out[key] = WeeklyRank(rank=rank, name=name, position=pos, team=team,
                                      opponent=(row.get("OPP") or "").strip(),
                                      proj_fpts=proj, exported_at=saved)
    return out


def weekly_board(client, league_slug: str, week: int, rules: dict[str, float], *,
                 season: int = SEASON, ttl: int | None = None,
                 directory: Path | str = WEEKLY_DIR,
                 apply_matchup: bool | None = None) -> tuple[list[WeeklyPlayer], dict]:
    """Every projectable player for one week, league-scored and matchup-adjusted.

    Returns `(players, report)`. `report` records what could not be matched, because a
    player silently missing from a lineup decision is the failure mode that matters.
    """
    apply = APPLY_MATCHUP if apply_matchup is None else apply_matchup
    entry = client.projections(season=season, week=week,
                               positions=["QB", "RB", "WR", "TE", "K", "DEF"], ttl=ttl)
    meta = client.players(ttl=ttl).payload or {}
    # With the matchup off the export only fills the display column, so a missing week
    # is reported rather than fatal. When it is applied, missing still raises.
    fp_missing = ""
    try:
        ranks = load_weekly_ranks(week, directory)
    except FileNotFoundError as e:
        if apply:
            raise
        ranks, fp_missing = {}, str(e)

    # Sleeper's weekly defense rows carry no player name — the id IS the team code — so
    # give them one before scoring, or they rank as bare ids.
    rows = []
    for r in entry.payload:
        pid = str(r.get("player_id"))
        m = meta.get(pid) or {}
        pos = (m.get("position") or "").upper()
        player = dict(r.get("player") or {})
        if pos == "DEF" and not player.get("last_name"):
            player["first_name"] = ""
            player["last_name"] = f"{_team(m.get('team') or pid)} DEF"
        player.setdefault("position", pos)
        player.setdefault("team", m.get("team"))
        rows.append({**r, "player": player})

    board = score_projections(league_slug, rules, rows)

    unmatched: list[str] = []
    out: list[WeeklyPlayer] = []
    by_pid = {str(r.get("player_id")): r for r in rows}
    for sp in board.players:
        m = meta.get(sp.player_id) or {}
        pos = (sp.position or "").upper()
        team = _team(sp.team or m.get("team"))
        key = team if pos == "DEF" else normalize_name(sp.name)
        wr = ranks.get(key)
        row = by_pid.get(sp.player_id) or {}

        wp = WeeklyPlayer(
            player_id=sp.player_id,
            name=(f"{team} DEF" if pos == "DEF" else sp.name),
            position=pos, team=team,
            opponent=_team(row.get("opponent")),
            base=round(sp.points, 2),
            proj=round(sp.points, 2),
            # Injury status from the projections row, NOT the player dump. The dump is
            # cached a day (Sleeper asks for at most one pull per day), so on a Saturday
            # it still carried Friday's statuses: A.J. Brown read [IR] on every board
            # hours after he was upgraded to Questionable. The projections row embeds
            # the same player record and is fetched fresh each run.
            status=live_status(row, m),
        )
        ppr = (sp.stats or {}).get("pts_ppr")
        if wr is not None:
            wp.ecr = wr.rank
            wp.fp_proj = wr.proj_fpts
            if not wp.opponent:
                wp.opponent = wr.opponent
            if wr.proj_fpts and ppr and ppr > 1.0:
                raw = wr.proj_fpts / ppr
                lo, hi = MATCHUP_CLAMP
                if is_stale_export(raw, wp.status, m.get("news_updated"),
                                   wr.exported_at):
                    wp.stale_export = True
                    wp.reasons.append(
                        f"FantasyPros export ({_day(wr.exported_at)}) predates news on "
                        f"him ({_day(m['news_updated'] / 1000)}) and priced him at "
                        f"x{raw:.2f} — read as stale, not a matchup; base used")
                else:
                    wp.matchup = round(min(hi, max(lo, raw)), 3)
                    if raw < lo and wp.status:
                        wp.reasons.append(
                            f"matchup ratio {raw:.2f} clamped — FantasyPros is pricing "
                            f"his {wp.status} designation, not the opponent")
                    elif raw < lo or raw > hi:
                        wp.reasons.append(f"matchup ratio {raw:.2f} clamped")
                wp.matchup_proj = round(sp.points * wp.matchup, 2)
                wp.proj = wp.matchup_proj if apply else round(sp.points, 2)
            else:
                wp.reasons.append("no FantasyPros projection — matchup not applied")
        else:
            if sp.points > 1.0:
                unmatched.append(f"{sp.name} ({pos})")
            wp.reasons.append("not in weekly rankings — matchup not applied")
        out.append(wp)

    out.sort(key=lambda p: -p.proj)
    report = {
        "week": week,
        "fetched_at": getattr(entry, "fetched_at", None),
        "scored": len(out),
        "with_matchup": sum(1 for p in out if p.matchup != 1.0),
        "matchup_applied": apply,
        "fp_missing": fp_missing,
        "stale_export": [p.player_id for p in out if p.stale_export],
        "unmatched": unmatched[:40],
        "unmatched_total": len(unmatched),
        "unscored_rules": board.unscored_rules,
    }
    return out, report
