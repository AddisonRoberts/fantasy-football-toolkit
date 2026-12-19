"""Rest-of-season consensus — the one ranking horizon that matches a trade.

Weekly ECR answers "who do I start on Sunday". Season VOR answers "who was worth more
in August". **Neither is the question a trade asks**, which is who is worth more from
today to the end of the year — and that is exactly what FantasyPros' rest-of-season
export is.

It is a genuinely independent opinion here, unlike the weekly rank. `weekly.py` scales
every projection by `fp_proj / sleeper_ppr` from the weekly export, so weekly rank and
weekly projection are entangled by construction. Nothing in this project feeds the ROS
list, and the ROS list feeds nothing — so when it disagrees with a season VOR built
from Sleeper's projection feed, that disagreement is real information.

Two columns nothing else here supplies:

- **`SOS SEASON`** and **`SOS PLAYOFFS`**, as star ratings. The playoff one matters in a
  way a season-long number cannot: League B is winner-take-all and League C
  runs two-week playoff matchups, so a player with a brutal weeks 15-17 schedule is
  worth materially less in both than his season line says.
- **`ECR VS. ADP`** — how far consensus has moved a player since draft season. A large
  positive number is the market having *already* corrected; it is a warning that you are
  buying after the news, not before it.

The file is `FantasyPros_2026_Ros_ALL_Rankings.csv`, dropped in the same
`Weekly Rankings/Week N/` folder as the weekly exports. `POS` carries the position and
its rank together ("RB1", "WR12"), which is why this cannot use the weekly loader.
"""

from __future__ import annotations

import csv
import datetime
import re
from dataclasses import dataclass
from pathlib import Path

ROS_FILE = re.compile(r"_ROS_.*Rankings\.csv$", re.I)
ROS_POS_FILE = re.compile(r"_ROS_(QB|RB|WR|TE|K|DST)_", re.I)
POS_RANK = re.compile(r"^(?P<pos>[A-Z/]+?)(?P<rank>\d+)$")
STARS = re.compile(r"^(\d+)\s*out of\s*(\d+)", re.I)


@dataclass
class RosRank:
    """One player's rest-of-season consensus line."""

    rank: int                 # overall, across all positions
    name: str
    team: str
    position: str
    pos_rank: int | None
    sos_season: int | None    # 1-5 stars; 5 is the easiest schedule
    sos_playoffs: int | None  # 1-5 stars, weeks 15-17
    ecr_vs_adp: int | None    # positive = consensus has moved him UP since the draft
    # Rest-of-season projected points, in FantasyPros' own scoring — present only in the
    # per-position exports, not the combined ALL file. League-agnostic, so it is a second
    # opinion on rest-of-season value and never a substitute for this project's own
    # league-scored numbers.
    proj_fpts: float | None = None
    # Which week's folder this came from — a fallback to an older week is reported,
    # never silent.
    from_week: int | None = None


def _stars(raw: str) -> int | None:
    m = STARS.match((raw or "").strip())
    return int(m.group(1)) if m else None


def _scan(week: int, directory=None) -> list[Path]:
    """Every ROS export for a week, searched RECURSIVELY.

    The user filed one as `Week 3/Rest of Season Rankings/...csv`, which a flat
    `iterdir()` missed entirely — the loader returned zero rows and every board that
    wanted a rest-of-season opinion silently had none. Subfolders are a perfectly
    reasonable way to organise a download folder, so the loader accommodates them.

    `load_weekly_ranks` deliberately does NOT recurse, and must not start: a nested
    rest-of-season file matching `_WR_` would be read as week-N weekly ranks and put
    season totals into a weekly projection. Recursion is safe here and dangerous there.
    """
    from .weekly import WEEKLY_DIR, week_dir
    d = week_dir(week, directory or WEEKLY_DIR)
    if not d.exists():
        return []
    return sorted(f for f in d.rglob("*.csv") if ROS_FILE.search(f.name))


def find(week: int, directory=None) -> Path | None:
    hits = _scan(week, directory)
    return hits[-1] if hits else None


def load(week: int, directory=None) -> tuple[dict[str, RosRank], float | None]:
    """Rest-of-season ranks keyed by normalized name. Returns (ranks, age_days).

    Returns an empty dict when no export is present — unlike the weekly loader, which
    raises. A missing ROS list removes an opinion; a missing weekly list would silently
    turn every matchup adjustment into 1.0, which is a different kind of failure.
    """
    from .uploads import normalize_name

    # A rest-of-season list is not week-specific — it is the same opinion until it is
    # re-exported — so when this week has none, fall back to the most recent week that
    # does and let the caller report the age. Silently having no ROS opinion is worse
    # than having last week's and saying so.
    found = _scan(week, directory)
    from_week = week
    if not found:
        for back in range(week - 1, 0, -1):
            found = _scan(back, directory)
            if found:
                from_week = back
                break
    if not found:
        return {}, None
    # Per-position files first: they carry `PROJ. FPTS`, which the combined ALL export
    # does not. The ALL file then fills in anyone the position files missed, and supplies
    # the cross-positional overall rank.
    paths = [f for f in found if ROS_POS_FILE.search(f.name)]
    paths += [f for f in found if not ROS_POS_FILE.search(f.name)]

    out: dict[str, RosRank] = {}
    for path in paths:
      pos_hint = (m.group(1).upper() if (m := ROS_POS_FILE.search(path.name)) else None)
      with path.open(newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            row = {(k or "").strip().strip('"'): v for k, v in row.items()}
            name = (row.get("PLAYER NAME") or "").strip()
            if not name:
                continue
            try:
                rank = int(re.sub(r"[^\d]", "", row.get("RK") or ""))
            except ValueError:
                continue
            pos_raw = (row.get("POS") or "").strip().upper()
            pm = POS_RANK.match(pos_raw)
            pos = pm.group("pos") if pm else (pos_hint or pos_raw)
            pos_rank = int(pm.group("rank")) if pm else (rank if pos_hint else None)
            try:
                adp = int(str(row.get("ECR VS. ADP") or "").replace("+", "").strip())
            except ValueError:
                adp = None
            try:
                proj = float(str(row.get("PROJ. FPTS") or "").strip())
            except ValueError:
                proj = None
            key = normalize_name(name)
            prev = out.get(key)
            rec = RosRank(
                rank=rank, name=name, team=(row.get("TEAM") or "").strip().upper(),
                position=("DEF" if pos in {"DST", "D/ST"} else pos),
                pos_rank=pos_rank,
                sos_season=_stars(row.get("SOS SEASON", "")),
                sos_playoffs=_stars(row.get("SOS PLAYOFFS", "")),
                ecr_vs_adp=adp, proj_fpts=proj,
            )
            if prev is None:
                out[key] = rec
            else:
                # These exports do not all carry the same columns — the combined ALL file
                # has no `PROJ. FPTS`, and the FLX file has no `ECR VS. ADP`. So merge by
                # filling whatever is still missing, rather than naming fields one at a
                # time: an earlier version backfilled only `proj_fpts` and every player
                # first seen in the FLX file kept a null vs-ADP forever.
                for field in ("proj_fpts", "ecr_vs_adp", "sos_season", "sos_playoffs",
                              "team"):
                    if getattr(prev, field) is None:
                        setattr(prev, field, getattr(rec, field))
                # Only the ALL file ranks across positions; only a position file knows
                # the positional rank when POS is absent.
                if pos_hint is None:
                    prev.rank = rank
                    if pm:
                        prev.position, prev.pos_rank = rec.position, rec.pos_rank
    age = min((datetime.datetime.now().timestamp() - p.stat().st_mtime) / 86400
              for p in paths)
    for rec in out.values():
        rec.from_week = from_week
    return out, age
