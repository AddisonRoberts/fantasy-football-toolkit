"""Numeric metrics parsed out of the FantasyPros analyst notes.

The `…Rankings w: NOTES.csv` export carries a paragraph of analyst prose for 257 players.
Buried in that prose are **Fantasy Points Data** metrics — yards per route run, target
share, first-read share — which are a paid product elsewhere and are free here because
someone typed them into a sentence.

They are worth having. Target share and YPRR describe *opportunity and efficiency
separately*, which is exactly the split that `EFF` (actual vs expected points) can only
gesture at in aggregate.

## The extraction is deliberately conservative

Prose is not a table, and the failure mode here is silent and bad: reporting a
conditional split as if it were a season figure. These all appear in the real file:

- **Conditional** — "With Lamb, Pickens had a 20.2% target share … Without Lamb, those
  numbers jumped to a 23.6% target share"
- **Partial season** — "In Weeks 1-10, Gibbs had a 12.7% target share"; "In Weeks 11-18"
- **A different season** — "During that season, he was seventh in…"
- **Anaphoric** — the window is set in one sentence and the numbers arrive in a later
  one: "Last year, in Weeks 16-19 … During that stretch … **In those four games**, he had
  a 28.9% target share." Parker Washington's four-game sample read as a season line until
  the back-reference phrases were treated as qualifiers in their own right.
- **College, not NFL** — "averaging an uninspiring 1.62 yards per route run" reads as a
  season line until you notice the clause says "last year as a junior". Rookies are the
  players with no NFL usage to cite, so they are exactly the ones whose notes reach for
  college numbers — and a college YPRR next to an NFL YPRR in the same column is a
  straight category error. Found while testing whether these metrics could feed the
  upside model: three of the four covered candidates turned out to be college figures.

  Regex alone does not catch these — "Stowers had a 27% target rate last year" names no
  school. But **a rookie cannot have 2025 NFL production**, so for a known rookie every
  one of these metrics is college by logical necessity. Pass `rookies=` to `load()` and
  that constraint is applied directly, which is stronger than any phrasing heuristic.
- **Near-miss metric names** — "target per route run", "first downs per route run" and
  "yards per route run" are three different statistics whose names overlap heavily.

So every number is captured **with the clause it came from**. A value whose sentence
carries a qualifier is stored in `qualified` and is *never* returned by `season()`.
A metric with two or more competing unqualified values is dropped as ambiguous rather
than guessed at. Longest metric name wins, so the near-misses cannot be conflated.

The result is fewer numbers than the prose appears to contain. That is the intent — a
wrong target share looks exactly like a right one on a board.

Rank statements ("18th in yards per route run") are kept separately in `ranks`, because a
rank without a value is still informative and a rank is not a value.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path

UPLOAD_DIR = Path("Uploaded-Rankings")

# Ordinal words as they actually appear in the notes.
_ORDINALS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6,
    "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10, "eleventh": 11, "twelfth": 12,
    "thirteenth": 13, "fourteenth": 14, "fifteenth": 15, "sixteenth": 16,
    "seventeenth": 17, "eighteenth": 18, "nineteenth": 19, "twentieth": 20,
}
_ORD_RE = r"(?:\d{1,3}(?:st|nd|rd|th)|" + "|".join(_ORDINALS) + r")"

# Metric name -> regex for the name itself. Order matters: the longest, most specific
# name must be tried first so "first downs per route run" and "target per route run" are
# never swallowed by "yards per route run".
METRICS: list[tuple[str, str]] = [
    ("first_downs_per_route_run", r"first downs? per route run"),
    ("targets_per_route_run",     r"targets? per route run(?: rate)?"),
    ("yards_per_route_run",       r"yards per route run"),
    ("first_read_share",          r"first[- ]read share"),
    ("target_share",              r"target share"),
    ("rec_yards_per_game",        r"receiving yards per game"),
    ("snap_share",                r"snap share"),
    ("route_win_rate",            r"route win rate"),
    ("missed_tackles_forced",     r"missed tackles forced"),
    ("explosive_run_rate",        r"explosive run rate"),
]

# Percentages belong to these; the rest are plain decimals.
_PCT_METRICS = {"first_read_share", "target_share", "snap_share", "route_win_rate",
                "explosive_run_rate"}

# A clause carrying any of these describes a *subset* of the season, not the season.
# Reporting one of these as a season figure is the specific error this guards against.
_QUALIFIERS = [
    (r"\bwith(?:out)? [A-Z][a-z]+", "conditional on a teammate"),
    (r"\bin weeks? \d+\s*[-–]\s*\d+", "partial season (week range)"),
    (r"\bweeks? \d+\s*[-–]\s*\d+", "partial season (week range)"),
    (r"\b(?:after|before|from|since) week \d+", "partial season"),
    # Allow words between the count and the noun: "in his first four NFL games".
    (r"\bin his (?:final|last|first) [\w\s]{0,14}?(?:games?|starts?|contests?|outings?)\b",
     "partial season"),
    (r"\bover his (?:final|last|first) \w+", "partial season"),
    (r"\bduring that season\b", "a different season"),
    (r"\b(?:in|during) (?:his )?(?:20\d\d)\b", "a different season"),
    (r"\bas a rookie\b", "rookie season, not last season"),
    (r"\bin the playoffs?\b", "playoffs only"),
    # College production, which does not belong in the same column as NFL production.
    (r"\bas a (?:true )?(?:freshman|sophomore|junior|senior)\b", "college, not NFL"),
    (r"\b(?:in|during) college\b|\bcollegiate\b|\bin the ncaa\b", "college, not NFL"),
    (r"\b(?:fbs|ncaa|power[- ]?(?:five|4|5)|big ten|sec|acc|big 12|pac[- ]?12)\b",
     "college, not NFL"),
    (r"\bat (?:alabama|georgia|ohio state|lsu|texas|oregon|michigan|clemson|notre dame)\b",
     "college, not NFL"),
    (r"\bfinal (?:collegiate|college) season\b", "college, not NFL"),
    # Back-references. The window was established in an earlier sentence, so the clause
    # holding the numbers looks unconditional on its own. These phrases ARE the marker
    # that a subset is still in view.
    # "In those contests", "in those outings", "in those four games" — the noun varies,
    # the back-reference does not.
    (r"\bin those \b", "partial season (back-reference)"),
    (r"\b(?:during|over|in) th(?:at|is) (?:stretch|span|period|time|window|run)\b",
     "partial season (back-reference)"),
    (r"\bthose numbers\b", "partial season (back-reference)"),
    (r"\bin th(?:at|ose) (?:four|five|six|seven|eight|nine|ten|\d+)\b",
     "partial season (back-reference)"),
    (r"\bwhen \w+", "conditional"),
    # "didn't eclipse a 60% snap share until Week 4" is a threshold he MISSED, not his
    # snap share. Caught in audit against the source clause; a value like this reads as
    # perfectly ordinary once it is on a board.
    (r"\b(?:didn't|did not|never|failed to|hasn't|has not|couldn't|could not)\b",
     "negated — a threshold not met"),
    (r"\b(?:at least|more than|less than|fewer than|below|under|north of|upwards of)\b",
     "threshold, not an actual value"),
    (r"\buntil week \d", "threshold, not an actual value"),
    (r"\bif he\b|\bshould he\b|\bcould (?:see|post|put up)\b", "hypothetical"),
    (r"\bproject(?:ed|ion)", "projection, not actual"),
]


@dataclass
class NoteMetrics:
    name: str
    position: str
    rank: int | None = None
    text: str = ""
    values: dict[str, float] = field(default_factory=dict)
    ranks: dict[str, int] = field(default_factory=dict)
    # metric -> [(value, qualifier reason, clause)] — real numbers, wrong denominator.
    qualified: dict[str, list[tuple[float, str, str]]] = field(default_factory=dict)
    ambiguous: set[str] = field(default_factory=set)

    def season(self, metric: str) -> float | None:
        """The season-long value, or None. Never returns a qualified figure."""
        return self.values.get(metric)

    def note_for(self, metric: str) -> str | None:
        """Why a metric is absent, when it is absent for an interesting reason."""
        if metric in self.values:
            return None
        if metric in self.ambiguous:
            return "multiple conflicting values in the note"
        q = self.qualified.get(metric)
        if q:
            return f"only as {q[0][1]}: {q[0][0]}"
        return None


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]


def _qualifier(clause: str) -> str | None:
    for pat, why in _QUALIFIERS:
        if re.search(pat, clause, re.I):
            return why
    return None


def _to_rank(tok: str) -> int | None:
    tok = tok.lower().strip()
    if tok in _ORDINALS:
        return _ORDINALS[tok]
    m = re.match(r"(\d{1,3})(?:st|nd|rd|th)", tok)
    return int(m.group(1)) if m else None


def _plausible(metric: str, val: float) -> bool:
    """Reject parses that cannot be the metric — a cheap guard against stray numbers."""
    if metric in _PCT_METRICS:
        return 0.0 < val <= 100.0
    if metric in {"yards_per_route_run", "first_downs_per_route_run",
                  "targets_per_route_run"}:
        return 0.0 < val < 10.0
    if metric == "rec_yards_per_game":
        return 0.0 < val < 200.0
    return val > 0


def parse_note(name: str, position: str, text: str, rank: int | None = None) -> NoteMetrics:
    out = NoteMetrics(name=name, position=position, rank=rank, text=text)
    found: dict[str, list[tuple[float, str | None, str]]] = {}

    for sentence in _sentences(text):
        # Split on clause boundaries so "With Lamb, X … Without Lamb, Y" is two contexts.
        for clause in re.split(r",(?=\s*(?:and\s+)?(?:with|without|while|in|during)\b)|;", sentence):
            why = _qualifier(clause) or _qualifier(sentence)
            for metric, pat in METRICS:
                # postfix: "18th in yards per route run (2.30)" / "2.28 yards per route run (15th)"
                for m in re.finditer(
                    rf"(?:(?P<rk>{_ORD_RE})\s+in\s+)?{pat}\s*\(\s*(?P<v>\d+(?:\.\d+)?)\s*%?",
                    clause, re.I,
                ):
                    found.setdefault(metric, []).append(
                        (float(m.group("v")), why, clause.strip()))
                    if m.group("rk") and not why:
                        out.ranks.setdefault(metric, _to_rank(m.group("rk")))
                # prefix: "a 24.8% target share", "2.51 yards per route run"
                for m in re.finditer(
                    rf"(?P<v>\d+(?:\.\d+)?)\s*%?\s+{pat}", clause, re.I,
                ):
                    found.setdefault(metric, []).append(
                        (float(m.group("v")), why, clause.strip()))
                # rank with no value: "12th in yards per route run"
                for m in re.finditer(rf"(?P<rk>{_ORD_RE})\s+in\s+{pat}", clause, re.I):
                    if not why:
                        r = _to_rank(m.group("rk"))
                        if r:
                            out.ranks.setdefault(metric, r)
                # trailing rank: "(15th)" right after the metric
                for m in re.finditer(rf"{pat}\s*\(\s*(?P<rk>{_ORD_RE})\s*\)", clause, re.I):
                    if not why:
                        r = _to_rank(m.group("rk"))
                        if r:
                            out.ranks.setdefault(metric, r)

    for metric, hits in found.items():
        clean = {v for v, why, _ in hits if why is None and _plausible(metric, v)}
        dirty = [(v, why, cl) for v, why, cl in hits
                 if why is not None and _plausible(metric, v)]
        if len(clean) == 1:
            out.values[metric] = clean.pop()
        elif len(clean) > 1:
            # Two unqualified numbers for one metric means the sentence structure beat
            # the parser. Guessing here is how a wrong number reaches a board.
            out.ambiguous.add(metric)
        if dirty:
            out.qualified[metric] = dirty
    return out


def load(path: Path | None = None, rookies: set[str] | None = None,
         normalize=None) -> dict[str, NoteMetrics]:
    """Parse the notes export. Keyed by raw player name.

    `rookies` is a set of player names with no NFL snaps. Any metric attributed to them
    is college production by necessity, whatever the sentence says, so it is withheld
    rather than reported alongside NFL figures.
    """
    if path is None:
        cands = sorted(UPLOAD_DIR.glob("*NOTES*.csv"))
        if not cands:
            raise FileNotFoundError(
                f"No '*NOTES*.csv' in {UPLOAD_DIR}/. Export the FantasyPros draft "
                "rankings with the notes column included."
            )
        path = cands[-1]

    out: dict[str, NoteMetrics] = {}
    with open(path, encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    if not rows or "NOTES" not in rows[0]:
        raise ValueError(
            f"{path.name} has no NOTES column (found {list(rows[0].keys()) if rows else []}). "
            "This is the wrong export — parsing it would silently yield no metrics."
        )
    rk_keys = {normalize(x) for x in rookies} if (rookies and normalize) else set()
    for r in rows:
        text = (r.get("NOTES") or "").strip()
        if not text:
            continue
        name = (r.get("PLAYER NAME") or "").strip()
        # Normalise the curly punctuation the export uses, so regexes see plain ASCII.
        text = text.replace("’", "'").replace("‘", "'")
        rk = r.get("RK", "").strip().strip('"')
        parsed = parse_note(
            name,
            (r.get("POS") or "").strip().strip('"').rstrip("0123456789"),
            text,
            int(rk) if rk.isdigit() else None,
        )
        if rk_keys and normalize(name) in rk_keys and parsed.values:
            # No NFL snaps means no NFL rate stats. Move them, don't drop them — the
            # number is real and still worth seeing, just not in an NFL column.
            for mk, v in list(parsed.values.items()):
                parsed.qualified.setdefault(mk, []).insert(
                    0, (v, "college, not NFL (rookie — no NFL snaps)", ""))
            parsed.values.clear()
        out[name] = parsed
    return out


def citation(path: Path | None = None) -> str:
    if path is None:
        cands = sorted(UPLOAD_DIR.glob("*NOTES*.csv"))
        path = cands[-1] if cands else None
    return f"FantasyPros analyst notes ({path.name})" if path else "FantasyPros notes"
