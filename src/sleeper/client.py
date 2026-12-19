"""Read-only client for the Sleeper API.

Verified against https://docs.sleeper.com (retrieved 2026-08-04):

- No authentication. "No API Token is necessary, as you cannot modify contents via
  this API." Nothing here needs a key, so nothing here can leak one.
- Rate limit: stay under 1000 calls/minute or risk an IP block. We are nowhere near
  that, but responses are cached anyway so repeated syncs are free.
- `/players/nfl` is a ~5MB dump; the docs ask that it be pulled at most once per day.
  It gets a 24h TTL here.

Unlike FantasyPros, this API returns a league's *actual* settings — scoring, roster
slots, waivers, deadlines. It is the source of truth for the two Sleeper leagues, and
`leagues/*.md` is generated from it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from httpcache import CacheEntry, ResponseCache

HOST = "https://api.sleeper.app"
BASE_URL = f"{HOST}/v1"
DEFAULT_TTL = 3_600
PLAYERS_TTL = 86_400  # docs: pull the full player dump at most once per day
DEFAULT_CACHE_DIR = ".cache/sleeper"

LEAGUES_CONFIG = Path("leagues/leagues.json")

# Sleeper encodes these as integers with no accompanying labels in the API.
# Meanings are inferred from the Sleeper UI and are NOT authoritative — anything
# derived from them is marked CONFIRM in the league files rather than stated as fact.
WAIVER_TYPES = {0: "rolling priority (unverified)", 1: "reverse standings (unverified)", 2: "FAAB (unverified)"}
WAIVER_DAYS = {0: "Monday?", 1: "Tuesday?", 2: "Wednesday?", 3: "Thursday?", 4: "Friday?", 5: "Saturday?", 6: "Sunday?"}
LEAGUE_TYPES = {0: "redraft", 1: "keeper", 2: "dynasty"}


class SleeperError(RuntimeError):
    pass


def load_leagues() -> dict[str, dict[str, Any]]:
    """League slug -> config: `leagues/leagues.json`, plus any user-added overlay.

    The overlay (`.cache/user_leagues.json`) holds leagues derived from a pasted Sleeper
    URL. It is layered UNDER the curated file, never over it: on a slug collision the
    hand-written config wins, and with no overlay present this returns exactly what
    `leagues/leagues.json` contains. That ordering is deliberate — the curated leagues
    are verified against real settings and have drafts imminent, so a self-serve feature
    must not be able to shadow them.
    """
    if not LEAGUES_CONFIG.exists():
        raise SleeperError(f"{LEAGUES_CONFIG} not found — run from the project root.")
    curated = json.loads(LEAGUES_CONFIG.read_text())

    overlay_path = Path(".cache/user_leagues.json")
    if not overlay_path.exists():
        return curated
    try:
        overlay = json.loads(overlay_path.read_text())
    except (OSError, ValueError):
        return curated  # a corrupt overlay must never break the curated leagues
    merged = {k: v for k, v in overlay.items() if k not in curated}
    merged.update(curated)
    return merged


def resolve(slug: str) -> str:
    """Slug -> Sleeper league ID, with a clear error for the ESPN league."""
    leagues = load_leagues()
    if slug not in leagues:
        raise SleeperError(f"Unknown league {slug!r}. Known: {', '.join(leagues)}")
    cfg = leagues[slug]
    if cfg.get("platform") != "sleeper":
        raise SleeperError(
            f"{slug!r} is on {cfg.get('platform')}, not Sleeper. This client cannot read it."
        )
    if not cfg.get("league_id"):
        raise SleeperError(f"{slug!r} has no league_id in {LEAGUES_CONFIG}.")
    return cfg["league_id"]


class SleeperClient:
    def __init__(
        self,
        *,
        cache_dir: str | Path = DEFAULT_CACHE_DIR,
        default_ttl: int = DEFAULT_TTL,
        dry_run: bool = False,
        timeout: float = 20.0,
    ) -> None:
        self.cache = ResponseCache(Path(cache_dir), default_ttl, source="Sleeper")
        self.dry_run = dry_run
        self.timeout = timeout

    def get(self, path: str, *, ttl: int | None = None, versioned: bool = True) -> CacheEntry:
        """Fetch a Sleeper endpoint.

        `versioned=False` skips the `/v1` prefix — the projections endpoint lives at the
        host root and 500s if `/v1` is prepended.
        """
        endpoint = path.strip("/")
        url = f"{BASE_URL if versioned else HOST}/{endpoint}"

        if self.dry_run:
            print(f"GET {url}\n  headers: {{}}  (no auth required)")
            cached = self.cache.get(endpoint, {}, ttl=ttl)
            print(f"  cache:   {'HIT' if cached else 'MISS'}")
            print(f"  path:    {self.cache.path_for(endpoint, {})}")
            return cached or CacheEntry(None, 0.0, endpoint, {})

        cached = self.cache.get(endpoint, {}, ttl=ttl)
        if cached is not None:
            return cached

        try:
            r = httpx.get(url, timeout=self.timeout, headers={"Accept": "application/json"})
        except httpx.HTTPError as exc:
            raise SleeperError(f"Request to {endpoint} failed: {type(exc).__name__}: {exc}") from None

        if r.status_code == 404:
            raise SleeperError(f"404 from {endpoint} — check the league/draft ID.")
        if r.status_code == 429:
            raise SleeperError(
                f"429 from {endpoint}. Sleeper's limit is ~1000 calls/min; back off before retrying."
            )
        if r.status_code >= 400:
            raise SleeperError(f"{r.status_code} from {endpoint}: {r.text[:300]}")

        try:
            payload = r.json()
        except ValueError:
            raise SleeperError(f"Non-JSON response from {endpoint}") from None

        return self.cache.set(endpoint, {}, payload)

    # -- league ------------------------------------------------------------------

    def league(self, league_id: str, *, ttl: int | None = None) -> CacheEntry:
        return self.get(f"league/{league_id}", ttl=ttl)

    def rosters(self, league_id: str, *, ttl: int | None = None) -> CacheEntry:
        return self.get(f"league/{league_id}/rosters", ttl=ttl)

    def users(self, league_id: str, *, ttl: int | None = None) -> CacheEntry:
        return self.get(f"league/{league_id}/users", ttl=ttl)

    def matchups(self, league_id: str, week: int, *, ttl: int | None = None) -> CacheEntry:
        return self.get(f"league/{league_id}/matchups/{week}", ttl=ttl)

    def transactions(self, league_id: str, week: int, *, ttl: int | None = None) -> CacheEntry:
        return self.get(f"league/{league_id}/transactions/{week}", ttl=ttl)

    def traded_picks(self, league_id: str, *, ttl: int | None = None) -> CacheEntry:
        return self.get(f"league/{league_id}/traded_picks", ttl=ttl)

    # -- draft -------------------------------------------------------------------

    def drafts(self, league_id: str, *, ttl: int | None = None) -> CacheEntry:
        return self.get(f"league/{league_id}/drafts", ttl=ttl)

    def draft(self, draft_id: str, *, ttl: int | None = None) -> CacheEntry:
        return self.get(f"draft/{draft_id}", ttl=ttl)

    def draft_picks(self, draft_id: str, *, ttl: int | None = None) -> CacheEntry:
        """Live during a draft — call with ttl=0 to bypass cache."""
        return self.get(f"draft/{draft_id}/picks", ttl=ttl)

    def user(self, username_or_id: str, *, ttl: int | None = None) -> CacheEntry:
        """Look up a Sleeper user. Used to find your own slot in an arbitrary draft."""
        return self.get(f"user/{username_or_id}", ttl=ttl)

    # -- global ------------------------------------------------------------------

    def state(self, sport: str = "nfl", *, ttl: int | None = None) -> CacheEntry:
        """Current week, season, and season phase. Cheap; cache briefly."""
        return self.get(f"state/{sport}", ttl=ttl)

    def schedule(self, season: int | str, *, ttl: int | None = None) -> CacheEntry:
        """Every regular-season game: week, home/away, date, and `status`.

        Undocumented, like projections, and lives at the host root. `status` reads
        `pre_game` until kickoff and `complete` after; it is what says a game is locked.
        """
        return self.get(f"schedule/nfl/regular/{season}", ttl=ttl, versioned=False)

    def players(self, sport: str = "nfl", *, ttl: int | None = None) -> CacheEntry:
        """~5MB dump of every player. Docs: at most once per day."""
        return self.get(f"players/{sport}", ttl=PLAYERS_TTL if ttl is None else ttl)

    def projections(
        self,
        season: int,
        *,
        week: int | None = None,
        positions: tuple[str, ...] = ("QB", "RB", "WR", "TE", "K", "DEF"),
        season_type: str = "regular",
        order_by: str = "ppr",
        ttl: int | None = None,
    ) -> CacheEntry:
        """Season-long (or weekly) projections. **Undocumented but public — no auth.**

        Not in docs.sleeper.com, but served from the same host with no key. Verified
        2026-08-04: returns 635 players with full stat projections for 2026.

        Critically, the stat keys are the **same namespace as league `scoring_settings`**
        (`rush_fd`, `pass_int`, `rec_yd`, `bonus_rec_te`, …). That means a league's
        custom scoring is a plain dot product of these stats against its own rules —
        which is what `scoring.engine` does, and what makes exact per-league projections
        possible without a paid projection feed.

        Being undocumented, this endpoint could change without notice. If the shape
        shifts, `python -m scoring validate` will catch it.
        """
        pos = "".join(f"&position[]={p}" for p in positions)
        base = f"projections/nfl/{season}"
        if week is not None:
            base = f"projections/nfl/{season}/{week}"
        return self.get(
            f"{base}?season_type={season_type}{pos}&order_by={order_by}",
            ttl=ttl,
            versioned=False,  # projections live at the host root, not under /v1
        )

    def stats(
        self,
        season: int,
        *,
        positions: tuple[str, ...] = ("QB", "RB", "WR", "TE", "K", "DEF"),
        season_type: str = "regular",
        order_by: str = "pts_ppr",
        ttl: int | None = None,
    ) -> CacheEntry:
        """Actual season stats. Same undocumented host-root family as projections.

        Used to correct the projection feed's broken `*_fd` fields — see
        `scoring.corrections`.
        """
        pos = "".join(f"&position[]={p}" for p in positions)
        return self.get(
            f"stats/nfl/{season}?season_type={season_type}{pos}&order_by={order_by}",
            ttl=ttl,
            versioned=False,
        )

    def trending(
        self, kind: str = "add", *, sport: str = "nfl", lookback_hours: int = 24, limit: int = 25,
        ttl: int | None = None,
    ) -> CacheEntry:
        """Most-added or most-dropped players. `kind` is 'add' or 'drop'."""
        if kind not in ("add", "drop"):
            raise SleeperError("kind must be 'add' or 'drop'")
        return self.get(
            f"players/{sport}/trending/{kind}?lookback_hours={lookback_hours}&limit={limit}",
            ttl=ttl,
        )
