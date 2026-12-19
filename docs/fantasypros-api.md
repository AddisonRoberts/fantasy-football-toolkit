> **RETIRED 2026-08-18.** This API is no longer used and its client has been deleted.
> The free tier returns only the top 10 rows of every ranking and projection endpoint
> (`public_api_limited: true, limit: 10`) while reporting the true `count`, with no
> pagination — not enough to build a board from — and the $22/month paid tier was
> declined. Rankings now come from manual CSV exports in `Uploaded-Rankings/`, which
> additionally carry **tiers**, something this API could not return in bulk at any tier
> we could see.
>
> The probe results below are kept deliberately. They are what was actually tested
> against the live API, so the decision stands on evidence rather than memory, and nobody
> has to re-derive it.

# FantasyPros Public v2 API — Surface Notes

Written from the live OpenAPI spec, not from assumption.

**How this was found:** `https://api.fantasypros.com/public/v2/docs` is a ReDoc shell —
plain HTTP fetches return ~8KB of CSS and no endpoint content. The spec URL is in a
`Redoc.init(...)` call in that page's source:

```
https://api.fantasypros.com/public/v2/docs/fantasypros_v2_public.yml
```

That URL serves the full OpenAPI **3.1.1** document (149KB, YAML despite the
`content-type: application/json`) with no auth required. Common guesses
(`/swagger.json`, `/openapi.json`, `/api-docs`) all return 403.

Spec `last-modified`: 2026-08-01. Retrieved 2026-08-04.

## Basics

| | |
|---|---|
| Base URL | `https://api.fantasypros.com/public/v2/json` |
| Auth | `x-api-key: <key>` request header |
| Scheme | `components.securitySchemes.api_key` — `{type: apiKey, name: x-api-key, in: header}` |
| Applied | Per-operation; every endpoint requires it (no global `security` block) |
| Tier | "free limited public API" (spec `info.description`) |
| Key requests | https://secure.fantasypros.com/api-keys/request/ |
| Terms | https://api.fantasypros.com/public/v2/terms-of-use |

Sports enum on the multi-sport paths: `NFL`, `MLB`, `NBA`, `NHL`, `PGA`, `NCAAF` (lowercase
works in the spec's own cURL samples).

## ⚠️ The free tier caps every ranking endpoint at 10 rows

**This is the single most important fact about this API and it is not in the spec.**
Verified live 2026-08-04.

Every response carries:

```json
{ "tier": "free", "public_api_limited": true, "limit": 10, "count": 174 }
```

`count` reports the true result size; `limit` is what you actually receive. So a
consensus-rankings call for RB says there are **174 ranked RBs** and hands back **10**.

**There is no pagination.** Verified — `limit`, `offset`, `page`, and `max_results` are
all silently ignored; `offset=10` returns the identical top 10 (same players, same ECR
1–10). Nothing in the spec exposes a cursor.

Observed caps: consensus-rankings 10 of 174 RB / 242 WR / 98 QB · projections 10 of 130 ·
rankings 10 of 1342 · player-points 10 · injuries 10 of 114.

### The one uncapped endpoint

`GET /nfl/players` **with no query parameters** returns `tier: "premium"` and the full
**8512-player** universe — and it carries ranking fields:

| Field | Populated for |
|---|---|
| `rank_ecr_half` | 862 players |
| `rank_adp_ppr` | 597 |
| `rank_ecr_ppr` | 518 |
| `rank_ecr` (STD) | 502 |
| `rank_adp` (STD) | 336 |

144 RBs carry a PPR ECR — deep enough for a 15-round board. This is the free tier's only
route to a full draft board, and it is what `python -m fantasypros board` uses.

**Adding any parameter breaks it.** `ecr=included` or `show=pos_rank` drops the response
back to `tier: "free"`, 10 rows. The client's `draft_board()` deliberately sends none.

### What is still capped, and why it matters

The board gives ranking **order** only. It does **not** give projected stat lines — and
stat lines are what custom scoring re-weighting needs. Projections remain capped at 10
per position (~60 players across all positions), which is not enough for a 150-pick
draft. See "Blockers for scoring re-weighting" below.

## Rate limits

**Not documented, and tighter than expected.** The initial probe issued ~25 calls spaced
0.4s apart and started taking 429s around call 20. Re-running the same calls spaced 3s
apart succeeded every time.

Practical guidance: **keep sustained request spacing at ≥3s**, and lean on the cache. A
429 in this client raises a distinct error and surfaces `retry-after`.

Note the probe's original output misreported `position=DST/FLX/ALL` as failures — those
were 429s from rate limiting, not invalid values. Re-tested with backoff: DST is valid
(32 defenses), FLX is valid but returns 0 rows, ALL is genuinely invalid.

## Endpoints

12 total. Seven are NFL-relevant; the rest are MLB/NBA-only.

### Rankings

**`GET /{sport}/{season}/consensus-rankings`** — the workhorse for draft prep.

| Param | In | Req | Notes |
|---|---|---|---|
| `sport` | path | ✓ | |
| `season` | path | ✓ | integer |
| `position` | query | ✓ | **No enum in spec.** Sample uses `RB`. Verify live. |
| `scoring` | query | | **No enum in spec.** Sample uses `PPR`. Verify live. |
| `type` | query | | **No enum in spec.** Likely `draft`/`weekly`/`ros` by analogy with `compare-players`. Verify live. |
| `week` | query | | integer |
| `include_idp` | query | | `true` |
| `experts` | query | | `show` \| `available` |
| `filters` | query | | comma-delimited expert IDs |

Returns 200 or 400. **These rankings are league-agnostic** — see CLAUDE.md Rule 3.

**`GET /{sport}/{season}/rankings`** — raw per-expert rankings.
`week` (0 = draft season), `player`, `filters`, `min`, `range`, `rankstats`,
`type=DRAFTERS`, `site_eligibility` (`AO|E|Y|C|CBSSP|FANSP|1|2|3|103|122`).

**`GET /{sport}/{season}/rankings/experts`** — expert list; source of the IDs `filters`
takes. Params: `position`, `type`, `scoring`, `include_overall=true`.

### Projections

**`GET /nfl/{season}/projections`**

| Param | In | Req | Notes |
|---|---|---|---|
| `season` | path | ✓ | |
| `position` | query | ✓ | no enum in spec |
| `week` | query | | **`week=0` = preseason projections** |
| `ros` | query | | boolean, default false — rest of season |
| `positions` | query | | **colon-delimited** list (not comma) |
| `players` | query | | |
| `filters` | query | | comma-delimited expert IDs |

MLB and NBA have their own projections paths with different params — not relevant here.

### Scoring

**`GET /nfl/{season}/player-points`** — actual points scored.
`position` (enum incl. `QB RB WR TE K DST` and IDP: `DE DT LB CB S DB`), `scoring`
(**`STD` | `PPR` | `HALF`** — the one properly-enumerated scoring param), `start`/`end`
week range, `min`.

Useful for backtesting a league's custom scoring against real outcomes, but note it only
offers three preset formats — **it will not compute your league's actual scoring.** That
re-weighting is ours to do.

### Players

**`GET /{sport}/players`** — player universe and metadata.
`player`, `update`, `ecr` (`included`|`excluded`), `show` (`pos_rank`), and
`external_ids` — maps FantasyPros IDs to `yahoo, espn, cbs, rts, fanduel, draftkings,
fantasydraft, rotogrinders, fleaflicker, rotowire, rotoworld, numberfire, fantrax, nfl,
mfl, tsn, onroto, xmlteam, ffwc, mlbam, nba`.

Note: **no Sleeper in that list.** If any league is on Sleeper, cross-platform player ID
mapping needs another route.

**`GET /{sport}/compare-players`** — `players` (✓), `position` (✓), `year`, `week`,
`experts`, `ranking_type` (`draft`|`weekly`|`ros`), `details` (`players`|`experts`|`all`).

### News & injuries

**`GET /{sport}/news`** — `limit` (default 25), `category`
(`injury`|`recap`|`transaction`|`rumor`|`breaking`), `fpid`, `order_by`
(`updated`|`created`, default `created`).

**`GET /{sport}/injuries`** — `year`, `week`, `include_minors=true`,
`include_probabilities=true`, `team_id`, `player_ids`.

Both go stale within hours in-season. Cache these with a short TTL — CLAUDE.md Rule 5.

### Not relevant here

`GET /mlb/{season}/projections`, `GET /nba/{season}/projections`, `GET /mlb/lineups`.

## Verified parameter values

The spec left these undocumented (empty enums, empty response schemas). Probed live
2026-08-04:

**consensus-rankings**

| Param | Verified values |
|---|---|
| `scoring` | `STD`, `PPR`, `HALF` |
| `type` | `draft`, `weekly`, `ros`, `dynasty`, `rookie` |
| `position` | `QB`, `RB`, `WR`, `TE`, `K`, `DST`, `OP` (superflex/overall, 547 players). `FLX` is accepted but returns 0 rows. **`ALL` returns 400 "Invalid Position".** |

**Endpoint access** — this key reaches all 9 NFL endpoints. `compare-players` requires
`players` as a colon-delimited ID string (`1234:56789`); calling it empty returns a
helpful 400.

**2026 data is live** — full ECR, ADP, and preseason projections are populated.

## Response shapes

**consensus-rankings** `players[]`: `player_id`, `player_name`, `player_team_id`,
`player_position_id`, `player_positions`, `player_eligibility`, `player_bye_week`,
`player_owned_avg` / `_espn` / `_yahoo`, `player_ecr_delta`, **`rank_ecr`, `rank_min`,
`rank_max`, `rank_ave`, `rank_std`, `pos_rank`, `tier`**, plus `sportsdata_id`,
`player_yahoo_id`, `cbs_player_id`.

The expert-spread fields (`rank_min`/`rank_max`/`rank_std`) and `tier` appear **only
here** — not on the uncapped board. They're the reason this endpoint stays useful despite
the 10-row cap: top-10 disagreement at a position is still signal.

**projections** `players[]`: `fpid`, `mflid`, `name`, `position_id`, `team_id`, `stats{}`.

`stats` for offense: `pass_att`, `pass_cmp`, `pass_yds`, `pass_tds`, `pass_ints`,
`pass_yds_300`, `pass_yds_400`, `rush_att`, `rush_yds`, `rush_tds`, `rush_yds_100`,
`rush_yds_200`, `rec_rec`, `rec_yds`, `rec_tds`, `rec_yds_100`, `rec_yds_200`, `fumbles`,
`ret_tds`, `2pt_tds`, `scrimage_yards_100/200`, plus precomputed `points`, `points_ppr`,
`points_half`.

`stats` for DST: `def_sack`, `def_int`, `def_ff`, `def_fr`, `def_safety`, `def_td`,
`def_retd`, `def_pa_a` … `def_pa_g` (points-allowed tiers).

**player-points** `players[]`: `player_id`, `player_name`, `position_id`, `team_id`,
`games`, `points`, `average`, `weeks{}` — per-week actual scores. Good for backtesting a
league's custom scoring against real outcomes.

## Blockers for scoring re-weighting

Two league rules **cannot be computed from FantasyPros projections at all**, at any tier
we can see:

1. **League A's 0.5 per rushing first down.** There is no first-down stat in the projection
   payload — not `rush_fd`, not receiving first downs. This has to be modeled (estimated
   from carries, yards, and goal-line/short-yardage role) or sourced elsewhere.
2. **League C's yards-allowed DST tiers.** DST projections carry points-allowed tiers
   (`def_pa_a`–`def_pa_g`) but **no yards-allowed projection**. Also needs another source.

And one structural blocker:

3. **Projected stat lines are capped at 10 per position** (~60 players total). Custom
   scoring re-weighting needs stat lines for the whole draftable pool, roughly 150–200
   players. The uncapped `/nfl/players` board gives ranking order but no stats.

Options, roughly in order of effort: request a higher API tier from FantasyPros
(api@fantasypros.com); pull projections from a second source with bulk access
(FantasyFootballAnalytics publishes downloadable projections; nflverse/`nfl_data_py` has
historical play-by-play from which first downs and yards allowed are directly derivable);
or accept ECR ordering as the base and apply league adjustments qualitatively rather than
numerically.

## What is not in this API

Worth being explicit, since it shapes what this project has to build itself:

- **No league import.** FantasyPros' web product imports leagues from ESPN/Yahoo/Sleeper;
  the public API exposes none of it. League settings are manual — hence `leagues/*.md`.
- **No custom scoring.** Only `STD`/`PPR`/`HALF` presets. Every league here needs its
  scoring applied by us on top of raw projections.
- **No Who Do I Start / trade analyzer.** Web-only.
- **No snap counts, target share, air yards, or route participation.** For advanced usage
  metrics, see `docs/resources.md`.
