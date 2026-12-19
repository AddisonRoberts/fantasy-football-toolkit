"""Draft Sharks data from user-exported CSVs.

The scraper in `draftsharks.py` reads the free top-25 per position (~150 players). These
CSVs are copy-pasted from the full tables and cover **~265 players**, so when present
they supersede the scrape entirely.

Three distinct tables, each uploaded twice under different folder names (deduped here by
content hash):

| Table | Rows | Columns |
|---|---|---|
| **rankings** | 265 | ADP, Bye, SOS, Injury Risk, Floor/Consensus/DS/Ceiling Proj, 3D Value |
| **projections** | 265 | 3D Proj plus fantasy points split by passing/rushing/receiving/kicking/defense |
| **analysis** | 265 | "Bottom Line" — Draft Sharks' written take on each player |

## Format quirks these files have, being pasted web tables

- The player cell is newline-delimited: `"Puka\\xa0Nacua\\nLAR\\nWR1"` — a non-breaking
  space inside the name, then team, then positional rank.
- `TIER n` appears as its own row and applies to every player beneath it. That makes
  Draft Sharks a **second tier source** alongside FantasyPros.
- The projections header labels five different columns all as `Total`. Decoded by
  inspection against known players: passing, rushing, receiving, kicking, defense
  fantasy points (Josh Allen 263 pass / 116 rush; Nacua 11 rush / 347 rec; Texans
  DEF 123 defense).
- Trailing empty columns and blank leading rows are common.

## The analysis text

`Bottom Line` is qualitative scouting prose, not a number. It is loaded and available
per player but never blended into any score — it is context for a human decision. Quote
it when explaining a call; do not treat it as a signal.
"""

from __future__ import annotations

import csv
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

UPLOAD_DIR = Path("Uploaded-Rankings")

# Category order of the five identically-named "Total" columns in the projections table.
PROJ_CATEGORIES = ("pass_pts", "rush_pts", "rec_pts", "kick_pts", "def_pts")


@dataclass
class SharksCSVPlayer:
    name: str
    team: str | None
    position: str | None
    pos_rank: int | None
    rank: int | None = None
    tier: int | None = None
    games: float | None = None
    adp: float | None = None
    bye: int | None = None
    sos: float | None = None
    injury_risk: float | None = None
    floor_proj: float | None = None
    consensus_proj: float | None = None
    ds_proj: float | None = None
    ceiling_proj: float | None = None
    value_3d: float | None = None
    proj_3d: float | None = None
    category_points: dict[str, float] = field(default_factory=dict)
    bottom_line: str | None = None

    @property
    def spread(self) -> float | None:
        if self.floor_proj is None or self.ceiling_proj is None:
            return None
        return round(self.ceiling_proj - self.floor_proj, 1)

    @property
    def ds_vs_consensus(self) -> float | None:
        if self.ds_proj is None or self.consensus_proj is None:
            return None
        return round(self.ds_proj - self.consensus_proj, 1)


@dataclass
class SharksCSVData:
    players: dict[str, SharksCSVPlayer]
    sources: list[str]

    def citation(self) -> str:
        return (
            f"Draft Sharks CSV export ({len(self.players)} players) — "
            f"{', '.join(self.sources)}"
        )


def _num(v) -> float | None:
    if v is None:
        return None
    s = str(v).strip().replace("%", "").replace(",", "")
    if not s or s in {"-", "—"}:
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    return float(m.group()) if m else None


def _parse_player_cell(cell: str) -> tuple[str, str | None, str | None, int | None]:
    """`" Puka\\xa0Nacua\\nLAR\\nWR1"` -> ("Puka Nacua", "LAR", "WR", 1)."""
    text = (cell or "").replace("\xa0", " ").strip()
    parts = [p.strip() for p in text.split("\n") if p.strip()]
    if not parts:
        return "", None, None, None
    name = parts[0]
    team = parts[1] if len(parts) > 1 else None
    position, pos_rank = None, None
    if len(parts) > 2:
        m = re.match(r"([A-Za-z]+)(\d+)?", parts[2])
        if m:
            position = m.group(1).upper()
            pos_rank = int(m.group(2)) if m.group(2) else None
    # Some rows collapse to one line: "Puka Nacua LAR WR1"
    if team is None:
        m = re.match(r"(.+?)\s+([A-Z]{2,3})\s+([A-Za-z]+)(\d+)?$", name)
        if m:
            name, team, position = m.group(1), m.group(2), m.group(3).upper()
            pos_rank = int(m.group(4)) if m.group(4) else None
    return name, team, position, pos_rank


def _header_index(rows: list[list[str]]) -> int | None:
    for i, r in enumerate(rows[:6]):
        if r and r[0].strip().upper() == "RK":
            return i
    return None


def detect_kind(rows: list[list[str]]) -> str | None:
    """Which of the three Draft Sharks tables this file is."""
    hi = _header_index(rows)
    if hi is None:
        return None
    # Header cells carry embedded newlines from the pasted table ("Injury\nRisk"),
    # so collapse all whitespace before matching.
    header = [re.sub(r"\s+", " ", c).strip().lower() for c in rows[hi]]
    joined = " ".join(header)
    if "bottom line" in joined:
        return "analysis"
    if "injury risk" in joined or "consensus proj" in joined:
        return "rankings"
    if "3d proj" in joined:
        return "projections"
    return None


def _iter_rows(rows: list[list[str]], hi: int):
    """Yield (rank, tier, cells), carrying the running TIER header down."""
    tier = None
    for r in rows[hi + 1:]:
        if not r or not any(c.strip() for c in r):
            continue
        first = r[0].strip()
        m = re.match(r"TIER\s+(\d+)", first, re.I)
        if m:
            tier = int(m.group(1))
            continue
        if not first.isdigit():
            continue
        yield int(first), tier, r


def load_csvs(directory: Path | str = UPLOAD_DIR) -> SharksCSVData | None:
    """Load every Draft Sharks CSV under the directory, deduped, merged by player."""
    directory = Path(directory)
    if not directory.exists():
        return None

    seen_hashes: set[str] = set()
    players: dict[str, SharksCSVPlayer] = {}
    used: list[str] = []

    for path in sorted(directory.rglob("*.csv")):
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        digest = hashlib.md5(raw).hexdigest()
        if digest in seen_hashes:
            continue  # same table uploaded under another folder name

        try:
            rows = list(csv.reader(path.read_text(encoding="utf-8-sig").splitlines(keepends=True)))
        except (UnicodeDecodeError, csv.Error):
            continue

        kind = detect_kind(rows)
        if kind is None:
            continue
        seen_hashes.add(digest)
        used.append(f"{kind}: {path.name}")

        hi = _header_index(rows)
        for rank, tier, r in _iter_rows(rows, hi):
            name, team, position, pos_rank = _parse_player_cell(r[1] if len(r) > 1 else "")
            if not name:
                continue
            key = name.lower()
            p = players.get(key)
            if p is None:
                p = SharksCSVPlayer(
                    name=name, team=team, position=position, pos_rank=pos_rank
                )
                players[key] = p
            p.tier = p.tier or tier
            p.team = p.team or team
            p.position = p.position or position
            p.pos_rank = p.pos_rank or pos_rank

            if kind == "rankings":
                p.rank = rank
                p.games = _num(r[2]) if len(r) > 2 else None
                p.adp = _num(r[3]) if len(r) > 3 else None
                bye = _num(r[4]) if len(r) > 4 else None
                p.bye = int(bye) if bye else None
                p.sos = _num(r[5]) if len(r) > 5 else None
                p.injury_risk = _num(r[6]) if len(r) > 6 else None
                p.floor_proj = _num(r[7]) if len(r) > 7 else None
                p.consensus_proj = _num(r[8]) if len(r) > 8 else None
                p.ds_proj = _num(r[9]) if len(r) > 9 else None
                p.ceiling_proj = _num(r[10]) if len(r) > 10 else None
                p.value_3d = _num(r[11]) if len(r) > 11 else p.value_3d
            elif kind == "projections":
                p.proj_3d = _num(r[3]) if len(r) > 3 else None
                for i, cat in enumerate(PROJ_CATEGORIES):
                    v = _num(r[4 + i]) if len(r) > 4 + i else None
                    if v is not None:
                        p.category_points[cat] = v
                p.value_3d = p.value_3d or (_num(r[9]) if len(r) > 9 else None)
            elif kind == "analysis":
                txt = (r[2] or "").strip() if len(r) > 2 else ""
                p.bottom_line = txt or None
                p.value_3d = p.value_3d or (_num(r[3]) if len(r) > 3 else None)

    if not players:
        return None
    return SharksCSVData(players=players, sources=used)


def by_name(data: SharksCSVData, normalize) -> dict[str, SharksCSVPlayer]:
    return {normalize(p.name): p for p in data.players.values()}
