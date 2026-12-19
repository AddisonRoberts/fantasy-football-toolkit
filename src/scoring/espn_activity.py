"""ESPN ownership, from the two things the app will export: activity and free agents.

ESPN has no supported API and the league is private, so `waivers.presume_available`
falls back to inferring ownership from draft capital: anyone with an ADP inside
`teams x rounds` is assumed rostered. That heuristic has two known failure modes, both
stated wherever it is used — it hides a genuinely dropped star, and it offers someone
rostered in August.

The activity log fixes exactly those two cases, because it is a **fact** rather than an
inference:

- a player **dropped** and not since re-added is a free agent, whatever his ADP
- a player **added** is rostered, however late he went

So the two are layered: explicit transactions win, and the ADP heuristic only fills the
silence. Nothing here replaces the heuristic — the log is partial by nature, covering a
date range the user chose — but every row it does contain removes a guess.

## Order matters and the page shows it backwards

ESPN lists newest first. A player dropped on the 28th and re-added on the 29th is
**rostered**, and processing the page top-to-bottom would conclude the opposite. Rows
are therefore sorted by their parsed timestamp before being applied, and a block with no
usable dates is treated as newest-first (ESPN's own order) and reversed.

Undated rows are recorded in `undated` rather than dropped, so a paste that fails to
carry timestamps is visible instead of silently mis-ordered.
"""

from __future__ import annotations

from scoring.season import SEASON, PRIOR

import datetime
import re
from dataclasses import dataclass, field
from pathlib import Path

ACTIVITY_DIR = Path("leagues/rosters")

# "Baby Dak Ribs added Jets D/ST, NYJ D/ST from Free Agency"
# "Mixon It Up dropped Stefon Diggs, WSH WR to Waivers"
MOVE = re.compile(
    r"^(?P<team>.+?)\s+(?P<verb>added|dropped)\s+(?P<player>.+?),\s*"
    r"(?P<nfl>[A-Z]{2,3})\s+(?P<pos>QB|RB|WR|TE|K|D/ST|DST|DEF)\s+"
    r"(?:from|to)\s+(?P<via>.+?)\s*$",
    re.I,
)

# "Wed Sep 2 10:35 pm"  /  "Fri Aug 28 3:10 am"
DATED = re.compile(
    r"^(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+(?P<mon>[A-Z][a-z]{2})\s+(?P<day>\d{1,2})"
    r"(?:\s+(?P<h>\d{1,2}):(?P<m>\d{2})\s*(?P<ap>am|pm))?\s*$",
    re.I,
)

MONTHS = {m: i for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
     "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}


@dataclass
class Move:
    team: str
    verb: str          # "added" | "dropped"
    player: str
    nfl_team: str
    position: str
    via: str
    when: datetime.datetime | None = None


@dataclass
class Activity:
    moves: list[Move] = field(default_factory=list)
    undated: int = 0
    renames: dict[str, str] = field(default_factory=dict)

    @property
    def added(self) -> dict[str, Move]:
        """Latest state per player: those whose most recent move was an add."""
        return {k: v for k, v in self._latest().items() if v.verb == "added"}

    @property
    def dropped(self) -> dict[str, Move]:
        """Latest state per player: those whose most recent move was a drop."""
        return {k: v for k, v in self._latest().items() if v.verb == "dropped"}

    def _latest(self) -> dict[str, Move]:
        from .uploads import normalize_name
        out: dict[str, Move] = {}
        for m in self.moves:            # already oldest-first
            key = (m.nfl_team.upper() if m.position in {"D/ST", "DST", "DEF"}
                   else normalize_name(m.player))
            out[key] = m
        return out


def _parse_when(line: str, season_year: int) -> datetime.datetime | None:
    m = DATED.match(line.strip())
    if not m:
        return None
    mon = MONTHS.get(m.group("mon").title())
    if not mon:
        return None
    hour = 0
    if m.group("h"):
        hour = int(m.group("h")) % 12 + (12 if m.group("ap").lower() == "pm" else 0)
    try:
        return datetime.datetime(season_year, mon, int(m.group("day")), hour,
                                 int(m.group("m") or 0))
    except ValueError:
        return None


def parse(text: str, *, season_year: int = SEASON) -> Activity:
    """Read a pasted ESPN activity block.

    Timestamps sit on their own line above the rows they cover, so the current
    timestamp is carried down until the next one appears.
    """
    act = Activity()
    current: datetime.datetime | None = None
    raw: list[Move] = []

    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        when = _parse_when(line, season_year)
        if when is not None:
            current = when
            continue
        rn = re.match(r"^Renamed team\s+(?P<old>.+?)\s+to\s+(?P<new>.+?)\.?\s*$",
                      line, re.I)
        if rn:
            act.renames[rn.group("old").strip()] = rn.group("new").strip()
            continue
        m = MOVE.match(line)
        if not m:
            continue
        pos = m.group("pos").upper()
        raw.append(Move(
            team=m.group("team").strip(), verb=m.group("verb").lower(),
            player=m.group("player").strip(), nfl_team=m.group("nfl").upper(),
            position=("DEF" if pos in {"D/ST", "DST"} else pos),
            via=m.group("via").strip(), when=current,
        ))

    act.undated = sum(1 for m in raw if m.when is None)
    if any(m.when for m in raw):
        # Sort oldest-first so the latest state per player wins. Undated rows keep
        # their relative position at the front rather than being guessed at.
        raw.sort(key=lambda m: (m.when is not None,
                                m.when or datetime.datetime.min))
    else:
        raw.reverse()   # no dates at all: ESPN shows newest first
    act.moves = raw
    return act


# ---------------------------------------------------------------- free agents
# ESPN's "Add Players" page, printed to PDF or copied to text. Two lines per player:
#
#     Quentin Johnston               FA        ARI   Sun 4:25 PM   10.4  ...  75.0
#     LAC WR
#
# This is the strongest ownership signal available for an ESPN league — every row is a
# player the app itself says is a free agent. It is also PARTIAL: the page is sorted by
# rostered percentage and paginated (18 pages when this was written), so absence proves
# nothing and must fall through to the other rules rather than implying "rostered".
FA_ROW = re.compile(r"^\s*(?P<name>.+?)\s+FA\s+", re.I)
FA_TEAMPOS = re.compile(r"^\s*(?P<team>[A-Z]{2,3})\s+(?P<pos>QB|RB|WR|TE|K|D/ST|DST|DEF)\s*$")

# ---------------------------------------------------------------- the web table
# Copying the same page out of a browser instead of printing it to PDF gives one cell
# per line, and the player cell arrives DOUBLED because ESPN renders the name twice (once
# for the image alt, once visibly):
#
#     De'Zhaun StriblingDe'Zhaun Stribling      <- doubled, the anchor
#     De'Zhaun Stribling
#     SF                                        <- team
#     WR                                        <- position
#     FA                                        <- or "WA (Wed)"
#
# An injury flag lands between the name and the team when there is one ("Q", "IR", "O"),
# so the position is found by scanning rather than by fixed offset.
#
# **FA and WA are not the same thing and the difference is operational.** FA is an
# instant add; WA is a waiver claim that processes on the named day and can be outbid.
# A tool that flattens them tells you to "grab him now" for a player you cannot have
# until Wednesday. They are parsed apart and kept apart.
WEB_DOUBLED = re.compile(r"^(?P<half>.{3,45}?)(?P=half)\s*$")
WEB_POS = {"QB", "RB", "WR", "TE", "K", "D/ST", "DST", "DEF"}
WEB_TEAM = re.compile(r"^[A-Z]{2,3}$")
WEB_STATUS = re.compile(r"^(?P<kind>FA|WA)\b", re.I)

# Trailing designations ESPN appends to the name cell.
FA_FLAG = re.compile(r"\s+(?:Q|O|D|P|IR|SSPD|PUP)\s*$", re.I)


# A pasted list can declare itself exhaustive for a position:
#     # COMPLETE FOR: D/ST, K
# Then absence from it IS proof of ownership for that position, which the paginated
# page-1 export can never be. This exists because the tool recommended the Chargers
# defense while it was rostered: LAC was not on page 1, so it fell through to the ADP
# heuristic, which does not hide late-ADP players. One filtered ESPN screen per
# position closes that hole completely.
COMPLETE_FOR = re.compile(r"^\s*#\s*COMPLETE\s+FOR\s*:\s*(?P<pos>.+?)\s*$", re.I)


@dataclass
class FreeAgents:
    names: set = field(default_factory=set)       # normalized player names
    def_teams: set = field(default_factory=set)   # team codes, for D/ST rows
    complete: set = field(default_factory=set)    # positions the list exhausts
    # Unowned but NOT instantly addable — a waiver claim that processes on a set day.
    # Held apart from `names` so a recommendation can say which one it is.
    on_waivers: set = field(default_factory=set)
    waiver_defs: set = field(default_factory=set)
    rows: int = 0
    source: str = ""

    def availability(self, name_key: str, team: str = "", position: str = "") -> str:
        """"free" (add now), "waivers" (claim), or "" when this list says nothing."""
        isdef = position in {"DEF", "DST", "D/ST"}
        key = (team or "").upper() if isdef else name_key
        if key in (self.waiver_defs if isdef else self.on_waivers):
            return "waivers"
        if key in (self.def_teams if isdef else self.names):
            return "free"
        return ""


def _parse_web_table(lines: list[str], fa) -> int:
    """Rows from a browser copy of the Add Players page. Returns how many it found."""
    from .uploads import normalize_name

    found = 0
    for i, line in enumerate(lines):
        m = WEB_DOUBLED.match(line.strip())
        if not m:
            continue
        name = m.group("half").strip()
        if not name or name.upper() == "PLAYER":
            continue
        # Team, position and availability follow within a few lines; an injury flag can
        # sit between the name and the team, so scan instead of indexing.
        pos = team = status = None
        for j in range(i + 1, min(i + 7, len(lines))):
            cell = lines[j].strip().upper()
            if cell in WEB_POS and pos is None:
                pos = cell
                prev = lines[j - 1].strip().upper()
                team = prev if WEB_TEAM.match(prev) else None
                continue
            if pos is not None:
                sm = WEB_STATUS.match(cell)
                if sm:
                    status = sm.group("kind").upper()
                break
        if not pos or not status:
            continue
        found += 1
        isdef = pos in {"D/ST", "DST", "DEF"}
        if isdef:
            if team:
                (fa.waiver_defs if status == "WA" else fa.def_teams).add(team)
        else:
            key = normalize_name(name)
            (fa.on_waivers if status == "WA" else fa.names).add(key)
    return found


def parse_free_agents(text: str) -> FreeAgents:
    """Read ESPN's free-agent table, printed to PDF or copied out of the browser."""
    from .uploads import normalize_name

    fa = FreeAgents()
    lines = [ln.rstrip() for ln in text.splitlines()]
    for line in lines:
        cm = COMPLETE_FOR.match(line)
        if cm:
            # Only real position tokens. The directive line usually carries a trailing
            # human comment, and splitting the whole thing turns "so absence = rostered"
            # into position names — one of which could one day collide with a real one.
            for tok in re.split(r"[,\s]+", cm.group("pos")):
                tok = tok.strip().upper().rstrip(".")
                if tok in {"D/ST", "DST", "DEF"}:
                    fa.complete.add("DEF")
                elif tok in {"QB", "RB", "WR", "TE", "K"}:
                    fa.complete.add(tok)
    web = _parse_web_table(lines, fa)
    if web:
        fa.rows += web
        return fa
    for i, line in enumerate(lines):
        m = FA_ROW.match(line)
        if not m:
            continue
        name = FA_FLAG.sub("", m.group("name")).strip()
        if not name or name.upper() == "PLAYER":
            continue
        # The team/position cell sits on the following line; a chat overlay or page
        # furniture can land between, so look a little further before giving up.
        pos = team = None
        for j in range(i + 1, min(i + 4, len(lines))):
            tp = FA_TEAMPOS.match(lines[j])
            if tp:
                team, pos = tp.group("team").upper(), tp.group("pos").upper()
                break
        fa.rows += 1
        if pos in {"D/ST", "DST", "DEF"}:
            if team:
                fa.def_teams.add(team)
        else:
            fa.names.add(normalize_name(name))
    return fa


def free_agents_file(league_slug: str) -> Path:
    return ACTIVITY_DIR / f"{league_slug}-freeagents.txt"


def _pdf_to_text(path: Path) -> str | None:
    """Best-effort text out of a printed page. Returns None if it cannot."""
    import shutil
    import subprocess

    exe = shutil.which("pdftotext")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "-layout", str(path), "-"],
                             capture_output=True, timeout=60)
        return out.stdout.decode("utf-8", errors="replace") if out.returncode == 0 else None
    except Exception:
        return None


def week_fa_exports(week: int, weekly_dir=None) -> list[Path]:
    """Any ESPN free-agent export the user dropped into this week's folder.

    Matched on filename because that is how it arrives — an ESPN print keeps a long
    title containing "Add and Research Players" or "Free Agent".
    """
    from .weekly import WEEKLY_DIR, week_dir

    d = week_dir(week, weekly_dir or WEEKLY_DIR)
    if not d.exists():
        return []
    out = []
    for f in sorted(d.iterdir()):
        low = f.name.lower()
        if f.suffix.lower() not in {".pdf", ".txt"}:
            continue
        if "free agent" in low or "freeagent" in low or "add and research" in low \
                or low.startswith("espn fa"):
            out.append(f)
    return out


def load_free_agents(league_slug: str, extra_paths: list[Path] | None = None
                     ) -> tuple[FreeAgents, float | None]:
    """Free agents from `<slug>-freeagents.txt`, or any ESPN PDF handed in.

    A PDF needs `pdftotext` (poppler). When it is missing the caller is told, rather
    than the list silently coming back empty — an empty free-agent list looks exactly
    like "nobody is available", which would quietly suppress every waiver suggestion.
    """
    candidates = [free_agents_file(league_slug)] + list(extra_paths or [])
    # Newest first, because these lists disagree with each other over time and the fresh
    # one is right. Romeo Doubs was a free agent in Monday's print and on waivers in
    # Thursday's copy — somebody dropped him after week 1. A plain union reported him as
    # both, and "free" is the answer that gets a claim rejected.
    candidates = sorted({p for p in candidates if p.exists()},
                        key=lambda p: -p.stat().st_mtime)
    merged, newest, sources = FreeAgents(), None, []
    seen_names: set = set()
    seen_defs: set = set()
    for path in candidates:
        if not path.exists():
            continue
        text = (path.read_text(encoding="utf-8", errors="replace")
                if path.suffix.lower() != ".pdf" else _pdf_to_text(path))
        if not text:
            continue
        fa = parse_free_agents(text)
        if not fa.rows:
            continue
        # Merged, not "largest wins" — a page-1 print and a position-filtered screen
        # each know something the other does not, and picking one throws that away.
        # A player already classified by a fresher list keeps that classification.
        merged.names |= (fa.names - seen_names)
        merged.on_waivers |= (fa.on_waivers - seen_names)
        seen_names |= fa.names | fa.on_waivers
        merged.def_teams |= (fa.def_teams - seen_defs)
        merged.waiver_defs |= (fa.waiver_defs - seen_defs)
        seen_defs |= fa.def_teams | fa.waiver_defs
        merged.complete |= fa.complete
        merged.rows += fa.rows
        sources.append(path.name)
        age = (datetime.datetime.now().timestamp() - path.stat().st_mtime) / 86400
        newest = age if newest is None else min(newest, age)
    merged.source = ", ".join(sources)
    return merged, newest


def activity_file(league_slug: str) -> Path:
    return ACTIVITY_DIR / f"{league_slug}-activity.txt"


def load(league_slug: str, *, season_year: int = SEASON) -> tuple[Activity, float | None]:
    """Parse `leagues/rosters/<slug>-activity.txt`. Returns (activity, age_days)."""
    path = activity_file(league_slug)
    if not path.exists():
        return Activity(), None
    age = (datetime.datetime.now().timestamp() - path.stat().st_mtime) / 86400
    return parse(path.read_text(encoding="utf-8"), season_year=season_year), age


# ------------------------------------------------------- the whole league's rosters
# The strongest ownership source there is, and it retires every inference above it.
#
# ESPN's "League Rosters" page shows all ten teams at once. Transcribed into
# `leagues/rosters/<slug>-league.txt` it gives a COMPLETE ownership map, so "not on
# this list" means free — a fact, where the ADP heuristic was a guess that hid ~128
# players and still offered people rostered in August.
#
# It also records WHO owns each player, which is what the trade board needs and which
# no other ESPN source here has ever supplied.
#
# The file is a transcription, so it is exactly as current as the export it came from.
# `age_days` is reported everywhere it is used for the same reason the manual roster
# file reports its age: a stale ownership map is confidently wrong rather than silent.
LEAGUE_TEAM = re.compile(r"^\s*##\s*(?P<team>.+?)\s*$")
LEAGUE_ROW = re.compile(
    r"^\s*(?P<name>[^|#]+?)\s*\|\s*(?P<team>[A-Z]{2,3})\s+"
    r"(?P<pos>QB|RB|WR|TE|K|D/ST|DST|DEF)\s*$")


@dataclass
class LeagueRosters:
    """Complete ownership for a league with no API."""

    owner_by_name: dict = field(default_factory=dict)   # normalized name -> team
    owner_by_def: dict = field(default_factory=dict)    # NFL team code -> team
    squads: dict = field(default_factory=dict)          # team -> [(name, nfl, pos)]
    source: str = ""

    @property
    def complete(self) -> bool:
        return bool(self.squads)

    def owner(self, name_key: str, nfl_team: str = "", position: str = "") -> str | None:
        if position in {"DEF", "DST", "D/ST"}:
            return self.owner_by_def.get((nfl_team or "").upper())
        return self.owner_by_name.get(name_key)


def league_rosters_file(league_slug: str) -> Path:
    return ACTIVITY_DIR / f"{league_slug}-league.txt"


def load_league_rosters(league_slug: str) -> tuple[LeagueRosters, float | None]:
    """Every roster in the league. Returns (rosters, age_in_days)."""
    from .uploads import normalize_name

    path = league_rosters_file(league_slug)
    if not path.exists():
        return LeagueRosters(), None
    lr = LeagueRosters(source=str(path))
    team = None
    for line in path.read_text(encoding="utf-8").splitlines():
        tm = LEAGUE_TEAM.match(line)
        if tm:
            # Marker first, THEN the record — the header reads "Name (1-0-0) <<< YOU",
            # so stripping the trailing "(...)" first matches nothing and the record
            # survives into the team name.
            team = re.sub(r"\s*<<<.*$", "", tm.group("team")).strip()
            team = re.sub(r"\s*\([\d\-–]+\)\s*$", "", team).strip()
            lr.squads.setdefault(team, [])
            continue
        if team is None or line.lstrip().startswith("#"):
            continue
        rm = LEAGUE_ROW.match(line)
        if not rm:
            continue
        name = rm.group("name").strip()
        nfl, pos = rm.group("team").upper(), rm.group("pos").upper()
        pos = "DEF" if pos in {"D/ST", "DST"} else pos
        lr.squads[team].append((name, nfl, pos))
        if pos == "DEF":
            lr.owner_by_def[nfl] = team
        else:
            lr.owner_by_name[normalize_name(name)] = team
    age = (datetime.datetime.now().timestamp() - path.stat().st_mtime) / 86400
    return lr, age


# ---------------------------------------------------------------------------------------
# League Rosters, pasted as text
#
# Selecting ESPN's League Rosters page and copying it gives one cell per line: the team
# name, its record on its own line ("(4-1-0)"), then per player SLOT, the name DOUBLED
# (ESPN renders it twice, as on the free-agent page), the name again, an optional injury
# flag, NFL team, position and how he was acquired. An open slot reads "Empty".
#
# This replaces reading the page as an image. The week-5 PDF had to be cropped team by
# team and read by eye, and each bottom-row team was split across a page break. Text
# cannot be misread that way.
# ---------------------------------------------------------------------------------------

PASTE_RECORD = re.compile(r"^\((?P<rec>\d+-\d+-\d+)\)$")
PASTE_SLOTS = {"QB", "RB", "WR", "TE", "FLEX", "D/ST", "K", "BENCH", "OP", "IR",
               "RB/WR", "WR/TE", "RB/WR/TE"}
PASTE_FLAGS = {"Q", "O", "D", "IR", "DTD", "SSPD", "NA", "P", "SUSP", "PUP"}


@dataclass
class PastedPlayer:
    name: str
    nfl: str
    pos: str
    status: str = ""


def parse_league_rosters_paste(text: str) -> list[tuple[str, str, list[PastedPlayer]]]:
    """[(team, record, players)] from a copy of ESPN's League Rosters page."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    teams: list[tuple[str, str, list[PastedPlayer]]] = []
    i = 0
    while i < len(lines):
        if i + 1 < len(lines) and PASTE_RECORD.match(lines[i + 1]):
            teams.append((lines[i], PASTE_RECORD.match(lines[i + 1]).group("rec"), []))
            i += 2
            continue
        if teams and lines[i].upper() in PASTE_SLOTS and i + 1 < len(lines):
            nxt = lines[i + 1]
            if nxt.upper() == "EMPTY":
                i += 2
                continue
            m = WEB_DOUBLED.match(nxt)
            if m:
                name, status, nfl, pos = m.group("half").strip(), "", None, None
                j = i + 2
                if j < len(lines) and lines[j] == name:
                    j += 1
                if j < len(lines) and lines[j].upper() in PASTE_FLAGS:
                    status = lines[j].upper()
                    j += 1
                if j + 1 < len(lines) and WEB_TEAM.match(lines[j]):
                    nfl = lines[j]
                    pos = lines[j + 1].split(",")[0].strip().upper()
                if nfl and pos in WEB_POS:
                    teams[-1][2].append(PastedPlayer(name, nfl, pos, status))
                    i = j + 2
                    continue
        i += 1
    return teams


def render_league_rosters(teams, header: str, me: str | None) -> str:
    """The <slug>-league.txt body for parsed teams, under the existing header."""
    out = [header.rstrip("\n"), ""]
    for name, rec, players in teams:
        out.append(f"## {name} ({rec})" + ("  <<< YOU" if name == me else ""))
        for p in players:
            pos = "DST" if p.pos in {"D/ST", "DEF"} else p.pos
            out.append(f"{p.name} | {p.nfl} {pos}")
        out.append("")
    return "\n".join(out).rstrip("\n") + "\n"
