"""Draft-night web UI — a second front end over the same engine.

This exists for one measured reason. Every CLI invocation pays **3.85s** of interpreter
start plus board build; a warm process re-renders in **0.011s**. That is 347x, and it is
not cosmetic: an ESPN draft clock has run out on a real pick in this project before.

Nothing here computes anything about football. `scoring.vor`, `scoring.advice`,
`scoring.live`, `scoring.upside` and `scoring.strategy` are print-free libraries that
return objects; this module holds them warm and serves JSON. The CLI stays exactly as it
is, and remains the fallback on draft night.

## Clipboard

A container cannot read the host clipboard, and that is a security boundary rather than a
Docker quirk to work around. The watcher therefore stays **on the host** (`./clipwatch`)
and POSTs to `/api/feed` on change. The zero-keystroke flow is preserved: copy in ESPN,
the board updates. The browser also accepts a direct paste, so the UI works even with no
watcher running.

## Provenance (Rule 4)

Every board the CLI prints carries its sources and their ages. The first cut of this
server dropped that, which is a real regression rather than a cosmetic one: on 2026-08-26
the Winks and 4for4 exports will be 22 days old, the CLI would say so, and a silent web
page would show the same numbers as though they were fresh. `/api/sources` restores it,
and a stale export raises a banner rather than a footnote.

## Surviving a restart

`restart: unless-stopped` means Docker will bring this back automatically, which is right
for draft night — but the session lived only in memory, so a restart mid-draft dropped the
league, slot and draft id and left the operator re-configuring under a 60-second clock.
The session *config* is therefore written to `.cache/session.json` (a mounted volume) and
restored on boot. For a Sleeper draft that is full recovery: the picks are re-pulled and
nothing is lost. For an ESPN draft it restores the league and slot, and the next clipboard
copy rebuilds the rest — which is exactly the stateless path the feed already uses.

Picks themselves are deliberately NOT persisted. They are derivable from the source every
time, and a cached roster that disagrees with the draft is worse than no roster.

## Adding your own league

`POST /api/leagues/add` takes a pasted Sleeper URL and derives the whole config — scoring,
roster slots, team count, draft id, and the draft slot when a username is given. Verified
against the owner's curated League A entry: the derived league builds a **byte-identical**
board for the top 60, so self-serve is not a degraded path.

Derived leagues live in an overlay under the curated ones and can be deleted; the curated
three cannot be, and win any slug collision. ESPN is not offered here — reading a private
ESPN league needs account cookies this project will not handle.

## State

One session, because one person drafts at a time. Sleeper polls in a background task;
ESPN arrives by POST. Both rebuild `DraftState` **from scratch** on every update via the
shared `live.apply_espn_feed` / `live.apply_sleeper_picks` — the statelessness that fixed
mid-draft drift is preserved rather than reinvented here.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse

from scoring.__main__ import _vor_for, _override_banner
from scoring.advice import STREAMING, lineup_total, position_cap, suggest
from scoring.live import (DraftState, apply_espn_feed, apply_sleeper_picks, available,
                          falling_players, is_espn_metadata_only, live_vona,
                          positional_edge, tier_status)
from scoring.uploads import normalize_name
from scoring.vor import FLEX_SLOTS
from sleeper.client import SleeperClient

STATIC = Path(__file__).parent / "static"
SESSION_FILE = Path(".cache/session.json")
SLEEPER_DRAFT_RE = re.compile(r"(\d{15,25})")


@dataclass
class Board:
    rows: list
    levels: dict
    teams: int
    rounds: int
    roster_positions: list
    by_id: dict = field(default_factory=dict)


@dataclass
class Session:
    league: str | None = None
    slot: int | None = None
    mode: str = "idle"           # idle | sleeper | espn
    draft_id: str | None = None
    state: DraftState | None = None
    unmatched: list = field(default_factory=list)
    last_update: float = 0.0
    note: str = ""


class Hub:
    """Boards held warm, plus the single draft session and its subscribers."""

    def __init__(self) -> None:
        self.client = SleeperClient()
        self.boards: dict[str, Board] = {}
        self.session = Session()
        self.subscribers: set[asyncio.Queue] = set()
        self.lock = asyncio.Lock()

    def board(self, league: str) -> Board:
        if league not in self.boards:
            rows, levels, teams, rounds, rp = _vor_for(self.client, league, None)
            self.boards[league] = Board(
                rows, levels, teams, rounds, rp,
                by_id={str(r.player.player_id): r for r in rows},
            )
        return self.boards[league]

    def fresh_state(self, league: str, slot: int) -> DraftState:
        b = self.board(league)
        st = DraftState(teams=b.teams, rounds=b.rounds, my_slot=slot,
                        roster_positions=b.roster_positions)
        st.levels = b.levels
        return st

    async def publish(self) -> None:
        payload = json.dumps(snapshot(self))
        for q in list(self.subscribers):
            try:
                q.put_nowait(payload)
            except asyncio.QueueFull:
                pass


hub = Hub()


def _player_json(r, *, upside_min: float = 25.0) -> dict:
    up = getattr(r, "upside", None)
    return {
        "name": r.name,
        "pos": r.position,
        "team": r.player.team,
        "vor": round(r.vor, 1),
        "vor_rank": r.vor_rank,
        "points": round(r.points, 1),
        "adp": round(r.adp) if r.adp else None,
        "tier": r.tier,
        "bye": r.bye,
        "injury": (round(r.sharks.injury_risk) if r.sharks and r.sharks.injury_risk
                   is not None else None),
        "cv": (round(r.vol.cv * 100) if r.vol and r.vol.cv else None),
        "eff": (round(r.signal.efficiency) if r.signal and r.signal.efficiency
                is not None else None),
        "flag": (r.signal.regression_flag if r.signal else "") or "",
        "upside": (round(up.score, 1) if up and up.score >= upside_min else None),
        "upside_why": (up.reasons[0] if up and up.score >= upside_min and up.reasons
                       else ""),
        "rookie": bool(up.is_rookie) if up else False,
        "age": up.age if up else None,
        "ranks": getattr(r, "source_ranks", {}) or {},
        "spread": r.spread,
    }


def _save_session(s: Session) -> None:
    """Config only — never picks. See the module docstring."""
    try:
        SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)
        SESSION_FILE.write_text(json.dumps(
            {"league": s.league, "slot": s.slot, "mode": s.mode,
             "draft_id": s.draft_id, "saved_at": time.time()}))
    except Exception:
        pass  # persistence is a convenience; never let it break a live draft


def _restore_session() -> dict | None:
    try:
        d = json.loads(SESSION_FILE.read_text())
        # Older than a day is a previous draft, not this one.
        if time.time() - d.get("saved_at", 0) > 86400:
            return None
        return d if d.get("league") and d.get("mode") in {"sleeper", "espn"} else None
    except Exception:
        return None


def _stale_warning() -> str:
    """One line, or empty. Cheap enough to compute on every publish."""
    try:
        from scoring.uploads import load_rankings
        return load_rankings().staleness_warning() or ""
    except Exception:
        return ""


def _hand_entered(slug: str | None) -> str:
    """A ruleset nobody's platform confirmed must never look like one that was read."""
    if not slug:
        return ""
    try:
        from scoring.__main__ import load_leagues
        cfg = load_leagues().get(slug) or {}
    except Exception:
        return ""
    if not cfg.get("scoring_entered_by_hand"):
        return ""
    return ("This league's scoring was ENTERED BY HAND, not read from a fantasy "
            "platform. Every number here is only as correct as those values — check them "
            "against your league settings page before trusting a board.")


def _available_payload(pool: list, sources: list[str], *, top: int = 40) -> list[dict]:
    """The union of the top `top` players by every sortable key.

    The board is sorted client-side so a column click is instant, but the server cannot
    just send the top 40 by VOR and let the browser re-sort those — the best player by
    ECR need not appear in the VOR top 40, so sorting the slice would quietly show the
    wrong 40. Sending everything would work and costs ~318 bytes a player on every push.

    The union is the bounded middle: whatever key is chosen, its true top 40 is present.
    Overlap near the top of the board keeps the total far below the sum.
    """
    keys: list = [lambda r: -r.vor]
    keys.append(lambda r: (r.adp is None, r.adp or 0))
    # Per-source keys below already cover every ranking; keying on r.ecr as well would
    # just duplicate whichever source ECR resolves to.
    keys.append(lambda r: (getattr(r, "upside", None) is None,
                           -(getattr(r, "upside", None).score
                             if getattr(r, "upside", None) else 0)))
    for name in sources:
        keys.append(lambda r, n=name: (n not in (getattr(r, "source_ranks", {}) or {}),
                                       (getattr(r, "source_ranks", {}) or {}).get(n, 0)))

    picked: dict[int, object] = {}
    for keyfn in keys:
        for r in sorted(pool, key=keyfn)[:top]:
            picked.setdefault(id(r), r)
    # Ship in VOR order so the default view needs no client-side work.
    return [_player_json(r) for r in sorted(picked.values(), key=lambda r: -r.vor)]


def _rank_sources() -> list[str]:
    """Redraft ranking sources, in load order — one board column each."""
    try:
        from scoring.uploads import load_rankings
        rb = load_rankings()
        return [x.name for x in rb.sources if rb._is_redraft(x.fmt)]
    except Exception:
        return []


def _collision_warning() -> str:
    try:
        from scoring.uploads import load_rankings
        return load_rankings().collision_warning() or ""
    except Exception:
        return ""


def snapshot(h: Hub) -> dict:
    s = h.session
    if not s.league or not s.state:
        return {"mode": "idle", "leagues": _leagues_json(), "note": s.note}

    b = h.board(s.league)
    st = s.state
    avail = available(b.rows, st)
    recs = suggest(b.rows, st, b.levels, top=6)
    vona = live_vona(avail, st)
    tiers = tier_status(avail)

    have: dict[str, int] = {}
    for q in st.my_players:
        have[q.position] = have.get(q.position, 0) + 1
    starts: dict[str, int] = {}
    for slot_name in st.roster_positions:
        u = slot_name.upper()
        if u in {"BN", "IR", "TAXI"} or u in FLEX_SLOTS:
            continue
        starts[u] = starts.get(u, 0) + 1

    skill_full = all(have.get(pos, 0) >= starts.get(pos, 0) for pos in ("RB", "WR", "TE"))
    fliers = []
    if skill_full:
        # Same roster-awareness the `scoring upside --have` flag applies. A ceiling you
        # cannot start is not upside: without this the panel filled with quarterbacks in
        # a one-QB league that already had its starter.
        capped = {pos for pos, n in have.items()
                  if n >= position_cap(pos, starts.get(pos, 0), st.rounds)}
        fliers = [
            {"name": r.name, "pos": r.position, "upside": round(r.upside.score, 1),
             "why": "; ".join(r.upside.reasons)[:70], "adp": round(r.adp) if r.adp else None}
            for r in sorted(
                (x for x in avail
                 if getattr(x, "upside", None) and x.upside.score >= 40
                 and x.position not in STREAMING and x.position not in capped),
                key=lambda x: -x.upside.score)[:5]
        ]

    return {
        "mode": s.mode,
        "leagues": _leagues_json(),
        "rank_sources": _rank_sources(),
        "league": s.league,
        "slot": st.my_slot,
        "banner": _override_banner(s.league) or "",
        "hand_entered": _hand_entered(s.league),
        "stale_warning": _stale_warning(),
        "collision_warning": _collision_warning(),
        "note": s.note,
        "unmatched": s.unmatched,
        "last_update": s.last_update,
        "pick": st.on_the_clock,
        "total_picks": st.teams * st.rounds,
        "is_my_turn": st.is_my_turn,
        "next_pick": st.next_pick(),
        "picks_until": st.picks_until_my_turn,
        "needs": st.starter_needs(),
        "runs": st.recent_runs(),
        "tiers": {k: list(v) for k, v in tiers.items()},
        # "WR12 where WR24 normally goes" — how many rungs of the positional ladder the
        # room has left on the table, plus individual players who slipped past their ADP.
        "pos_edge": [e for e in positional_edge(b.rows, st) if abs(e["edge"]) >= 2],
        "falling": falling_players(b.rows, st, min_slip=10, top=6),
        "my_players": [
            {"name": p.name, "pos": p.position, "points": round(p.points, 1),
             "bye": p.bye}
            for p in sorted(st.my_players, key=lambda x: -x.points)
        ],
        "lineup_total": round(lineup_total(st.my_players, st.roster_positions), 1),
        "suggestions": [
            {**_player_json(s_.player), "score": round(s_.score, 1), "reason": s_.reason}
            for s_ in recs
        ],
        "available": _available_payload(
            [r for r in avail if r.position not in STREAMING], _rank_sources()),
        "fliers": fliers,
        "vona": [
            {"pos": pos, "now": now.name, "now_vor": round(now.vor, 1),
             "later": later.name if later else None,
             "later_vor": round(later.vor, 1) if later else None,
             "cost": round(cost, 1)}
            for pos, now, later, cost in vona
        ],
        "recent": [
            {"pick": pk, "name": nm, "pos": ps} for pk, nm, ps in st.pick_log[-10:]
        ],
    }


def sources_json(league: str | None) -> dict:
    """What every number on screen came from, and how old it is.

    Rule 4 in CLAUDE.md: a recommendation cites its source and when it was pulled. The
    fetch timestamp is the *cache* timestamp, never `now` — that distinction is the whole
    point, since a cached response can be days old while the clock says this second.
    """
    from scoring.__main__ import _board, load_leagues
    out: dict = {"items": [], "warnings": [], "unscored": [],
                 "upload_dir": "Uploaded-Rankings/",
                 "read_only": True,
                 "formats": ["FantasyPros draft/dynasty/best-ball/rookie exports",
                             "FantasyPros \"w: NOTES\" export", "Draft Sharks CSVs",
                             "Hayden Winks rankings", "4for4 rankings"]}

    try:
        entry, board = _board(hub.client, league, None) if league else (None, None)
        if entry is not None:
            out["items"].append({
                "name": "Sleeper projections", "kind": "projections",
                "detail": entry.citation(), "age_days": None, "stale": False,
            })
        if board is not None and getattr(board, "unscored_rules", None):
            out["unscored"] = sorted(board.unscored_rules)
    except Exception as e:
        out["warnings"].append(f"projections: {e}")

    try:
        from scoring.uploads import load_rankings
        rb = load_rankings()
        for src in rb.sources:
            out["items"].append({
                "name": src.name, "kind": "rankings",
                "detail": f"{len(src.players)} players"
                          + (", TRUNCATED" if src.truncated else ""),
                "age_days": round(src.age_days, 1),
                "stale": src.age_days > 14,
            })
        for w in (rb.collision_warning(), rb.staleness_warning(),
                  rb.truncation_warning()):
            if w:
                out["warnings"].append(w)
        if rb.superseded:
            out["items"].append({
                "name": "superseded exports", "kind": "note",
                "detail": ", ".join(f"{x.name} {x.exported_at:%m/%d}"
                                    for x in rb.superseded),
                "age_days": None, "stale": False,
            })
    except Exception as e:
        out["warnings"].append(f"rankings: {e}")

    try:
        from sources import draftsharks_csv as sc
        out["items"].append({"name": "Draft Sharks", "kind": "rankings",
                             "detail": sc.load_csvs().citation(), "age_days": None,
                             "stale": False})
    except Exception:
        pass
    try:
        from sources import fpnotes
        nb = _load_notes_web()
        kept = sum(len(m.values) for m in nb.values())
        out["items"].append({
            "name": "Analyst notes", "kind": "metrics",
            "detail": f"{fpnotes.citation()} — {kept} season values kept across "
                      f"{sum(1 for m in nb.values() if m.values)} players",
            "age_days": None, "stale": False})
    except Exception:
        pass

    # Only a league that pays for first downs depends on the estimated *_fd fields.
    try:
        from scoring.__main__ import _rules_for
        _fd = league and any(_rules_for(hub.client, league, None).get(k)
                             for k in ("rush_fd", "rec_fd", "pass_fd"))
    except Exception:
        _fd = False
    if _fd:
        out["warnings"].append(
            "This league scores first downs. The feed's *_fd fields are wrong "
            "(rec_fd projects at 123% of receptions), so they are ESTIMATED from 2025 "
            "conversion rates shrunk to position means. Say 'estimated' when a "
            "recommendation turns on them.")
    return out


def _load_notes_web():
    from scoring.__main__ import _load_notes
    return _load_notes(hub.client, None)


def _leagues_json() -> list[dict]:
    from scoring.__main__ import load_leagues
    from scoring.onboard import load_overlay
    overlay = set(load_overlay())
    out = []
    for slug, cfg in load_leagues().items():
        out.append({
            "slug": slug,
            "name": cfg.get("name", slug),
            "platform": cfg.get("platform", "?"),
            "slot": cfg.get("draft_slot"),
            "draft_id": cfg.get("draft_id"),
            # Only user-added leagues are removable. The curated ones are not ours to delete.
            "removable": slug in overlay,
            "note": cfg.get("format_note") or "",
            "hand_entered": bool(cfg.get("scoring_entered_by_hand")),
        })
    return out


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Warm the boards up front. Paying 3.85s here means draft night never pays it.
    loop = asyncio.get_running_loop()

    async def warm():
        from scoring.__main__ import load_leagues
        for slug in load_leagues():
            try:
                await loop.run_in_executor(None, hub.board, slug)
            except Exception as e:  # a bad league file must not stop the server
                hub.session.note = f"warm failed for {slug}: {e}"

    async def resume():
        d = _restore_session()
        if not d:
            return
        await loop.run_in_executor(None, hub.board, d["league"])
        hub.session = Session(
            league=d["league"], slot=d.get("slot") or 1, mode=d["mode"],
            draft_id=d.get("draft_id"),
            state=hub.fresh_state(d["league"], d.get("slot") or 1),
            last_update=time.time(),
            note=("resumed after restart — pulling from Sleeper" if d["mode"] == "sleeper"
                  else "resumed after restart — copy the ESPN feed to reload picks"))
        try:
            await _sync_sleeper(hub.session)
        except Exception:
            pass
        await hub.publish()

    task = asyncio.create_task(warm())
    resumed = asyncio.create_task(resume())
    poll = asyncio.create_task(_poll_sleeper())
    yield
    for t in (task, resumed, poll):
        t.cancel()


async def _sync_sleeper(s: Session) -> None:
    """Pull Sleeper's picks and rebuild the state from scratch.

    Shared by the poller, session start and force-refresh. Attaching mid-draft must show
    the real board immediately — waiting a poll interval to find out where the draft
    actually is would be a bad first impression at exactly the wrong moment.
    """
    if s.mode != "sleeper" or not s.draft_id or not s.league:
        return
    loop = asyncio.get_running_loop()
    picks = await loop.run_in_executor(
        None, lambda: hub.client.get(f"/draft/{s.draft_id}/picks", ttl=0).payload)
    async with hub.lock:
        b = hub.board(s.league)
        st = hub.fresh_state(s.league, s.slot or 1)
        apply_sleeper_picks(st, picks, b.by_id)
        s.state, s.last_update = st, time.time()
        s.note = f"{len(st.pick_log)} picks · live from Sleeper"


async def _poll_sleeper() -> None:
    """Sleeper's pick feed needs no auth, so this just polls while a draft is attached."""
    loop = asyncio.get_running_loop()
    while True:
        await asyncio.sleep(3)
        s = hub.session
        loop = asyncio.get_running_loop()
        if s.mode != "sleeper" or not s.draft_id or not s.league:
            continue
        try:
            before = len(s.state.pick_log) if s.state else -1
            await _sync_sleeper(s)
            if s.state and len(s.state.pick_log) != before:
                await hub.publish()   # only wake the page when a pick actually landed
        except Exception as e:
            s.note = f"sleeper poll error: {e}"


app = FastAPI(title="Draft Board", lifespan=lifespan)


@app.get("/")
async def index():
    # No-store on purpose. A browser serving yesterday's cached page against today's
    # engine is a silent-wrong-answer failure, which is the one this project cares about.
    return FileResponse(STATIC / "index.html",
                        headers={"Cache-Control": "no-store, must-revalidate"})


@app.get("/api/state")
async def get_state():
    return snapshot(hub)


@app.post("/api/session")
async def set_session(req: Request):
    body = await req.json()
    league = body.get("league")
    if not league:
        raise HTTPException(400, "league required")
    from scoring.__main__ import load_leagues
    cfg = load_leagues().get(league)
    if cfg is None:
        raise HTTPException(404, f"unknown league {league}")

    slot = body.get("slot") or cfg.get("draft_slot") or 1
    mode = body.get("mode") or ("sleeper" if body.get("draft_url") else "espn")

    draft_id = None
    if mode == "sleeper":
        raw = (body.get("draft_url") or "").strip()
        m = SLEEPER_DRAFT_RE.search(raw)
        if not m:
            raise HTTPException(400, "could not find a draft id in that URL")
        draft_id = m.group(1)

    async with hub.lock:
        hub.session = Session(
            league=league, slot=int(slot), mode=mode, draft_id=draft_id,
            state=hub.fresh_state(league, int(slot)), last_update=time.time(),
            note=("attaching to Sleeper…" if mode == "sleeper"
                  else "Copy mode — copy the ESPN feed"),
        )
    _save_session(hub.session)
    # Don't make the user wait a poll interval to see where the draft is.
    try:
        await _sync_sleeper(hub.session)
    except Exception as e:
        hub.session.note = f"could not read that draft: {e}"
    await hub.publish()
    return snapshot(hub)


@app.post("/api/feed")
async def post_feed(req: Request):
    """ESPN picks feed, from the host clipboard watcher or a paste in the browser.

    Rebuilds from scratch every call — see the module docstring. A no-op paste (the
    clipboard holding something that is not a feed) is ignored rather than treated as an
    empty draft, which would blank the board mid-pick.
    """
    s = hub.session
    if not s.league or s.mode != "espn":
        return {"ok": False, "reason": "no ESPN session active"}
    text = (await req.body()).decode("utf-8", "replace")
    if not text.strip() or is_espn_metadata_only(text):
        return {"ok": False, "reason": "not a picks feed"}

    from scoring.__main__ import load_leagues
    cfg = load_leagues().get(s.league) or {}
    async with hub.lock:
        b = hub.board(s.league)
        st = hub.fresh_state(s.league, s.slot or 1)
        unmatched, ok = apply_espn_feed(st, text, b.rows,
                                        cfg.get("my_team_name", ""), normalize_name)
        if not ok:
            return {"ok": False, "reason": "not a picks feed"}
        s.state, s.unmatched, s.last_update = st, unmatched, time.time()
        s.note = f"{len(st.pick_log)} picks read"
    await hub.publish()
    return {"ok": True, "picks": len(s.state.pick_log), "unmatched": s.unmatched}


@app.post("/api/refresh")
async def refresh():
    """Force a recompute. Safe by construction — every path rebuilds from scratch.

    In Copy mode there is nothing to re-pull: the server cannot reach the host clipboard,
    so the newest picks arrive only when the feed is copied again. Saying so is better
    than a button that appears to work and changes nothing.
    """
    s = hub.session
    if s.mode == "sleeper":
        await _sync_sleeper(s)
        await hub.publish()
        return {**snapshot(hub), "refreshed": "pulled fresh picks from Sleeper"}
    await hub.publish()
    return {**snapshot(hub),
            "refreshed": "re-rendered from the last feed — copy the ESPN feed again "
                         "to pull newer picks"}


@app.get("/api/events")
async def events():
    """Server-sent events: the board pushes, the page never polls."""
    q: asyncio.Queue = asyncio.Queue(maxsize=8)
    hub.subscribers.add(q)

    async def stream():
        try:
            yield f"data: {json.dumps(snapshot(hub))}\n\n"
            while True:
                try:
                    payload = await asyncio.wait_for(q.get(), timeout=20)
                    yield f"data: {payload}\n\n"
                except asyncio.TimeoutError:
                    # A REAL data frame, not an SSE comment. Comment lines (": ...") are
                    # ignored by EventSource and never fire onmessage, so a comment
                    # keepalive cannot prove liveness to the client — the page declared
                    # itself STALE after 45 quiet seconds while the stream was healthy.
                    # In ESPN copy mode nothing publishes between clipboard copies, so
                    # that false alarm would have fired throughout a real draft.
                    yield 'data: {"type":"ping"}\n\n' 
        finally:
            hub.subscribers.discard(q)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})


@app.post("/api/leagues/add")
async def add_league(req: Request):
    """Derive a league from a pasted Sleeper URL. Sleeper only — see the docstring."""
    from scoring import onboard
    body = await req.json()
    url = (body.get("url") or "").strip()
    username = (body.get("username") or "").strip()
    if not url:
        raise HTTPException(400, "paste a Sleeper league URL")
    loop = asyncio.get_running_loop()
    try:
        slug, cfg = await loop.run_in_executor(
            None, lambda: onboard.add(hub.client, url, username))
    except Exception as e:
        raise HTTPException(400, str(e))
    # Build it now so a failure surfaces here rather than mid-draft.
    try:
        await loop.run_in_executor(None, hub.board, slug)
    except Exception as e:
        onboard.remove(slug)
        raise HTTPException(
            400, f"league read OK but the board could not be built: {e}")
    await hub.publish()
    return {"slug": slug, "name": cfg.get("name"), "teams": cfg.get("teams"),
            "slot": cfg.get("draft_slot"), "rounds": cfg.get("draft_rounds"),
            "roster": cfg.get("roster_positions"), "unknown": cfg.get("unknown", []),
            "note": cfg.get("format_note", ""), "leagues": _leagues_json()}


@app.get("/api/scoring/presets")
async def scoring_presets():
    from scoring import presets
    return {"presets": presets.PRESETS,
            "options": [o for o in presets.OPTIONS if not o.get("hidden")]}


@app.post("/api/leagues/add-manual")
async def add_manual_league(req: Request):
    """Create a league whose scoring is entered by hand (ESPN, Yahoo, anything else).

    A preset is a starting point, never an answer — see scoring/presets.py. The config is
    flagged so every board built from it can say the values were typed, not read.
    """
    from scoring import onboard
    b = await req.json()
    loop = asyncio.get_running_loop()
    roster = b.get("roster_positions")
    if isinstance(roster, str):
        roster = [x for x in re.split(r"[,\s]+", roster) if x]
    try:
        slug, cfg = await loop.run_in_executor(None, lambda: onboard.add_manual(
            name=b.get("name", ""), teams=b.get("teams", 10),
            roster_positions=roster or [], reception=b.get("reception", "ppr"),
            options=b.get("options") or {}, slot=b.get("slot"),
            rounds=b.get("rounds")))
    except Exception as e:
        raise HTTPException(400, str(e))
    try:
        await loop.run_in_executor(None, hub.board, slug)
    except Exception as e:
        onboard.remove(slug)
        raise HTTPException(400, f"scoring saved but the board could not be built: {e}")
    await hub.publish()
    from scoring.engine import load_rules
    try:
        rules = load_rules(slug)
        unscored = []
    except Exception:
        rules, unscored = {}, []
    return {"slug": slug, "name": cfg.get("name"), "teams": cfg.get("teams"),
            "rounds": cfg.get("draft_rounds"), "roster": cfg.get("roster_positions"),
            "rule_count": len(rules), "leagues": _leagues_json()}


@app.delete("/api/leagues/{slug}")
async def delete_league(slug: str):
    from scoring import onboard
    if not onboard.remove(slug):
        raise HTTPException(404, f"{slug} is not a user-added league")
    hub.boards.pop(slug, None)
    if hub.session.league == slug:
        hub.session = Session()
    await hub.publish()
    return {"removed": slug, "leagues": _leagues_json()}


@app.get("/api/sources")
async def get_sources():
    return sources_json(hub.session.league)


@app.post("/api/sources/upload")
async def upload_source(file: UploadFile = File(...)):
    """Import a ranking file. Recognised formats save straight away; anything else comes
    back with its columns so the browser can ask how to map them."""
    from web import importer
    data = await file.read()
    loop = asyncio.get_running_loop()
    try:
        info = await loop.run_in_executor(
            None, lambda: importer.inspect(file.filename or "upload.csv", data))
        if info.get("needs_mapping"):
            return info
        saved = await loop.run_in_executor(
            None, lambda: importer.save_known(file.filename or "upload.csv", data))
    except importer.ImportError_ as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(400, f"could not import: {e}")
    return {"needs_mapping": False, **saved, **await _reload_boards()}


@app.post("/api/sources/upload/mapped")
async def upload_mapped(file: UploadFile = File(...), mapping: str = Form(...),
                        label: str = Form("")):
    from web import importer
    data = await file.read()
    loop = asyncio.get_running_loop()
    try:
        m = json.loads(mapping or "{}")
        saved = await loop.run_in_executor(
            None, lambda: importer.save_mapped(file.filename or "upload.csv", data,
                                               m, label))
    except importer.ImportError_ as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(400, f"could not import: {e}")
    return {"needs_mapping": False, **saved, **await _reload_boards()}


@app.get("/api/sources/files")
async def source_files():
    from web import importer
    return {"files": importer.list_files(), "dir": str(importer.UPLOAD_DIR)}


@app.delete("/api/sources/files/{name}")
async def delete_source_file(name: str):
    from web import importer
    if not importer.delete_file(name):
        raise HTTPException(404, f"no such file: {name}")
    return {"removed": name, **await _reload_boards()}


async def _reload_boards() -> dict:
    """Rebuild every warm board from disk. Shared by upload, delete and reload."""
    loop = asyncio.get_running_loop()
    slugs = sorted(hub.boards)
    hub.boards.clear()
    rebuilt, failed = [], []
    for slug in slugs:
        try:
            await loop.run_in_executor(None, hub.board, slug)
            rebuilt.append(slug)
        except Exception as e:
            failed.append(f"{slug}: {e}")
    s = hub.session
    if s.league and s.mode != "idle":
        try:
            await loop.run_in_executor(None, hub.board, s.league)
            if s.mode == "sleeper":
                await _sync_sleeper(s)
            else:
                s.state = hub.fresh_state(s.league, s.slot or 1)
                s.note = "sources reloaded — copy the ESPN feed again to reload picks"
        except Exception as e:
            failed.append(f"session: {e}")
    await hub.publish()
    return {"rebuilt": rebuilt, "failed": failed}


@app.post("/api/sources/reload")
async def reload_sources():
    """Re-read the export directory and rebuild every warm board.

    Boards are held in memory for speed, which means a freshly dropped export changed
    nothing until the container restarted — a trap right before a draft, when re-exporting
    is exactly what you are supposed to be doing. This drops the cache so the next build
    picks up whatever is on disk now.
    """
    r = await _reload_boards()
    return {**r, **sources_json(hub.session.league)}


# ---------------------------------------------------------------- weekly cycle
# Same contract as the draft board: this layer computes nothing about football. It
# calls scoring.weekly / scoring.lineup / scoring.waivers and serialises what they
# return, so the CLI and the page cannot drift apart about what a lineup is worth.

# Guards against a double-click and a page re-render, nothing more. It deliberately
# does NOT hold a payload across a waiver run: the first version had no expiry, so
# every Load after the first served the same answer forever and a processed claim
# never appeared.
WEEK_CACHE_TTL = 20.0
_week_cache: dict[tuple, tuple[float, dict]] = {}


def _wp(p) -> dict:
    """One weekly player, JSON-safe."""
    return {
        "id": p.player_id, "name": p.name, "pos": p.position, "team": p.team,
        "opp": p.opponent, "proj": p.proj, "base": p.base, "matchup": p.matchup,
        "ecr": p.ecr, "fp_proj": p.fp_proj, "status": p.status,
        "stale_export": p.stale_export, "locked": getattr(p, "locked", False),
        "reasons": list(p.reasons),
    }


def _drop_line(mine, season_rows) -> float | None:
    """Season VOR of the worst player you hold — the bar any stash must clear."""
    vs = [getattr(season_rows.get(q.player_id), "vor", None) for q in mine]
    vs = [v for v in vs if v is not None]
    return min(vs) if vs else None


def _trade_payload(league: str, cfg: dict, rp: list, username: str) -> dict:
    """Trade targets on SEASON projections. Sleeper only — needs rival rosters."""
    from scoring.advice import bye_report
    from scoring import trades as td

    if cfg.get("platform") != "sleeper" or not cfg.get("league_id"):
        return {"available": False,
                "why": "This league has no API, so other teams' rosters cannot be read."}

    b = hub.board(league)
    by_id, levels = b.by_id, b.levels
    lid = cfg["league_id"]
    users_raw = hub.client.users(lid, ttl=0).payload or []
    users = {u["user_id"]: ((u.get("metadata") or {}).get("team_name")
                            or u.get("display_name") or "?") for u in users_raw}
    R = {}
    for r in (hub.client.rosters(lid, ttl=0).payload or []):
        R[users.get(r.get("owner_id"), "?")] = [
            by_id[str(p)] for p in (r.get("players") or []) if str(p) in by_id]

    want = (username or cfg.get("my_username") or "").strip().lower()
    me = next((users.get(u["user_id"]) for u in users_raw
               if (u.get("display_name") or "").lower() == want), None)
    if me is None or me not in R:
        return {"available": False, "why": "could not identify your team"}

    shapes = {t: td.shape(t, v, rp, levels,
                          bye_report=lambda pl, rpx: bye_report(pl, rpx, levels))
              for t, v in R.items()}
    ideas = td.find_trades(me, R, rp, levels, shapes=shapes, limit=8)
    pk = lambda p: {"name": p.name, "pos": p.position, "points": round(p.points, 1)}

    return {
        "available": True,
        "my_surplus": {k: [pk(p) for p in v] for k, v in shapes[me].surplus.items()},
        "my_weak_slots": shapes[me].weak_slots,
        "pressure": [
            {"team": t, "total": sh.total, "needs": sh.weak_slots,
             "triggers": sh.triggers}
            for t, sh in sorted(shapes.items(), key=lambda kv: -kv[1].total)
            if t != me and sh.triggers
        ],
        "ideas": [
            {"partner": t.partner, "my_gain": t.my_gain, "their_gain": t.their_gain,
             "give": [pk(p) for p in t.give], "get": [pk(p) for p in t.get],
             "reasons": t.reasons}
            for t in ideas
        ],
    }


def _week_payload(league: str, week: int, username: str, want_waivers: bool,
                  want_injuries: bool, want_trades: bool = False) -> dict:
    from scoring.__main__ import load_leagues, _rules_for
    from scoring.weekly import weekly_board
    from scoring.lineup import (load_roster, resolve, optimize, week_locks,
                                roster_positions_for, CLOSE_CALL)
    from scoring import waivers as wv

    cfg = load_leagues().get(league)
    if cfg is None:
        raise HTTPException(404, f"unknown league {league}")

    rules = _rules_for(hub.client, league, None)
    players, rep = weekly_board(hub.client, league, week, rules)
    roster, rr = load_roster(hub.client, league, cfg, username=username)
    rp = roster_positions_for(hub.client, league, cfg)
    mine, missing = resolve(roster, players, rr["source"])
    # Same call as the CLI, so the two front ends cannot disagree about what is locked.
    locks = week_locks(hub.client, cfg, week, mine, rr, rp)
    lu = optimize(mine, rp, league, week, missing=missing, pins=locks["pins"])

    out = {
        "league": league, "league_name": cfg.get("name", league), "week": week,
        "banner": _override_banner(league) or "",
        "roster_source": rr["source"], "roster_age_days": round(rr["age_days"], 2),
        # Stamped so "is this fresh?" is answerable from the page. Rosters are read
        # live (lineup.ROSTER_TTL), so this is when the claim state was actually read.
        "pulled_at": time.strftime("%H:%M:%S"),
        "roster_size": len(roster), "unresolved": missing,
        "scored": rep["scored"], "with_matchup": rep["with_matchup"],
        "unscored_rules": rep.get("unscored_rules", []),
        "close_call_threshold": CLOSE_CALL,
        "total": lu.total,
        "slots": [
            {"slot": s.slot, "player": _wp(s.player) if s.player else None,
             "alternative": _wp(s.alternative) if s.alternative else None,
             "margin": s.margin, "flipped": s.flipped, "locked": s.locked}
            for s in lu.slots
        ],
        "bench": [_wp(b) for b in lu.bench],
        # Ruled out and therefore not a lineup option. Carried so the page can say the
        # exclusion happened — neither projection feed zeroes a player who will not
        # play, so silently dropping him looks the same as him not existing.
        "sidelined": [_wp(p) for p in lu.sidelined],
        "holes": lu.holes,
        "locks": {"teams": locks["teams"], "error": locks.get("error", ""),
                  "byes": locks.get("byes", []),
                  "assumed_bench": [p.name for p in locks["assumed_bench"]]},
    }

    if want_trades:
        out["trades"] = _trade_payload(league, cfg, rp, username)

    if want_waivers or want_injuries:
        owned, known = wv.league_ownership(hub.client, cfg)
        my_ids = {p.player_id for p in mine}
        fas = [p for p in players if p.player_id not in my_ids
               and (p.player_id not in owned if known else True)]
        season_rows: dict = {}
        try:
            b = hub.board(league)
            season_rows = b.by_id
        except Exception:
            pass
        out["ownership_known"] = known
        if not known:
            from scoring.espn_activity import (load as _load_activity,
                                                load_free_agents, week_fa_exports)
            act, act_age = _load_activity(league)
            falist, fa_age = load_free_agents(league, week_fa_exports(week))
            rounds = int(cfg.get("draft_rounds") or len(rp))
            teams = int(cfg.get("teams") or 10)
            fas, drafted, arep = wv.presume_available(
                fas, season_rows, teams, rounds, activity=act, fa_list=falist)
            out["presumed_drafted"] = drafted
            out["activity"] = {**arep,
                               "age_days": (round(act_age, 2)
                                            if act_age is not None else None),
                               "fa_age_days": (round(fa_age, 2)
                                               if fa_age is not None else None)}
        out["free_agents"] = len(fas)

        if want_waivers:
            starts_all: dict = {}
            for slot in rp:
                su = slot.upper()
                if su in {"BN", "IR", "TAXI", "FLEX"}:
                    continue
                starts_all[su] = starts_all.get(su, 0) + 1
            out["surplus"] = [
                {"drop": _wp(x.drop), "keep": _wp(x.keep),
                 "season_gap": x.season_gap, "week_gap": x.week_gap}
                for x in wv.surplus_streamers(mine, starts_all, season_rows)
            ]
            out["upgrades"] = [
                {"slot": u.slot, "gain": u.gain, "add": _wp(u.add),
                 "over": _wp(u.drop_from_lineup) if u.drop_from_lineup else None,
                 "reasons": u.reasons}
                for u in wv.find_upgrades(lu, fas)
            ]
            have: dict = {}
            for q in mine:
                have[q.position] = have.get(q.position, 0) + 1
            starts: dict = {}
            for slot in rp:
                su = slot.upper()
                if su in {"BN", "IR", "TAXI", "FLEX"}:
                    continue
                starts[su] = starts.get(su, 0) + 1
            out["bench_upgrades"] = [
                {"add": _wp(b.add), "drop": _wp(b.drop),
                 "season_gain": b.season_gain, "week_gain": b.week_gain,
                 "reasons": b.reasons}
                for b in wv.find_bench_upgrades(
                    fas, mine, season_rows, have=have, starts=starts,
                    starting={s.player.player_id for s in lu.slots if s.player},
                    rounds=int(cfg.get("draft_rounds") or 16))
            ]
            out["stashes"] = [
                {"player": _wp(x.player), "season_vor": x.season_vor,
                 "upside": x.upside, "reasons": x.reasons}
                for x in wv.find_stashes(fas, season_rows, my_ids, have=have,
                                         starts=starts,
                                         rounds=int(cfg.get("draft_rounds") or 16),
                                         drop_line=_drop_line(mine, season_rows))
            ]
        if want_injuries:
            out["injuries"] = [
                {"name": h.player_name, "pos": h.position, "team": h.team,
                 "status": h.status, "owner": h.owner,
                 "actionable": wv._severity(h.status) >= wv.ACTIONABLE,
                 "role": ("handcuff" if h.position == "RB" else "beneficiary"),
                 "replacement": _wp(h.handcuff) if h.handcuff else None,
                 "claimable": h.handcuff_free}
                for h in wv.injury_watch(hub.client, players, owned, my_ids)
            ]
    return out


@app.get("/week")
async def week_page():
    return FileResponse(STATIC / "week.html",
                        headers={"Cache-Control": "no-store, must-revalidate"})


@app.get("/api/week")
async def get_week(league: str, week: int, username: str = "",
                   waivers: bool = False, injuries: bool = False,
                   trades: bool = False, refresh: bool = False):
    key = (league, week, username, waivers, injuries, trades)
    hit = _week_cache.get(key)
    if refresh or hit is None or (time.time() - hit[0]) > WEEK_CACHE_TTL:
        try:
            _week_cache[key] = (time.time(),
                                _week_payload(league, week, username,
                                              waivers, injuries, trades))
        except HTTPException:
            raise
        except FileNotFoundError as e:
            raise HTTPException(404, str(e))
        except Exception as e:
            raise HTTPException(500, f"{type(e).__name__}: {e}")
    return _week_cache[key][1]


@app.get("/api/week/leagues")
async def week_leagues():
    """Leagues, plus which weeks actually have a FantasyPros export on disk.

    The page needs this so a missing week reads as "not exported yet" rather than
    arriving as a 404 after a long wait.
    """
    import re as _re
    from scoring.__main__ import load_leagues
    from scoring.weekly import WEEKLY_DIR

    weeks = []
    if WEEKLY_DIR.exists():
        for d in WEEKLY_DIR.iterdir():
            m = _re.fullmatch(r"Week\s*(\d+)", d.name, _re.I)
            if m and d.is_dir() and any(d.glob("*.csv")):
                weeks.append(int(m.group(1)))
    weeks.sort()

    out = []
    for slug, cfg in load_leagues().items():
        out.append({"slug": slug, "name": cfg.get("name", slug),
                    "platform": cfg.get("platform"),
                    "manual_roster": cfg.get("platform") != "sleeper",
                    "username": cfg.get("my_username", "")})
    return {"leagues": out, "weeks_available": weeks}


@app.get("/api/health")
async def health():
    return {"ok": True, "boards_warm": sorted(hub.boards)}
