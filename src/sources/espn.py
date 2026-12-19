"""ESPN fantasy projections — the second projection source.

ESPN's fantasy read API is undocumented but public: no key, no cookies, as long as you
only read the public `leaguedefaults` data rather than a private league.

    GET https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/{season}
        /segments/0/leaguedefaults/3?view=kona_player_info

Player selection, paging, and sorting go in an `X-Fantasy-Filter` **header** as JSON,
not in the query string.

## Why this source

Everything on the draft board previously rested on Sleeper's projection feed alone —
a single point of failure that had already been caught publishing impossible first-down
values. ESPN provides an independent second opinion, and where two models disagree is
itself signal worth surfacing.

ESPN also carries **per-week projections** (`statSplitTypeId=1`, one row per
`scoringPeriodId`), which Sleeper does not. That opens up playoff-week analysis —
directly relevant to League B's winner-take-all payout and League C's two-week
playoff matchups.

## Stat IDs

ESPN reports stats under opaque numeric IDs. The mapping below was **derived
empirically**, not copied from a community table: ESPN's 2025 *actuals* were matched
against Sleeper's 2025 actuals for the same players, and each ID assigned the Sleeper
key it agreed with. Every mapping below held at **100% exact agreement** across
50–200 players (`gp` at 96–99%, rounding on partial games).

Deriving it this way means the mapping is verified against this project's own data
rather than assumed — and it can be re-derived if ESPN changes anything.
"""

from __future__ import annotations

from scoring.season import SEASON, PRIOR

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

BASE = (
    "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/{season}"
    "/segments/0/leaguedefaults/3?view=kona_player_info"
)
CACHE_PATH = Path(".cache/espn/projections-{season}.json")
CACHE_TTL = 86_400

# ESPN stat id -> Sleeper stat key. Empirically verified at 100% agreement.
STAT_MAP: dict[str, str] = {
    # passing
    "0": "pass_att",
    "1": "pass_cmp",
    "3": "pass_yd",
    "4": "pass_td",
    "20": "pass_int",
    # rushing
    "23": "rush_att",
    "24": "rush_yd",
    "25": "rush_td",
    # receiving  (41 and 53 both carry receptions; 53 is the PPR-scored one)
    "53": "rec",
    "42": "rec_yd",
    "43": "rec_td",
    "58": "rec_tgt",
    # misc
    "72": "fum_lost",
    "210": "gp",
}

# Two-point conversions. Values are plausible in projection rows but could not be
# verified against 2025 actuals (ESPN omits the ids when the actual is zero, which is
# almost always). Worth 2 points and rare, so the risk is small — but flagged, not
# silently trusted.
UNVERIFIED_STAT_MAP: dict[str, str] = {
    "19": "pass_2pt",
    "26": "rush_2pt",
    "44": "rec_2pt",
}

POSITION_BY_ID = {1: "QB", 2: "RB", 3: "WR", 4: "TE", 5: "K", 16: "DEF"}

PRO_TEAMS = {
    0: None, 1: "ATL", 2: "BUF", 3: "CHI", 4: "CIN", 5: "CLE", 6: "DAL", 7: "DEN",
    8: "DET", 9: "GB", 10: "TEN", 11: "IND", 12: "KC", 13: "LV", 14: "LAR", 15: "MIA",
    16: "MIN", 17: "NE", 18: "NO", 19: "NYG", 20: "NYJ", 21: "PHI", 22: "ARI",
    23: "PIT", 24: "LAC", 25: "SF", 26: "SEA", 27: "TB", 28: "WAS", 29: "CAR",
    30: "JAX", 33: "BAL", 34: "HOU",
}


@dataclass
class ESPNPlayer:
    player_id: str
    name: str
    position: str
    team: str | None
    applied_total: float | None
    stats: dict[str, float]
    weekly: dict[int, float] = field(default_factory=dict)
    injured: bool = False
    injury_status: str | None = None


@dataclass
class ESPNProjections:
    season: int
    players: list[ESPNPlayer]
    fetched_at: str

    def citation(self) -> str:
        return (
            f"ESPN projections {self.season} ({len(self.players)} players), "
            f"fetched {self.fetched_at}"
        )


def _translate(raw: dict[str, Any], *, include_unverified: bool = True) -> dict[str, float]:
    out: dict[str, float] = {}
    mapping = dict(STAT_MAP)
    if include_unverified:
        mapping.update(UNVERIFIED_STAT_MAP)
    for eid, val in raw.items():
        key = mapping.get(str(eid))
        if key and isinstance(val, (int, float)):
            out[key] = float(val)
    return out


def fetch(season: int = SEASON, *, limit: int = 1200, timeout: float = 60.0) -> ESPNProjections:
    """Pull player projections for a season.

    ESPN caps a single response, so this pages through with offset until exhausted.
    """
    import datetime

    players: list[ESPNPlayer] = []
    seen: set[str] = set()
    offset, page_size = 0, 300

    while offset < limit:
        flt = {
            "players": {
                "limit": page_size,
                "offset": offset,
                "sortDraftRanks": {"sortPriority": 1, "sortAsc": True, "value": "PPR"},
            }
        }
        r = httpx.get(
            BASE.format(season=season),
            timeout=timeout,
            headers={"X-Fantasy-Filter": json.dumps(flt)},
        )
        r.raise_for_status()
        batch = r.json().get("players", [])
        if not batch:
            break

        for entry in batch:
            p = entry.get("player") or {}
            pid = str(p.get("id"))
            if pid in seen:
                continue
            seen.add(pid)

            season_row, weekly = None, {}
            for s in p.get("stats", []):
                if s.get("seasonId") != season or s.get("statSourceId") != 1:
                    continue
                if s.get("statSplitTypeId") == 0:
                    season_row = s
                elif s.get("statSplitTypeId") == 1 and s.get("scoringPeriodId"):
                    weekly[int(s["scoringPeriodId"])] = s.get("appliedTotal")

            if season_row is None:
                continue

            players.append(
                ESPNPlayer(
                    player_id=pid,
                    name=p.get("fullName") or "",
                    position=POSITION_BY_ID.get(p.get("defaultPositionId"), "?"),
                    team=PRO_TEAMS.get(p.get("proTeamId")),
                    applied_total=season_row.get("appliedTotal"),
                    stats=_translate(season_row.get("stats") or {}),
                    weekly={k: v for k, v in weekly.items() if v is not None},
                    injured=bool(p.get("injured")),
                    injury_status=p.get("injuryStatus"),
                )
            )

        if len(batch) < page_size:
            break
        offset += page_size

    return ESPNProjections(
        season=season,
        players=players,
        fetched_at=datetime.datetime.now().isoformat(timespec="seconds"),
    )


def load(season: int = SEASON, *, ttl: int = CACHE_TTL, refresh: bool = False) -> ESPNProjections:
    """Cached fetch."""
    import time

    path = Path(str(CACHE_PATH).format(season=season))
    if not refresh and path.exists() and (time.time() - path.stat().st_mtime) < ttl:
        raw = json.loads(path.read_text())
        return ESPNProjections(
            season=raw["season"],
            fetched_at=raw["fetched_at"],
            players=[
                ESPNPlayer(
                    **{**p, "weekly": {int(k): v for k, v in (p.get("weekly") or {}).items()}}
                )
                for p in raw["players"]
            ],
        )

    proj = fetch(season)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "season": proj.season,
                "fetched_at": proj.fetched_at,
                "players": [p.__dict__ for p in proj.players],
            }
        )
    )
    return proj
