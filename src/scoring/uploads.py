"""Loaders for manually exported ranking CSVs.

The FantasyPros free API tier caps ranking endpoints at 10 rows, so expert **tiers** and
consensus ranks for the full player pool are not reachable programmatically. CSV exports
from the web UI have them, and cost nothing.

Drop exports into `Uploaded-Rankings/`. Every **provider** is loaded and kept separate —
two independent rankers disagreeing about a player is signal, not noise, and collapsing
them to one number throws that away.

But only the **newest export per provider** is active. Two FantasyPros exports taken six
days apart are two snapshots of one opinion; treating them as independent would report
staleness as expert disagreement. Superseded exports are retained for `diff_sources`,
which shows what moved between them — that movement is news, not disagreement.

Formats are detected by column signature:

- **FantasyPros draft export** — `RK`, `TIERS`, `PLAYER NAME`, `POS` (as `WR1`), `BYE WEEK`
- **Hayden Winks rankings** — `Player`, `Rank`, `PosRank`, `ADP`, `Pos`, `Team`

An unrecognised file raises rather than parsing to zero rows. A silent empty parse is
worse than a crash: it looks like the overlay is simply absent and quietly removes tier
and ECR data from every board.
"""

from __future__ import annotations

import csv
import datetime
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

UPLOAD_DIR = Path("Uploaded-Rankings")

_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}


def normalize_name(name: str) -> str:
    """Collapse a player name to a match key.

    Handles how the same player differs between sources: punctuation (Ja'Marr / JaMarr),
    suffixes (James Cook III vs James Cook), trailing spaces, and casing.
    """
    n = name.lower().strip()
    n = re.sub(r"[.'’`]", "", n)
    n = re.sub(r"[^a-z0-9 ]", " ", n)
    parts = [p for p in n.split() if p and p not in _SUFFIXES]
    return " ".join(parts)


@dataclass
class RankedPlayer:
    rank: int
    name: str
    position: str
    team: str | None = None
    pos_rank: int | None = None
    tier: int | None = None
    bye: int | None = None
    adp: float | None = None
    sos: str | None = None
    # 4for4 only: ADP per draft platform, plus that source's own projection and VOR.
    platform_adp: dict = field(default_factory=dict)
    proj_points: float | None = None
    source_vor: float | None = None
    age: int | None = None
    upside_stars: int | None = None   # FantasyPros rookie list, 1-5
    bust_stars: int | None = None
    notes: str | None = None          # expert prose, "…w/ NOTES" export


# Below this many players, an export is treated as truncated rather than complete.
TRUNCATION_THRESHOLD = 50


@dataclass
class RankingSource:
    name: str
    fmt: str
    path: Path
    exported_at: datetime.datetime
    players: dict[str, RankedPlayer]
    truncated: bool = False

    @property
    def age_days(self) -> float:
        return (datetime.datetime.now() - self.exported_at).total_seconds() / 86400

    def get(self, name: str) -> RankedPlayer | None:
        return self.players.get(normalize_name(name))


@dataclass
class RankingsBundle:
    """Uploaded rankings, one per provider, kept separate so disagreement stays visible.

    Note "one per provider". Two exports of the *same* provider taken on different days
    are two snapshots of one opinion, not two opinions — treating them as independent
    would report staleness as expert disagreement and corrupt the `SPRD` column. Only
    the newest export per provider is active; older ones are recorded in `superseded`
    and remain available for diffing what moved.
    """

    sources: list[RankingSource]
    superseded: list[RankingSource] = field(default_factory=list)

    # The expert CONSENSUS is the primary source, always. Everything else in the tool is
    # positioned relative to it: ECR is its rank, SPRD is deviation from it, and tiers are
    # the consensus tier breaks people actually talk about.
    #
    # The previous rule -- "newest export that carries tiers" -- silently handed primacy
    # to a two-expert list the moment one was imported. That moved 260 players into
    # different tiers and dropped tier and bye data for 181 more, because the narrower
    # list covers 326 players against the consensus's 507. Tiers feed the "tier nearly
    # empty" nudge in advice.suggest(), so it was quietly changing recommendations.
    CONSENSUS_FORMATS = ("fantasypros", "winks", "4for4")

    @property
    def primary(self) -> RankingSource | None:
        """The consensus source. Falls back only when no consensus export is loaded."""
        for fmt in self.CONSENSUS_FORMATS:
            src = self.source(fmt)
            if src:
                return src
        tiered = [s for s in self.sources if any(p.tier for p in s.players.values())]
        pool = tiered or self.sources
        return max(pool, key=lambda s: s.exported_at) if pool else None

    def consensus(self, name: str) -> RankedPlayer | None:
        """The consensus record — same source as `primary`, named for what it means."""
        p = self.primary
        return p.players.get(normalize_name(name)) if p else None

    def get(self, name: str) -> RankedPlayer | None:
        """Best single record: prefer the tier-carrying source, else any match."""
        key = normalize_name(name)
        p = self.primary
        if p and key in p.players:
            return p.players[key]
        for s in self.sources:
            if key in s.players:
                return s.players[key]
        return None

    # Only these describe THIS season's redraft value. Dynasty and best-ball rank the
    # same players on different questions, so they must never enter SPRD.
    REDRAFT_FORMATS = {"fantasypros", "winks", "4for4"}

    @classmethod
    def _is_redraft(cls, fmt: str) -> bool:
        # A user-imported ranking is another opinion about this season, so it counts
        # toward SPRD. Dynasty and best-ball still do not.
        return fmt in cls.REDRAFT_FORMATS or fmt.startswith("custom:")

    def ranks(self, name: str) -> dict[str, int]:
        """Every redraft source's rank for a player, keyed by source name."""
        key = normalize_name(name)
        return {s.name: s.players[key].rank
                for s in self.sources
                if self._is_redraft(s.fmt) and key in s.players}

    def source(self, fmt: str):
        return next((s for s in self.sources if s.fmt == fmt), None)

    def disagreement(self, name: str) -> int | None:
        """Spread between the highest and lowest ranking across sources.

        A large spread means the experts genuinely disagree — which is a better reason
        to look closely at a player than any single consensus number.
        """
        r = list(self.ranks(name).values())
        return max(r) - min(r) if len(r) > 1 else None

    def citation(self) -> str:
        base = "; ".join(
            f"{s.name} ({len(s.players)} players{', TRUNCATED' if s.truncated else ''}, "
            f"{s.age_days:.1f}d old)"
            for s in self.sources
        )
        if self.superseded:
            base += (f"  [superseded: "
                     + ", ".join(f"{s.name} {s.exported_at:%m/%d}" for s in self.superseded)
                     + "]")
        return base

    def collision_warning(self) -> str | None:
        """Flag when the export that WON dedup looks like a different list, not a snapshot.

        Dedup assumes two files of one provider are successive snapshots, so the newest
        wins. That is right for "the 8/04 and 8/10 FantasyPros exports". It is wrong when
        someone exports a *different* expert's list through the same site: the filename
        still says FantasyPros, so it supersedes the real consensus and inherits its
        label.

        The tell is a rival from the SAME DAY, or an active file materially SMALLER than
        the one it displaced — a fresher snapshot of the same list should be neither.
        Real case: a 326-player "Hayden and Josh" export displaced the 507-player
        FantasyPros consensus saved six minutes earlier, and every board silently used
        the smaller list under the wrong name.

        Reported once per provider, naming only the closest rival. Listing every historic
        snapshot buries the one comparison that matters.
        """
        msgs = []
        for act in self.sources:
            rivals = [x for x in self.superseded if x.fmt == act.fmt]
            if not rivals:
                continue
            rival = max(rivals, key=lambda x: x.exported_at)
            same_day = rival.exported_at.date() == act.exported_at.date()
            smaller = len(act.players) < len(rival.players) * 0.85
            if not (same_day or smaller):
                continue
            why = "the same day" if same_day else "more players"
            msgs.append(
                f"{act.name}: using {act.path.name} ({len(act.players)} players) but "
                f"{rival.path.name} ({len(rival.players)} players) from {why} was dropped")
        if not msgs:
            return None
        return ("WARNING: two exports were treated as one source. " + "; ".join(msgs)
                + ". If these are DIFFERENT rankings rather than two snapshots of one, "
                "re-import the other through Sources with its own name so it counts as a "
                "separate opinion instead of overwriting this one.")

    def truncation_warning(self) -> str | None:
        """A short export is a paginated web table, not a real top-N list."""
        t = [s for s in self.sources if s.truncated]
        if not t:
            return None
        names = ", ".join(f"{s.name} ({len(s.players)} players)" for s in t)
        return (
            f"WARNING: truncated ranking export(s): {names}. This looks like a paginated "
            "web table captured before 'show all' — re-export the full list. Its ranks "
            "are still used where present, but it covers almost no one."
        )

    def platform_adp(self, name: str, platform: str) -> float | None:
        """ADP on a specific draft platform, when a source supplies it.

        Better than blended ADP for predicting availability: League C drafts on ESPN,
        the other two on Sleeper, and those markets price players differently.
        """
        key = normalize_name(name)
        for s in self.sources:
            p = s.players.get(key)
            if p and p.platform_adp:
                for k, v in p.platform_adp.items():
                    if k.lower() == platform.lower():
                        return v
        return None

    def staleness_warning(self) -> str | None:
        """Rule 5: say when data is old rather than quietly using it."""
        stale = [s for s in self.sources if s.age_days > 14]
        if stale:
            names = ", ".join(f"{s.name} ({s.age_days:.0f}d)" for s in stale)
            return (f"WARNING: stale ranking export(s): {names}. Rankings move on injuries, "
                    "depth-chart changes, and camp news — re-export before drafting.")
        old = [s for s in self.sources if s.age_days > 5]
        if old:
            return f"Note: {', '.join(f'{s.name} is {s.age_days:.0f}d old' for s in old)}."
        return None


class SharksFile(Exception):
    """Marker: a Draft Sharks export, handled by sources/draftsharks_csv."""


def _int(v) -> int | None:
    try:
        return int(float(str(v).strip().strip('"')))
    except (TypeError, ValueError):
        return None


def _float(v) -> float | None:
    try:
        return float(str(v).strip().strip('"'))
    except (TypeError, ValueError):
        return None


def _split_pos(raw: str) -> tuple[str, int | None]:
    """`WR1` -> (`WR`, 1); `RB` -> (`RB`, None)."""
    m = re.match(r"([A-Za-z/]+)(\d*)", (raw or "").strip().strip('"'))
    return (m.group(1).upper(), _int(m.group(2))) if m else ((raw or "").upper(), None)


def _parse_date_prefix(path: Path) -> datetime.datetime | None:
    """`080426 FantasyPros_...` -> 2026-08-04. MMDDYY."""
    m = re.match(r"(\d{2})(\d{2})(\d{2})\b", path.name)
    if not m:
        return None
    mm, dd, yy = (int(x) for x in m.groups())
    try:
        return datetime.datetime(2000 + yy, mm, dd)
    except ValueError:
        return None


def _expert_label(filename: str) -> str:
    """Pull the expert names out of a FantasyPros custom-rankings filename.

    "08-24-26 FantasyPros_2026_Draft_Winks and Norris.csv" -> "Winks and Norris".
    """
    stem = Path(filename).stem
    # Everything after the view keyword is the expert list:
    #   "...FantasyPros_2026_Draft_Winks and Norris" -> "Winks and Norris"
    # Anchoring on the keyword rather than counting underscore segments keeps it right
    # whether the names are separated by spaces or underscores.
    m = re.search(r"(?:draft|ranking|rankings|overall)[_ ]+(.+)$", stem, re.I)
    label = (m.group(1) if m else stem).replace("_", " ").strip()
    label = re.sub(r"\b(rankings?|overall|all)\b", "", label, flags=re.I).strip(" -_")
    if not label:
        # Nothing after the keyword — the experts may be named BEFORE the date instead,
        # as in "W + N 083126FantasyPros_...". Take that prefix rather than falling back
        # to a generic label, which would make two exports of one opinion look like two
        # different providers.
        head = re.split(r"\d{6}|fantasypros", stem, maxsplit=1, flags=re.I)[0]
        label = head.replace("_", " ").strip(" -_")
    return (label or "Custom experts")[:40].replace(":", "-")


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as fh:
        return [
            {(k or "").strip().strip('"'): v for k, v in row.items()}
            for row in csv.DictReader(fh)
        ]


def load_source(path: Path) -> RankingSource:
    """Parse one export, detecting its format. Raises on an unknown layout."""
    rows = _read(path)
    if not rows:
        raise ValueError(f"{path.name}: empty file")
    cols = {c.upper() for c in rows[0]}

    players: dict[str, RankedPlayer] = {}

    if {"RK", "PLAYER NAME"} <= cols:
        # FantasyPros exports redraft, dynasty, best-ball and rookie lists with the same
        # column signature. Collapsing them would be wrong twice over: the newest would
        # silently win, and dynasty/best-ball ranks would pollute SPRD as if they were
        # disagreement about THIS season. Filename is the explicit discriminator; column
        # shape is the fallback.
        low = path.name.lower()
        # FantasyPros exports its pick-your-experts view with the SAME column signature
        # as the consensus, so the two are indistinguishable by shape. The filename is
        # the tell: the consensus is "..._ALL_Rankings.csv" and a custom-expert list is
        # named for the experts. Without this, the narrower list wins dedup on timestamp
        # and inherits the consensus label -- which happened twice, once silently.
        if ("fantasypros" in low and "_all_" not in low
                and not any(w in low for w in ("rookie", "dynasty", "best", "notes"))):
            lbl = _expert_label(path.name)
            fmt, label = f"custom:{lbl}", lbl
        elif "SOURCE" in cols:
            # Written by the web importer from an arbitrary CSV the user mapped by hand.
            # The SOURCE column carries the label they gave it, and each label is its own
            # provider so two custom uploads never dedup against each other, or against a
            # real FantasyPros export.
            lbl = (rows[0].get("SOURCE") or "Custom").strip().strip('"') or "Custom"
            fmt, label = f"custom:{lbl}", lbl
        elif "rookie" in low or {"UPSIDE", "BUST", "AGE"} <= cols:
            fmt, label = "fp_rookie", "FP Rookies"
        elif "dynasty" in low or {"AGE", "STD.DEV"} <= cols:
            fmt, label = "fp_dynasty", "FP Dynasty"
        elif "best" in low:
            fmt, label = "fp_bestball", "FP BestBall"
        else:
            fmt, label = "fantasypros", "FantasyPros ECR"
        for row in rows:
            name = (row.get("PLAYER NAME") or "").strip().strip('"')
            rank = _int(row.get("RK"))
            if not name or rank is None:
                continue
            pos, pos_rank = _split_pos(row.get("POS", ""))
            def _stars(v):
                m = re.match(r"\s*\"?(\d)", str(v or ""))
                return int(m.group(1)) if m else None

            players[normalize_name(name)] = RankedPlayer(
                rank=rank, name=name, position=pos, pos_rank=pos_rank,
                team=(row.get("TEAM") or "").strip().strip('"') or None,
                tier=_int(row.get("TIERS")), bye=_int(row.get("BYE WEEK")),
                sos=(row.get("SOS SEASON") or "").strip().strip('"') or None,
                age=_int(row.get("AGE")),
                upside_stars=_stars(row.get("UPSIDE")),
                bust_stars=_stars(row.get("BUST")),
                notes=(row.get("NOTES") or "").strip() or None,
            )
    elif {"RANK", "PLAYER", "POSITION-RANK"} <= cols:
        # 4for4: carries FF Pts, its own VOR, and ADP for ~13 individual platforms —
        # including ADP (Sleeper) and ADP (ESPN), which match our leagues' platforms
        # exactly. Platform ADP beats a blended average for predicting availability.
        fmt, label = "4for4", "4for4"
        for row in rows:
            name = (row.get("Player") or "").strip().strip('"')
            rank = _int(row.get("Rank"))
            if not name or rank is None:
                continue
            pos, pos_rank = _split_pos((row.get("Position-Rank") or "").replace("-", ""))
            adp = _float(row.get("ADP ( Average )"))
            players[normalize_name(name)] = RankedPlayer(
                rank=rank, name=name, position=pos, pos_rank=pos_rank,
                team=(row.get("Team") or "").strip().strip('"') or None,
                bye=_int(row.get("BYE")),
                adp=adp if adp else None,
                platform_adp={
                    k[5:-1].strip(): v
                    for k, v in (
                        (c, _float(row.get(c)))
                        for c in row
                        if c.startswith("ADP (") and not c.startswith("ADP Dif")
                    )
                    if v
                },
                proj_points=_float(row.get("FF Pts")),
                source_vor=_float(row.get("VOR")),
            )
    elif {"PLAYER", "RANK"} <= cols:
        fmt, label = "winks", "Winks"
        for row in rows:
            name = (row.get("Player") or "").strip().strip('"')
            rank = _int(row.get("Rank"))
            if not name or rank is None:
                continue
            players[normalize_name(name)] = RankedPlayer(
                rank=rank, name=name,
                position=(row.get("Pos") or "").strip().strip('"').upper(),
                pos_rank=_int(row.get("PosRank")),
                team=(row.get("Team") or "").strip().strip('"') or None,
                adp=_float(row.get("ADP")),
            )
    elif cols & {"3D PROJ", "3D VALUE", "BOTTOM LINE", "INJURY\nRISK", "CONSENSUS\nPROJ"}:
        # Draft Sharks exports live here too, but are parsed by sources/draftsharks_csv
        # (they carry projections and prose, not a plain ranking). Skip quietly rather
        # than reporting them as broken.
        raise SharksFile(path.name)
    else:
        raise ValueError(
            f"{path.name}: unrecognised ranking format. Columns: {sorted(cols)}. "
            "Add a parser in scoring/uploads.py rather than letting it parse to zero rows."
        )

    if not players:
        raise ValueError(f"{path.name}: detected format {fmt!r} but parsed 0 players")

    exported = _parse_date_prefix(path) or datetime.datetime.fromtimestamp(path.stat().st_mtime)
    src = RankingSource(name=label, fmt=fmt, path=path, exported_at=exported, players=players)
    if len(players) < TRUNCATION_THRESHOLD:
        # A ranking export with a handful of rows is almost always a paginated web table
        # captured before "show all" -- not a real top-N list. Say so loudly; silently
        # ranking 10 players would look like a working source.
        src.truncated = True
    return src


# A consensus export ranks every player a custom-expert view can rank, so it is a
# superset by construction. Two files of the same format from the same day whose sizes
# are within this fraction are two downloads of ONE list; anything materially smaller is
# a different view wearing the same column signature.
CONSENSUS_COVERAGE = 0.90


def _split_same_day_views(sources: list[RankingSource]) -> list[RankingSource]:
    """Re-label a custom-expert export that is masquerading as the consensus.

    FantasyPros ships its pick-your-experts view with the SAME columns as the consensus,
    so the only discriminator used to be the filename ("..._ALL_Rankings.csv"). That is a
    convention, not a fact, and it failed five separate times — most expensively when a
    Winks+Norris export named "..._ALL_Rankings.csv" was read as the consensus, won the
    newest-per-provider dedup on date, and silently evicted the real ECR list. Every tier,
    bye and SPRD value on every board came from the wrong source, and nothing looked wrong
    because SPRD merely collapsed toward zero.

    Coverage is the fact the filename was standing in for. Among same-format exports
    sharing an export date, the widest is the consensus; a materially narrower one is a
    different opinion and becomes its own provider, so it lands in SPRD as disagreement
    instead of overwriting the list it disagrees with. Near-equal sizes are left alone and
    fall through to the date dedup below, so re-downloading one list twice in a day still
    behaves exactly as before.
    """
    groups: dict[tuple, list[RankingSource]] = {}
    for s in sources:
        groups.setdefault((s.fmt, s.exported_at.date()), []).append(s)

    out: list[RankingSource] = []
    for (fmt, _day), group in groups.items():
        if fmt != "fantasypros" or len(group) < 2:
            out.extend(group)
            continue
        group.sort(key=lambda s: -len(s.players))
        widest, *rest = group
        out.append(widest)
        for s in rest:
            if len(s.players) >= CONSENSUS_COVERAGE * len(widest.players):
                out.append(s)   # same list twice in one day — let the date dedup handle it
                continue
            lbl = _expert_label(s.path.name)
            out.append(replace(s, fmt=f"custom:{lbl}", name=lbl))
    return out


def load_rankings(directory: Path | str = UPLOAD_DIR) -> RankingsBundle:
    """Load every export in the directory. Unparseable files are reported, not hidden."""
    directory = Path(directory)
    if not directory.exists():
        raise FileNotFoundError(f"{directory}/ not found.")
    files = sorted(directory.glob("*.csv"))
    if not files:
        raise FileNotFoundError(f"No .csv exports in {directory}/.")

    sources, problems = [], []
    for f in files:
        try:
            sources.append(load_source(f))
        except SharksFile:
            continue  # owned by sources/draftsharks_csv
        except ValueError as exc:
            problems.append(str(exc))

    if not sources:
        raise ValueError("No ranking export could be parsed:\n  " + "\n  ".join(problems))
    for p in problems:
        print(f"  (skipped: {p})")

    # Before deduping by date, separate any custom-expert export that shares the
    # consensus column signature — otherwise it wins on date and evicts the real list.
    sources = _split_same_day_views(sources)

    # Keep only the newest export per provider. Without this, two FantasyPros exports
    # would both land in `ranks()` under the same key — one silently overwriting the
    # other, with which one wins decided by filename sort order rather than by date.
    newest: dict[str, RankingSource] = {}
    superseded: list[RankingSource] = []
    for s in sorted(sources, key=lambda x: x.exported_at):
        prev = newest.get(s.fmt)
        if prev is not None:
            superseded.append(prev)
        newest[s.fmt] = s

    return RankingsBundle(sources=list(newest.values()), superseded=superseded)


def diff_sources(old: RankingSource, new: RankingSource, *, top: int = 15,
                 max_rank: int | None = None):
    """Biggest ranking moves between two exports of the same provider.

    Movement between two snapshots is not expert disagreement — it is news. A player
    who climbed 40 spots in six days moved on camp reports, a depth-chart change, or
    someone else's injury, and that is worth looking at directly.
    """
    rows = []
    for key, np_ in new.players.items():
        # Deep-bench churn is noise: a player moving 480 -> 430 tells you nothing about
        # a 10-team draft. Restrict to the draftable range when asked.
        if max_rank is not None and np_.rank > max_rank:
            continue
        op = old.players.get(key)
        if op is None:
            rows.append((np_.name, np_.position, None, np_.rank, None))
            continue
        rows.append((np_.name, np_.position, op.rank, np_.rank, op.rank - np_.rank))
    moved = [r for r in rows if r[4] is not None]
    moved.sort(key=lambda r: -abs(r[4]))
    entered = [r for r in rows if r[4] is None]
    return moved[:top], entered
