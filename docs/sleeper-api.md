# Sleeper API — Surface Notes

Verified against https://docs.sleeper.com and live calls, 2026-08-04.

## Basics

| | |
|---|---|
| Base URL | `https://api.sleeper.app/v1` |
| Auth | **None.** "No API Token is necessary, as you cannot modify contents via this API." |
| Access | Read-only |
| Rate limit | "Stay under 1000 API calls per minute, otherwise you risk being IP-blocked." |
| Cost | Free |

No key means no key to leak — the Sleeper client has no redaction logic because it has
nothing to redact.

## Why this matters more than FantasyPros for league config

FantasyPros' public API exposes **no league data at all** — no import, no settings, no
custom scoring. Sleeper returns a league's **actual** scoring table, roster slots, waiver
config, and deadlines. For the two Sleeper leagues it is the source of truth, and
Sleeper league files in `leagues/` are transcribed from it rather than interviewed.

Division of labor:

| Need | Source |
|---|---|
| League scoring, roster slots, waivers, deadlines | **Sleeper** |
| Rosters, draft picks, transactions, matchups | **Sleeper** |
| Rankings, projections, ECR, expert consensus | **FantasyPros** |
| Applying league scoring to projections | **Neither — ours to compute** |

## Endpoints used

| Endpoint | Purpose |
|---|---|
| `GET /league/{league_id}` | Settings, `scoring_settings`, `roster_positions` |
| `GET /league/{league_id}/rosters` | Rosters, keepers, records |
| `GET /league/{league_id}/users` | Managers and team names |
| `GET /league/{league_id}/drafts` | Draft list for the league |
| `GET /draft/{draft_id}` | Draft type, rounds, timer, start time, slot→roster map |
| `GET /draft/{draft_id}/picks` | Picks as they happen — call with `ttl=0` during a live draft |
| `GET /league/{league_id}/matchups/{week}` | Weekly matchups |
| `GET /league/{league_id}/transactions/{week}` | Waivers, trades, FAAB bids |
| `GET /league/{league_id}/traded_picks` | Traded draft picks |
| `GET /state/nfl` | Current week and season phase |
| `GET /players/nfl` | ~5MB player dump — **docs ask for once per day max**; 24h TTL |
| `GET /players/nfl/trending/{add\|drop}` | Most added/dropped, `lookback_hours` + `limit` |

## ⭐ Projections — undocumented, public, and the key to this whole project

**Not in docs.sleeper.com**, but served from the same host with no auth:

```
GET https://api.sleeper.app/projections/nfl/{season}?season_type=regular&position[]=RB&order_by=ppr
GET https://api.sleeper.app/projections/nfl/{season}/{week}?...
```

Note it lives at the **host root, not under `/v1`** — prefixing `/v1` returns a 500.

Verified 2026-08-04: **635 players with full stat projections** for 2026 — QB 77, RB 137,
WR 216, TE 127, K 44, DEF 32. No cap, no key.

### Why this matters more than anything else here

The projection stat keys are **the same namespace as league `scoring_settings`**:
`rush_fd`, `pass_int`, `rec_yd`, `bonus_rec_te`, `pts_allow_0`, `fgm_50p`, …

So a league's custom projected points are a **plain dot product**:

```
points = Σ projected_stat[k] × league_rule[k]
```

That is exactly the Rule 3 re-weighting the project exists to do, and it is free.
`python -m scoring validate` proves it: recomputing standard PPR this way reproduces
Sleeper's own `pts_ppr` **exactly for 556 of 557 offensive players (99.8%)**. The lone
outlier is Travis Hunter, a two-way WR/CB whose published `pts_ppr` its own stat line
does not reproduce — isolated, not systematic.

**This solves League A's rushing first-down bonus.** `rush_fd` is projected for 376 players,
so League A's 0.5/rush-first-down is computed exactly rather than estimated. FantasyPros has
no first-down field at any tier.

### ⚠️ The `*_fd` fields are broken — do not score them raw

The feed publishes `rush_fd`, `rec_fd`, and `pass_fd`, which looks like the answer to
League A's 0.5/rushing-first-down. **They are not usable as published.** Measured
2026-08-04 against Sleeper's own 2025 actuals:

| ratio | 2025 actual (median) | 2026 projected (median) |
|---|---|---|
| `rush_fd / rush_att` | 19.8% | 43.0% |
| `rec_fd / rec` | 27.4% | **123.2%** |

A receiving first-down rate above 100% is impossible — one reception cannot yield more
than one first down. Scoring the raw field inflated League A's rushing bonus by ~2.2x and
put 16 RBs in the top 24; after correction it's 11, with the WRs back where they belong.

`scoring/corrections.py` estimates first downs instead: each player's own 2025 conversion
rate, shrunk toward his **position's** mean (RB and WR convert receptions at very
different rates, so one blended rate misestimates both), applied to projected volume.
Corrected rush rates land at 15–20%, matching actuals.

These are **estimates, not projections**, and every board that scores them says so.

### Actuals endpoint

Same undocumented host-root family, used to build those corrections:

```
GET https://api.sleeper.app/stats/nfl/{season}?season_type=regular&position[]=RB
```

### What it still doesn't cover

- **Kicker distance buckets are partial**: `fgm_40_49`, `fgm_50p`, `fgm_yds` only — no
  0–19/20–29/30–39 split. Leagues paying 3 for short FGs need estimation.
- **DST is thin**: `pts_allow_0` and `yds_allow_0_100` are the only bucket stats. The
  full points-allowed ladder and League C's yards-allowed tiers are not projected.

`python -m scoring coverage <league>` lists exactly which of a league's rules cannot be
scored from this feed. They are reported, never silently treated as zero.

### Stability caveat

Being undocumented, this endpoint can change without notice. `python -m scoring validate`
is the canary — a stat-key rename would drop the match rate far below 98% and fail.

## Undocumented integer encodings

Sleeper returns these as bare integers with no labels. **The mappings below are inferred
from the Sleeper UI and are not authoritative** — anything derived from them is marked
CONFIRM in the league files rather than stated as fact.

| Field | Guess |
|---|---|
| `waiver_type` | 0 = rolling priority, 1 = reverse standings, 2 = FAAB |
| `waiver_day_of_week` | 0 = Monday … 6 = Sunday |
| `type` (league) | 0 = redraft, 1 = keeper, 2 = dynasty |
| `playoff_type` / `playoff_round_type` | 0 = single elimination (unverified) |

Note the conflict this creates in both our leagues: `waiver_type: 0` (rolling) alongside
`waiver_budget: 100` (a FAAB concept). One of the two is inert. This is exactly the kind
of thing worth one clarifying question — see CLAUDE.md Rule 1.

Also note `type: 0` ("redraft") alongside `max_keepers: 1` in both leagues. Both leagues
also carry a `previous_league_id`, so they are continuing leagues.

## Drift detection

League settings can change between now and the draft, and quietly mid-season. `sync`
writes a snapshot of the settings that matter to `leagues/snapshots/<slug>.json`; `drift`
re-pulls live and diffs. Snapshots are committed, so a settings change also shows up in
`git diff`.

```bash
python -m sleeper sync     # after any confirmed settings change
python -m sleeper drift    # before drafting, and periodically in-season
```

## Not available

- **Nothing writable.** No lineup setting, no waiver claims, no trades.
- **No projections or rankings.** That's FantasyPros' job.
- **No scoring computation.** Sleeper gives the scoring *rules*; applying them to
  projected stat lines is ours.

## ESPN

An ESPN league, which has no supported public API. Options, roughly in
order of durability: manual transcription into `leagues/<slug>.md` (most reliable),
or the unofficial `lm-api-reads.fantasy.espn.com` endpoints used by community libraries
like `espn-api` (works, but undocumented and can break without notice; private leagues
additionally need `SWID` and `espn_s2` cookies).
