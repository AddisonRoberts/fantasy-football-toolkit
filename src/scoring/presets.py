"""Scoring presets for leagues this project cannot read automatically.

A Sleeper league needs none of this — its 46 scoring keys come back live from the league
id, exactly. This exists for ESPN, Yahoo and anywhere else whose settings have to be
entered by hand.

## A preset is a starting point, never an answer

Rule 2: *"Do not default to standard PPR. 'Standard' is not a fact about any of these
leagues."* PPR, Half and Standard differ in exactly **one** key — `rec` at 1.0 / 0.5 /
0.0 — and that is rarely the setting that decides a draft. All three leagues in this
project are full PPR and still produce very different boards, because the variance lives
elsewhere: 6-point versus 4-point passing touchdowns, interceptions at -1 / -2 / -3, and
a half point per rushing first down that moves running backs 50-75 ranking spots.

So a preset gets a new user most of the way and silently wrong on the part that changes
their picks. Every ruleset built here is therefore marked `entered_by_hand`, and the
front end shows a banner saying these values were typed rather than read from the
platform — the same discipline the scoring overrides carry, and for the same reason: a
claim the authoritative source has not confirmed must never look like one it has.

**Best Ball is not a scoring system.** It is a format: no weekly lineup decisions, an
auto-optimal lineup, and therefore no bye-week penalty and free variance. It changes
strategy, not `rec` or `pass_td`, so it is deliberately absent from these presets.
"""

from __future__ import annotations

import json
from pathlib import Path

USER_SCORING_DIR = Path(".cache/user_scoring")

# Conventions nearly every redraft league shares. Keys are Sleeper's, because that is the
# namespace the projection feed uses and therefore the one the dot product needs.
BASE: dict[str, float] = {
    "pass_yd": 0.04, "pass_td": 4, "pass_int": -2, "pass_2pt": 2,
    "rush_yd": 0.1, "rush_td": 6, "rush_2pt": 2,
    "rec_yd": 0.1, "rec_td": 6, "rec_2pt": 2,
    "fum_lost": -2,
    # Kicking
    "xpm": 1, "xpmiss": -1,
    "fgm_0_19": 3, "fgm_20_29": 3, "fgm_30_39": 3, "fgm_40_49": 4, "fgm_50p": 5,
    "fgmiss": -1,
    # Defence / special teams
    "sack": 1, "int": 2, "fum_rec": 2, "safe": 2, "blk_kick": 2,
    "def_td": 6, "def_st_td": 6, "st_td": 6,
    "pts_allow_0": 10, "pts_allow_1_6": 7, "pts_allow_7_13": 4,
    "pts_allow_14_20": 1, "pts_allow_21_27": 0, "pts_allow_28_34": -1,
    "pts_allow_35p": -4,
}

RECEPTION = {"standard": 0.0, "half": 0.5, "ppr": 1.0}

PRESETS = [
    {"id": "ppr", "name": "Full PPR", "detail": "1 point per reception"},
    {"id": "half", "name": "Half PPR", "detail": "0.5 per reception"},
    {"id": "standard", "name": "Standard", "detail": "no points per reception"},
]

# The settings that actually move a board, offered as explicit choices rather than buried
# in a 46-row table. Each maps to real Sleeper keys.
OPTIONS = [
    {"id": "pass_td", "label": "Passing TD", "choices": [4, 6], "default": 4,
     "note": "6 is common and materially raises quarterback value"},
    {"id": "pass_int", "label": "Interception thrown", "choices": [-1, -2, -3],
     "default": -2, "note": "varies more than people expect"},
    {"id": "te_premium", "label": "TE premium", "choices": [0, 0.5, 1.0], "default": 0,
     "note": "extra points per tight-end reception, on top of the PPR setting"},
    {"id": "rush_fd", "label": "Points per rushing first down", "choices": [0, 0.5, 1.0],
     "default": 0, "note": "rare, and it moves running backs enormously"},
    {"id": "rec_fd", "label": "Points per receiving first down", "choices": [0, 0.5, 1.0],
     "default": 0},
    {"id": "bonus_rec_te", "label": "(alias of TE premium)", "choices": [], "default": 0,
     "hidden": True},
]


def build(reception: str = "ppr", options: dict | None = None) -> dict[str, float]:
    """A full ruleset in Sleeper's stat namespace from a preset plus explicit options."""
    if reception not in RECEPTION:
        raise ValueError(f"unknown reception preset {reception!r}; "
                         f"expected one of {sorted(RECEPTION)}")
    rules = dict(BASE)
    rules["rec"] = RECEPTION[reception]

    o = dict(options or {})
    for key in ("pass_td", "pass_int", "rush_fd", "rec_fd"):
        if key in o and o[key] not in (None, ""):
            rules[key] = float(o[key])
    # Sleeper expresses a TE premium as a per-reception bonus for the position.
    te = o.get("te_premium")
    if te:
        rules["bonus_rec_te"] = float(te)
    return {k: float(v) for k, v in rules.items()}


def save(slug: str, rules: dict[str, float], meta: dict | None = None) -> Path:
    USER_SCORING_DIR.mkdir(parents=True, exist_ok=True)
    path = USER_SCORING_DIR / f"{slug}.json"
    payload = {
        "_comment": [
            "Entered by hand through the web UI, NOT read from a fantasy platform.",
            "Every board built from this is only as correct as these values, so the UI",
            "shows a banner saying so. Verify against your league settings page.",
        ],
        "_entered_by_hand": True,
        **{k: v for k, v in sorted(rules.items())},
    }
    if meta:
        payload["_meta"] = meta
    path.write_text(json.dumps(payload, indent=2) + "\n")
    return path


def load(slug: str) -> dict | None:
    try:
        return json.loads((USER_SCORING_DIR / f"{slug}.json").read_text())
    except Exception:
        return None


def delete(slug: str) -> bool:
    p = USER_SCORING_DIR / f"{slug}.json"
    if p.exists():
        p.unlink()
        return True
    return False
