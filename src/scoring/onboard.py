"""Derive a league config from a Sleeper URL, so a new user need not hand-write one.

The three leagues in `leagues/` were assembled by interview, screenshots and hand
translation. That is fine for three leagues you own and impossible for anyone else. For a
**Sleeper** league none of it is necessary: `GET /league/{id}` returns scoring settings,
roster slots and team count, and the draft endpoints give the draft id and your slot. This
module turns a pasted URL into the same config shape the rest of the project already reads.

ESPN cannot work this way and is not pretended to. Reading a private ESPN league needs
account cookies, which this project will not handle, so an ESPN user configures the league
by hand and drafts in copy-paste mode — exactly as the owner of this repo does.

## Additive by construction

Derived leagues are written to an **overlay** (`.cache/user_leagues.json`), never to
`leagues/leagues.json`. On a slug collision the curated file wins. With no overlay present
the behaviour is byte-identical to before, which matters because the owner has three real
drafts imminent and this feature must not be able to disturb them.

## What is derived vs what must be asked

Derived: name, team count, roster slots, scoring settings (live, so no translation step),
draft id, draft type, rounds, and — when the username is known — the draft slot.

Asked: the username, because Sleeper's league payload does not say which team is yours.
Everything else follows from it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

OVERLAY = Path(".cache/user_leagues.json")

# Sleeper league URLs look like https://sleeper.com/leagues/<id>/... and draft URLs like
# https://sleeper.com/draft/nfl/<id>. Both ids are long numeric strings.
ID_RE = re.compile(r"(\d{15,25})")

RESERVED: set[str] = set()  # slugs a derived league may not take


def parse_league_id(text: str) -> str | None:
    m = ID_RE.search(text or "")
    return m.group(1) if m else None


def slugify(name: str, taken: set[str]) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (name or "league").lower()).strip("-") or "league"
    s = s[:40]
    if s not in taken:
        return s
    i = 2
    while f"{s}-{i}" in taken:
        i += 1
    return f"{s}-{i}"


def load_overlay() -> dict[str, dict[str, Any]]:
    try:
        return json.loads(OVERLAY.read_text())
    except Exception:
        return {}


def save_overlay(d: dict[str, dict[str, Any]]) -> None:
    OVERLAY.parent.mkdir(parents=True, exist_ok=True)
    OVERLAY.write_text(json.dumps(d, indent=2) + "\n")


def derive(client, league_id: str, username: str = "") -> dict[str, Any]:
    """Build a config from live Sleeper data. Raises with a readable message on failure."""
    from sleeper.client import SleeperError

    try:
        lg = client.league(league_id, ttl=0).payload
    except Exception as e:
        raise SleeperError(f"could not read Sleeper league {league_id}: {e}") from e
    if not isinstance(lg, dict) or not lg.get("league_id"):
        raise SleeperError(
            f"{league_id} is not a readable Sleeper league. Paste the URL from your "
            "league page, e.g. https://sleeper.com/leagues/1234567890123456789/"
        )

    settings = lg.get("settings") or {}
    cfg: dict[str, Any] = {
        "name": lg.get("name") or f"Sleeper {league_id}",
        "sleeper_name": lg.get("name"),
        "platform": "sleeper",
        "league_id": str(lg["league_id"]),
        "previous_league_id": lg.get("previous_league_id"),
        "season": lg.get("season"),
        "teams": lg.get("total_rosters"),
        "roster_positions": lg.get("roster_positions") or [],
        "source": "derived from Sleeper",
    }

    # max_keepers > 1 is a real keeper league; == 1 is Sleeper's inert default, which is
    # the trap the owner's two leagues both sit in. Report it, do not interpret it.
    mk = settings.get("max_keepers")
    cfg["format"] = ("keeper" if (mk or 0) > 1 else "redraft")
    if mk == 1:
        cfg["format_note"] = ("Sleeper reports max_keepers:1, which is its inert default. "
                              "Confirm whether keepers are actually used.")

    # Draft: id, type, rounds, and the slot if we can identify the user.
    try:
        drafts = client.drafts(league_id, ttl=0).payload or []
    except Exception:
        drafts = []
    if drafts:
        d = drafts[0]
        cfg["draft_id"] = d.get("draft_id")
        cfg["draft_type"] = d.get("type")
        cfg["draft_rounds"] = (d.get("settings") or {}).get("rounds")
        st = d.get("start_time")
        if st:
            cfg["draft_start_time_ms"] = st
        if username:
            slot = _slot_for(client, d, username)
            if slot:
                cfg["draft_slot"] = slot
    if username:
        cfg["my_username"] = username
        team = _team_name(client, league_id, username)
        if team:
            cfg["my_team_name"] = team

    cfg["unknown"] = [k for k in ("draft_slot", "my_username") if not cfg.get(k)]
    return cfg


def _user_id(client, league_id: str, username: str) -> str | None:
    try:
        for u in client.users(league_id, ttl=0).payload or []:
            if (u.get("display_name") or "").lower() == username.strip().lower():
                return u.get("user_id")
    except Exception:
        pass
    return None


def _team_name(client, league_id: str, username: str) -> str | None:
    try:
        for u in client.users(league_id, ttl=0).payload or []:
            if (u.get("display_name") or "").lower() == username.strip().lower():
                return (u.get("metadata") or {}).get("team_name") or u.get("display_name")
    except Exception:
        pass
    return None


def _slot_for(client, draft: dict, username: str) -> int | None:
    """Draft slot from `draft_order`, which maps user_id -> slot."""
    order = draft.get("draft_order") or {}
    if not order:
        return None
    uid = _user_id(client, draft.get("league_id", ""), username)
    if uid and str(uid) in {str(k) for k in order}:
        for k, v in order.items():
            if str(k) == str(uid):
                try:
                    return int(v)
                except (TypeError, ValueError):
                    return None
    return None


def add(client, url_or_id: str, username: str = "") -> tuple[str, dict[str, Any]]:
    """Derive and persist. Returns (slug, config)."""
    from sleeper.client import SleeperError, load_leagues

    league_id = parse_league_id(url_or_id)
    if not league_id:
        raise SleeperError(
            "No Sleeper league id found in that text. Paste the URL from your league "
            "page, e.g. https://sleeper.com/leagues/1234567890123456789/"
        )
    cfg = derive(client, league_id, username)

    overlay = load_overlay()
    try:
        curated = set(load_leagues())
    except Exception:
        curated = set(RESERVED)

    # Same league added twice keeps its slug rather than accumulating duplicates.
    for slug, existing in overlay.items():
        if existing.get("league_id") == cfg["league_id"]:
            overlay[slug] = {**existing, **cfg}
            save_overlay(overlay)
            return slug, overlay[slug]

    slug = slugify(cfg["name"], curated | set(overlay))
    overlay[slug] = cfg
    save_overlay(overlay)
    return slug, cfg


def add_manual(name: str, teams: int, roster_positions: list[str],
               reception: str, options: dict, slot: int | None = None,
               rounds: int | None = None) -> tuple[str, dict]:
    """Create a non-Sleeper league from a preset plus explicit options.

    The scoring is written to `.cache/user_scoring/<slug>.json` and flagged as
    hand-entered, because it is a claim no platform has confirmed.
    """
    from sleeper.client import SleeperError, load_leagues
    from scoring import presets

    name = (name or "").strip()
    if not name:
        raise SleeperError("give the league a name")
    roster_positions = [p.strip().upper() for p in roster_positions if p.strip()]
    if not roster_positions:
        raise SleeperError("the roster needs at least one slot")
    try:
        teams = int(teams)
    except (TypeError, ValueError):
        raise SleeperError("teams must be a number")
    if not 2 <= teams <= 32:
        raise SleeperError("teams must be between 2 and 32")

    rules = presets.build(reception, options)

    overlay = load_overlay()
    try:
        curated = set(load_leagues())
    except Exception:
        curated = set(RESERVED)
    slug = slugify(name, curated | set(overlay))

    presets.save(slug, rules, meta={"reception": reception, "options": options or {},
                                    "name": name})
    cfg = {
        "name": name,
        "platform": "manual",
        "teams": teams,
        "roster_positions": roster_positions,
        "draft_rounds": int(rounds) if rounds else len(roster_positions),
        "format": "redraft",
        "scoring_entered_by_hand": True,
        "source": "entered by hand",
    }
    if slot:
        cfg["draft_slot"] = int(slot)
    overlay[slug] = cfg
    save_overlay(overlay)
    return slug, cfg


def remove(slug: str) -> bool:
    """Only overlay leagues can be removed; the curated ones are not ours to delete."""
    overlay = load_overlay()
    if slug in overlay:
        del overlay[slug]
        save_overlay(overlay)
        from scoring import presets
        presets.delete(slug)   # hand-entered scoring goes with its league
        return True
    return False
