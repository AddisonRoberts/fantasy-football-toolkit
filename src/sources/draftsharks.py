"""Draft Sharks rankings — a third source, and the only one with injury risk.

https://www.draftsharks.com/rankings/ppr

## What's free, and what isn't

Draft Sharks is a paid product. The **top 25 per position** are publicly readable; the
rest is behind a subscription (the page carries ~83 upgrade prompts). This module reads
only the free portion, and only from pages `robots.txt` explicitly permits
(`User-agent: * / Disallow:` — nothing is disallowed).

Because the cap is per *position*, fetching the six position pages yields
**~150 players** rather than the 25 on the combined page:

    rankings/rb/ppr  rankings/wr/ppr  rankings/te/ppr
    rankings/qb      rankings/k       rankings/def/ppr

That covers the startable pool for a 10-team league at every position, though not the
deep bench. **It is not a full-board source** and is not treated as one.

## Why it's worth having anyway

Its columns are ones no other source here provides:

| Column | Why it matters |
|---|---|
| **Injury Risk** | A real per-player risk number. Nothing else in this project has one. |
| **Floor / DS / Ceiling Proj** | *Forward-looking* floor and ceiling. `scoring/volatility.py` only has 2025 **realised** variance, which is a prior, not a forecast. |
| **Consensus Proj** | An independent consensus figure to check the Sleeper/ESPN blend against. |
| **SOS** | Strength of schedule as a percentage. |

Pages are server-rendered, so this is a plain parse — no browser, no JS execution. Full
names come from `<player-name first-name= last-name= player-id=>` elements rather than
the abbreviated display text ("J Gibbs"), so name matching is reliable.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

BASE = "https://www.draftsharks.com"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"}
CACHE_PATH = Path(".cache/draftsharks/rankings.json")
CACHE_TTL = 86_400

# Position -> path. Each returns the free top 25 for that position.
POSITION_PAGES = {
    "RB": "rankings/rb/ppr",
    "WR": "rankings/wr/ppr",
    "TE": "rankings/te/ppr",
    "QB": "rankings/qb",
    "K": "rankings/k",
    "DEF": "rankings/def/ppr",
}

FREE_ROWS_PER_POSITION = 25


@dataclass
class SharksPlayer:
    name: str
    position: str
    team: str | None
    pos_rank: int | None
    ds_player_id: str | None
    games: float | None = None
    adp: float | None = None
    bye: int | None = None
    sos: float | None = None          # percent; negative = easier schedule
    injury_risk: float | None = None  # percent
    floor_proj: float | None = None
    consensus_proj: float | None = None
    ds_proj: float | None = None
    ceiling_proj: float | None = None
    value_3d: float | None = None     # Draft Sharks' proprietary "3D Value" score

    @property
    def spread(self) -> float | None:
        """Ceiling minus floor — the source's own view of a player's range."""
        if self.floor_proj is None or self.ceiling_proj is None:
            return None
        return round(self.ceiling_proj - self.floor_proj, 1)

    @property
    def ds_vs_consensus(self) -> float | None:
        """Where Draft Sharks is higher or lower than consensus. Their actual take."""
        if self.ds_proj is None or self.consensus_proj is None:
            return None
        return round(self.ds_proj - self.consensus_proj, 1)


@dataclass
class SharksRankings:
    players: list[SharksPlayer]
    fetched_at: str

    def citation(self) -> str:
        return (
            f"Draft Sharks free rankings ({len(self.players)} players, "
            f"top {FREE_ROWS_PER_POSITION}/position), fetched {self.fetched_at}"
        )


def _num(text: str | None) -> float | None:
    if not text:
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", text.replace(",", ""))
    return float(m.group()) if m else None


def _parse_page(html: str, position: str) -> list[SharksPlayer]:
    soup = BeautifulSoup(html, "html.parser")
    tables = soup.find_all("table")
    if not tables:
        return []
    table = max(tables, key=lambda t: len(t.find_all("tr")))

    out: list[SharksPlayer] = []
    for tr in table.find_all("tr"):
        tds = tr.find_all("td")
        if len(tds) < 6:
            continue
        pn = tr.find("player-name")
        if pn is None:
            continue

        first = (pn.get("first-name") or "").strip()
        last = (pn.get("last-name") or "").strip()
        name = " ".join(x for x in (first, last) if x)
        if not name:
            continue

        team_el = tr.find("span", class_="player-details-group__team-name")
        team = team_el.get_text(strip=True) if team_el else None

        # The player cell renders as "<TEAM> <posrank>" (e.g. "DET 1"), not "RB1".
        pos_rank = None
        cell_txt = tds[1].get_text(" ", strip=True) if len(tds) > 1 else ""
        m = re.search(r"\b([A-Z]{2,3})\s+(\d+)\b", cell_txt)
        if m:
            pos_rank = int(m.group(2))
            team = team or m.group(1)

        # Numeric columns follow the player cell in fixed order, identical across all
        # six position pages (verified): Games, ADP, Bye, SOS, Injury Risk, Floor,
        # Consensus, DS, Ceiling, 3D Value.
        vals = [_num(td.get_text(" ", strip=True)) for td in tds[2:12]]
        vals += [None] * (10 - len(vals))

        out.append(SharksPlayer(
            name=name, position=position, team=team, pos_rank=pos_rank,
            ds_player_id=pn.get("player-id"),
            games=vals[0], adp=vals[1], bye=int(vals[2]) if vals[2] else None,
            sos=vals[3], injury_risk=vals[4],
            floor_proj=vals[5], consensus_proj=vals[6],
            ds_proj=vals[7], ceiling_proj=vals[8], value_3d=vals[9],
        ))
    return out


def fetch(*, timeout: float = 30.0) -> SharksRankings:
    """Fetch the free top-25 for each position."""
    import datetime
    import time

    players: list[SharksPlayer] = []
    for position, path in POSITION_PAGES.items():
        r = httpx.get(f"{BASE}/{path}", headers=UA, timeout=timeout, follow_redirects=True)
        if r.status_code != 200:
            continue
        players.extend(_parse_page(r.text, position))
        time.sleep(1.0)  # a paid site being read politely

    if not players:
        raise RuntimeError(
            "Draft Sharks returned no parseable rows — the page structure likely changed."
        )

    return SharksRankings(
        players=players,
        fetched_at=datetime.datetime.now().isoformat(timespec="seconds"),
    )


def load(*, ttl: int = CACHE_TTL, refresh: bool = False) -> SharksRankings:
    import time

    if not refresh and CACHE_PATH.exists() and (time.time() - CACHE_PATH.stat().st_mtime) < ttl:
        raw = json.loads(CACHE_PATH.read_text())
        return SharksRankings(
            players=[SharksPlayer(**p) for p in raw["players"]],
            fetched_at=raw["fetched_at"],
        )

    data = fetch()
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(
        json.dumps({"fetched_at": data.fetched_at, "players": [p.__dict__ for p in data.players]})
    )
    return data


def by_name(data: SharksRankings, normalize) -> dict[str, SharksPlayer]:
    return {normalize(p.name): p for p in data.players}
