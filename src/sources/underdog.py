"""Hayden Winks' 2025 stats tables (Underdog Network).

Source: https://underdognetwork.com/football/analysis/hayden-winks-2025-fantasy-football-stats-and-charts

The page is Next.js-rendered, so the tables are absent from the visible HTML — but they
are present as **clean JSON** in the `__NEXT_DATA__` script tag, as Contentful embedded
`Table` entries with a `tableData` array of row objects. No scraping of rendered markup,
no browser required, and the structure is stable enough to parse directly.

Four tables:

| Table | Rows | What it adds |
|---|---|---|
| `usage` | 233 | Actual vs **expected** half-PPR PPG, and the efficiency gap between them |
| `last8` | 242 | Same, restricted to the final 8 games — catches late-season role changes |
| `fpor` | 423 | Fantasy points over replacement, split regular season vs **playoffs** |
| `targets` | 134 | WR air yards, EPA, CPOE, aDOT, shallow/deep target split |

The important one is efficiency. `Exp HPPR` is what a player's *usage* was worth;
`HPPR` is what he actually scored. A large positive gap means production outran
opportunity — which historically regresses. That is a signal projections tend to
under-weight, and it is the main reason this source is worth wiring in.

`fpor`'s playoff split matters specifically for League B, which is winner-take-all:
regular-season value is worth nothing there if it doesn't show up in weeks 16-17.
"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

SOURCE_URL = (
    "https://underdognetwork.com/football/analysis/"
    "hayden-winks-2025-fantasy-football-stats-and-charts"
)
OUTPUT_DIR = Path("Other-Resources")

# Contentful entry title -> our slug.
TABLE_SLUGS = {
    "2025 Fantasy Football Usage": "usage",
    "Last 8 Games in 2025": "last8",
    "2025 Fantasy Points Over Replacement": "fpor",
    "2025 Situational Targets": "targets",
}


@dataclass
class UnderdogTables:
    tables: dict[str, list[dict[str, Any]]]
    fetched_at: str

    def get(self, slug: str) -> list[dict[str, Any]]:
        return self.tables.get(slug, [])

    def citation(self) -> str:
        return (
            f"Hayden Winks 2025 stats (Underdog Network), fetched {self.fetched_at} — "
            + ", ".join(f"{k}:{len(v)}" for k, v in sorted(self.tables.items()))
        )


def fetch(url: str = SOURCE_URL, *, timeout: float = 30.0) -> UnderdogTables:
    """Pull the page and extract every embedded Table entry."""
    import datetime

    r = httpx.get(url, timeout=timeout, follow_redirects=True)
    r.raise_for_status()

    m = re.search(
        r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', r.text, re.S
    )
    if not m:
        raise RuntimeError(
            "No __NEXT_DATA__ block found — the page structure changed. "
            "Re-inspect before trusting any cached copy."
        )
    data = json.loads(m.group(1))

    try:
        blocks = data["props"]["pageProps"]["post"]["articleBody"]["links"]["entries"]["block"]
    except (KeyError, TypeError) as exc:
        raise RuntimeError(f"Unexpected page shape: {exc}") from None

    out: dict[str, list[dict[str, Any]]] = {}
    for entry in blocks:
        if entry.get("__typename") != "Table":
            continue
        title = (entry.get("title") or "").strip()
        rows = entry.get("tableData") or []
        slug = TABLE_SLUGS.get(title)
        if slug is None:
            # Unrecognised table — keep it under a derived slug rather than dropping it.
            slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "unknown"
        out[slug] = rows

    return UnderdogTables(
        tables=out,
        fetched_at=datetime.datetime.now().isoformat(timespec="seconds"),
    )


def write_csvs(tables: UnderdogTables, directory: Path = OUTPUT_DIR) -> list[Path]:
    """Write each table to CSV so the raw data is inspectable outside this project."""
    directory.mkdir(parents=True, exist_ok=True)
    written = []
    for slug, rows in sorted(tables.tables.items()):
        if not rows:
            continue
        # Row objects can have ragged keys; union them, preserving first-seen order.
        cols: list[str] = []
        for row in rows:
            for k in row:
                if k not in cols:
                    cols.append(k)
        path = directory / f"underdog-2025-{slug}.csv"
        with path.open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=cols)
            w.writeheader()
            w.writerows(rows)
        written.append(path)
    return written


CACHE_PATH = Path(".cache/underdog/tables.json")
CACHE_TTL = 7 * 86_400  # the source is a static 2025 retrospective; it barely changes


def load(*, ttl: int = CACHE_TTL, refresh: bool = False) -> UnderdogTables:
    """Cached fetch. The source is a season retrospective, so a long TTL is fine."""
    import time

    if not refresh and CACHE_PATH.exists():
        age = time.time() - CACHE_PATH.stat().st_mtime
        if age < ttl:
            raw = json.loads(CACHE_PATH.read_text())
            return UnderdogTables(tables=raw["tables"], fetched_at=raw["fetched_at"])

    tables = fetch()
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(
        json.dumps({"tables": tables.tables, "fetched_at": tables.fetched_at})
    )
    return tables


# -- signal extraction ---------------------------------------------------------


def _num(v: Any) -> float | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("'", "").replace("%", "")
    try:
        return float(s)
    except ValueError:
        return None


@dataclass
class UsageSignal:
    """Per-player 2025 opportunity/efficiency, keyed by normalized name."""

    hppr: float | None
    expected: float | None
    efficiency: float | None  # percent; +30 = scored 30% above what usage implied
    games: int | None
    hppr_last8: float | None = None
    efficiency_last8: float | None = None
    fpor_reg: float | None = None
    fpor_playoffs: float | None = None

    @property
    def regression_flag(self) -> str:
        """Plain-language read on whether 2025 production was usage-backed.

        Efficiency is not destiny — some players sustain it — but a large gap is a
        reason to discount a projection built on last year's points, not a reason to
        ignore the player.
        """
        e = self.efficiency
        if e is None:
            return ""
        if e >= 30:
            return "REGRESS↓↓"
        if e >= 15:
            return "regress↓"
        if e <= -30:
            return "REBOUND↑↑"
        if e <= -15:
            return "rebound↑"
        return ""

    @property
    def role_change(self) -> str:
        """Late-season divergence — did the role change over the final 8 games?"""
        if self.hppr is None or self.hppr_last8 is None or self.hppr < 1:
            return ""
        delta = (self.hppr_last8 - self.hppr) / self.hppr
        if delta >= 0.25:
            return "late-surge"
        if delta <= -0.25:
            return "late-fade"
        return ""


def build_signals(tables: UnderdogTables, normalize) -> dict[str, UsageSignal]:
    """Merge the four tables into one per-player signal, keyed by normalized name."""
    sig: dict[str, UsageSignal] = {}

    for row in tables.get("usage"):
        name = normalize(str(row.get("Player", "")))
        if not name:
            continue
        sig[name] = UsageSignal(
            hppr=_num(row.get("HPPR")),
            expected=_num(row.get("Exp HPPR")),
            efficiency=_num(row.get("Eff")),
            games=int(_num(row.get("Games")) or 0) or None,
        )

    for row in tables.get("last8"):
        name = normalize(str(row.get("Player", "")))
        s = sig.get(name)
        if s is None:
            continue
        s.hppr_last8 = _num(row.get("HPPR"))
        s.efficiency_last8 = _num(row.get("Eff"))

    for row in tables.get("fpor"):
        name = normalize(str(row.get("Player", "")))
        s = sig.get(name)
        if s is None:
            continue
        s.fpor_reg = _num(row.get("FPORReg"))
        s.fpor_playoffs = _num(row.get("FPORPlayoffs"))

    return sig
