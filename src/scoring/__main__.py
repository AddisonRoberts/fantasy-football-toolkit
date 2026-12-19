"""Per-league projected-points boards.

    python -m scoring board league-a --position RB --top 20
    python -m scoring compare league-a league-b --position RB
    python -m scoring validate          # prove the dot product reproduces Sleeper's own pts
    python -m scoring coverage league-a     # which league rules the projections can't score
"""

from __future__ import annotations

from scoring.season import SEASON, PRIOR

import argparse
import sys

from sleeper.client import SleeperClient, SleeperError, load_leagues

from .engine import compare, load_overrides, load_rules, score_projections
from sources import draftsharks as sharks_source
from sources import draftsharks_csv as sharks_csv
from sources import fpnotes
from sources import espn as espn_source
from sources.underdog import build_signals, load as load_underdog

from .blend import blend_projections, score_per_source
from .corrections import build_corrections
from .draft import (print_board, print_replacement_table, print_slot_plan, print_values,
                    print_vona)
from .live import (DraftState, apply_sleeper_picks, available, recommend, render,
                   is_espn_metadata_only, parse_espn_feed, resolve_name,
                   split_entries)
from .mock import run_mock, summarize_roster
from .sheet import build_sheet, render_sheet
from .uploads import diff_sources, load_rankings, normalize_name
from .volatility import build_volatility, fetch_weekly_series
from . import strategy as _strategy
from .vor import FLEX_SLOTS, build_vor_board, snake_picks


# Standard PPR, used only to prove the engine reproduces Sleeper's own pts_ppr.
# Offense only — so validation must be restricted to these positions. K and DST would
# never reconcile against a ruleset that contains no kicking or defensive rules.
VALIDATE_POSITIONS = {"QB", "RB", "WR", "TE", "FB"}
STD_PPR = {
    "pass_yd": 0.04, "pass_td": 4, "pass_int": -1, "pass_2pt": 2,
    "rush_yd": 0.1, "rush_td": 6, "rush_2pt": 2,
    "rec": 1, "rec_yd": 0.1, "rec_td": 6, "rec_2pt": 2, "fum_lost": -2,
}


def _rules_for(client: SleeperClient, slug: str, ttl: int | None):
    cfg = load_leagues().get(slug)
    if cfg is None:
        raise SleeperError(f"Unknown league {slug!r}")
    if cfg.get("platform") == "sleeper" and cfg.get("league_id"):
        return load_rules(slug, client.league(cfg["league_id"], ttl=ttl).payload)
    return load_rules(slug)


def _corrections(client: SleeperClient, ttl: int | None):
    """First-down estimates. Built from last season's actuals; see scoring.corrections."""
    return build_corrections(
        client.projections(SEASON, ttl=ttl).payload,
        client.stats(SEASON - 1, ttl=ttl).payload,
    )


def _board(client: SleeperClient, slug: str, ttl: int | None, *, correct: bool = True,
           blend: bool = True):
    """League-scored board. Blends ESPN into Sleeper unless disabled."""
    entry = client.projections(SEASON, ttl=ttl)
    rules = _rules_for(client, slug, ttl)
    corr = _corrections(client, ttl) if correct else None

    rows, records = entry.payload, {}
    if blend:
        try:
            ep = espn_source.load(SEASON)
            rows, records = blend_projections(entry.payload, ep.players, normalize_name)
            score_per_source(entry.payload, ep.players, rules, records,
                             normalize_name, corrections=corr)
        except Exception as exc:
            print(f"(ESPN blend unavailable, using Sleeper alone: {exc})\n")
            rows, records = entry.payload, {}

    board = score_projections(slug, rules, rows, corrections=corr)
    board.corrections = corr
    board.blend = records
    return entry, board



def _surname(name: str) -> str:
    """Last name for compact lists. 'KC Concepcion Jr.' printed as 'Jr.' before this."""
    parts = [w for w in name.split() if w.rstrip(".").lower() not in {"jr", "sr", "ii", "iii", "iv", "v"}]
    return parts[-1] if parts else name


def _locked_drop(p) -> str:
    """Both platforms hold a player whose game has started until the week rolls over."""
    return ("  [LOCKED — a waiver claim can drop him, an instant add cannot]"
            if getattr(p, "locked", False) else "")


def _override_banner(slug: str) -> str | None:
    """Loud notice when a board is built on values the platform contradicts."""
    ov, meta = load_overrides(slug)
    if not ov:
        return None
    lines = [f"SCORING OVERRIDE ACTIVE for {slug} — {len(ov)} rule(s) differ from the platform:"]
    for k, v in sorted(ov.items()):
        m = meta.get(k, {})
        was = m.get("platform_value_at_that_time", m.get("was", "?"))
        lines.append(f"   {k} = {v:g}   (platform still reports {was}; "
                     f"reported by {m.get('reported_by','?')} on {m.get('reported_on','?')})")
    lines.append("   This board uses the override. The PLATFORM will score by its own value")
    lines.append("   until someone updates it there — that is a real league problem, not just a")
    lines.append("   data one. Remove the override once `sleeper drift` confirms the change.")
    return "\n".join(lines)


def _overlays(client, ttl, *, signals=True, sharks=True, volatility=True):
    """Optional per-player overlays. Each degrades to None rather than failing the board."""
    vol, median_cv, sig, sk, note = None, 0.56, None, None, None
    if volatility:
        try:
            ids = {str(r["player_id"]): " ".join(
                       x for x in ((r.get("player") or {}).get("first_name"),
                                   (r.get("player") or {}).get("last_name")) if x)
                   for r in client.projections(SEASON, ttl=ttl).payload}
            vol, median_cv = build_volatility(
                fetch_weekly_series(client, SEASON - 1), ids, normalize_name)
        except Exception:
            pass
    if sharks:
        try:
            data = sharks_csv.load_csvs()
        except Exception:
            data = None
        if data:
            sk, note = sharks_csv.by_name(data, normalize_name), data.citation()
        else:
            try:
                sd = sharks_source.load()
                sk, note = sharks_source.by_name(sd, normalize_name), sd.citation()
            except Exception:
                pass
    if signals:
        try:
            sig = build_signals(load_underdog(), normalize_name)
        except Exception:
            pass
    return vol, median_cv, sig, sk, note


def _rookie_names(client, ttl=None) -> set[str]:
    """Players with no NFL snaps — from the FantasyPros rookie export and years_exp."""
    out: set[str] = set()
    try:
        rb = load_rankings()
        src = rb.source("fp_rookie")
        if src:
            out |= {p.name for p in src.players.values()}
    except (FileNotFoundError, ValueError):
        pass
    try:
        for meta in client.players(ttl=ttl).payload.values():
            if meta.get("years_exp") == 0 and meta.get("full_name"):
                out.add(meta["full_name"])
    except Exception:
        pass
    return out


def _load_notes(client, ttl=None):
    """Notes metrics, with rookie college figures held back. Keyed by normalized name."""
    try:
        nb = fpnotes.load(rookies=_rookie_names(client, ttl), normalize=normalize_name)
    except (FileNotFoundError, ValueError):
        return {}
    return {normalize_name(k): v for k, v in nb.items()}


def _vor_for(client, slug, ttl, *, adp_format="ppr"):
    """(rows, levels, teams, rounds, roster_positions) for a league — shared by draft/live."""
    cfg = load_leagues().get(slug)
    if cfg is None:
        raise SleeperError(f"Unknown league {slug!r}")
    _, board = _board(client, slug, ttl)

    if cfg.get("platform") == "sleeper" and cfg.get("league_id"):
        lg = client.league(cfg["league_id"], ttl=ttl).payload
        roster_positions, teams, rounds = lg["roster_positions"], lg["total_rosters"], 15
    else:
        roster_positions = cfg["roster_positions"]
        teams, rounds = cfg["teams"], cfg.get("draft_rounds", 15)

    try:
        ranks = load_rankings()
    except (FileNotFoundError, ValueError):
        ranks = None
    vol, _cv, sig, sk, _note = _overlays(client, ttl)

    try:
        meta = client.players(ttl=ttl).payload
    except Exception:
        meta = {}

    rows, levels = build_vor_board(
        board, roster_positions, teams, adp_field=f"adp_{adp_format}",
        rankings=ranks, signals=sig, normalize=normalize_name,
        blend=getattr(board, "blend", None), volatility=vol, sharks=sk,
        players_meta=meta,
    )
    return rows, levels, teams, rounds, roster_positions


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="scoring")
    p.add_argument("--ttl", type=int, default=None)
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("board", help="Projected points under one league's scoring")
    s.add_argument("league")
    s.add_argument("--position")
    s.add_argument("--top", type=int, default=25)
    s.add_argument("--no-ecr", action="store_true",
                   help="Skip the FantasyPros ECR/tier overlay from Uploaded-Rankings/")

    s = sub.add_parser("draft", help="VOR-ranked pre-draft board for one league")
    s.add_argument("league")
    s.add_argument("--position")
    s.add_argument("--top", type=int, default=60)
    s.add_argument("--slot", type=int, help="Your draft slot; marks your picks and plans rounds")
    s.add_argument("--scoring-format", default="ppr", choices=["ppr", "half_ppr", "std"],
                   help="Which ADP market to price against")
    s.add_argument("--values", action="store_true", help="Show over/undervalued players")
    s.add_argument("--plan", action="store_true", help="Show what's available at each of your picks")
    s.add_argument("--vona", action="store_true",
                   help="Value over next available: what waiting one round costs per position")
    s.add_argument("--replacement", action="store_true", help="Show replacement-level table")
    s.add_argument("--no-signals", action="store_true",
                   help="Skip the 2025 usage/efficiency overlay (Hayden Winks / Underdog)")
    s.add_argument("--no-sharks", action="store_true",
                   help="Skip Draft Sharks injury risk / DS-vs-consensus overlay")
    s.add_argument("--no-volatility", action="store_true",
                   help="Skip 2025 realised week-to-week volatility (floor/ceiling)")

    s = sub.add_parser("compare", help="Where two leagues' valuations diverge most")
    s.add_argument("a")
    s.add_argument("b")
    s.add_argument("--position")
    s.add_argument("--top", type=int, default=15)

    s = sub.add_parser("strategy", help="Draft shape for a league, from its own scoring")
    s.add_argument("league")
    s.add_argument("--slot", type=int, help="Your draft slot (defaults to leagues.json)")

    s = sub.add_parser("upside", help="High-ceiling late-round targets for a league")
    s.add_argument("league")
    s.add_argument("--top", type=int, default=25)
    s.add_argument("--position")
    s.add_argument("--min-adp", type=float, default=70.0,
                   help="Only players going this late or later (default 70)")
    s.add_argument("--have", default="",
                   help="Positions already rostered, e.g. QB,RB,RB,WR,TE — suppresses "
                        "positions you cannot start another of")

    s = sub.add_parser("notes", help="2025 Fantasy Points Data metrics from analyst notes")
    s.add_argument("league")
    s.add_argument("--metric", default="yards_per_route_run",
                   help="yards_per_route_run | target_share | first_read_share | "
                        "rec_yards_per_game | first_downs_per_route_run")
    s.add_argument("--position")
    s.add_argument("--min-adp", type=float, default=None,
                   help="Only players going this late or later — finds efficiency the "
                        "market has not priced")
    s.add_argument("--top", type=int, default=25)

    s = sub.add_parser("player", help="Everything known about one player, for a league")
    s.add_argument("league")
    s.add_argument("name", help="Name or fragment, e.g. 'bowers'")

    s = sub.add_parser("live", help="Live draft assistant — board updated as picks happen")
    s.add_argument("league")
    s.add_argument("--slot", type=int, help="Your draft slot (defaults to leagues.json)")
    s.add_argument("--refresh", type=float, default=8.0, help="Poll interval, seconds")
    s.add_argument("--top", type=int, default=12)
    s.add_argument("--manual", action="store_true",
                   help="Type picks yourself (required for ESPN — no public API)")
    s.add_argument("--feed", metavar="FILE",
                   help="Read an ESPN picks feed from a file and render once. "
                        "STATELESS: paste the WHOLE feed each time and it recomputes "
                        "from scratch, so nothing can drift out of sync.")
    s.add_argument("--draft-id", help="Attach to any Sleeper draft by id — e.g. a MOCK "
                                      "draft, which is not attached to your league. "
                                      "Take it from the draft URL.")
    s.add_argument("--once", action="store_true", help="Render once and exit")

    s = sub.add_parser("mock", help="Practice: full mock draft against simulated opponents")
    s.add_argument("league")
    s.add_argument("--slot", type=int, help="Your draft slot (defaults to leagues.json)")
    s.add_argument("--seed", type=int, help="Reproducible draft — replay the same opponents")
    s.add_argument("--top", type=int, default=10)
    s.add_argument("--auto", action="store_true",
                   help="Let the tool pick for you (best VOR) — shows what it would do")

    s = sub.add_parser("trade", help="Trade targets that improve BOTH teams, and when")
    s.add_argument("league")
    s.add_argument("--username", default="", help="Sleeper display name")
    s.add_argument("--top", type=int, default=8)

    s = sub.add_parser("usage",
                       help="Measured role from actual snaps and targets, not projections")
    s.add_argument("league")
    s.add_argument("--free", action="store_true", help="Only unowned players")
    s.add_argument("--username", default="", help="Sleeper display name (roster lookup)")
    s.add_argument("--position")
    s.add_argument("--min-share", type=float, default=0.05,
                   help="Opportunity share above the position median (default 0.05)")
    s.add_argument("--top", type=int, default=15)

    s = sub.add_parser("espn-rosters",
                       help="Rebuild an ESPN league's ownership file from a pasted "
                            "copy of its League Rosters page")
    s.add_argument("league")
    s.add_argument("paste", help="Text file holding the copied page")
    s.add_argument("--dry-run", action="store_true", help="Show the changes, write nothing")

    s = sub.add_parser("calibrate",
                       help="Score past weeks' projections against what happened")
    s.add_argument("league")
    s.add_argument("--through", type=int, required=True,
                   help="Last COMPLETED week to score (weeks 1..N are included)")
    s.add_argument("--by-position", action="store_true")

    s = sub.add_parser("week", help="Weekly: lineup, waiver upgrades, injuries")
    s.add_argument("league")
    s.add_argument("--week", type=int, required=True)
    s.add_argument("--username", default="", help="Sleeper display name (roster lookup)")
    s.add_argument("--waivers", action="store_true", help="Also scan free agents")
    s.add_argument("--injuries", action="store_true", help="Also scan league-wide injuries")
    s.add_argument("--all", action="store_true", help="Lineup + waivers + injuries")
    s.add_argument("--ranks", action="store_true",
                   help="Check the lineup against FantasyPros weekly positional ranks")
    s.add_argument("--started", default="",
                   help="ESPN only: comma-separated players whose game has kicked off and "
                        "whom you STARTED (default assumes locked players are benched)")

    s = sub.add_parser("sheet", help="Printable draft-day sheet — no tooling needed live")
    s.add_argument("league")
    s.add_argument("--slot", type=int)
    s.add_argument("--per-pick", type=int, default=8)
    s.add_argument("--rounds", type=int, default=12)
    s.add_argument("--out", help="Write to a file as well as printing")

    s = sub.add_parser("moves", help="What changed between two exports of the same ranking source")
    s.add_argument("--top", type=int, default=20)
    s.add_argument("--max-rank", type=int, default=200,
                   help="Ignore churn below this rank (default 200 — the draftable pool)")

    sub.add_parser("validate", help="Verify the engine reproduces Sleeper's own pts_ppr")

    s = sub.add_parser("coverage", help="League rules the projection feed cannot score")
    s.add_argument("league")

    args = p.parse_args(argv)
    client = SleeperClient()

    try:
        if args.command == "validate":
            entry = client.projections(SEASON, ttl=args.ttl)
            board = score_projections("std-ppr", STD_PPR, entry.payload)
            checked, exact, outliers = 0, 0, []
            for pl in board.players:
                ref = pl.stats.get("pts_ppr")
                if ref is None or pl.position not in VALIDATE_POSITIONS:
                    continue
                checked += 1
                d = pl.points - ref
                if abs(d) < 0.011:
                    exact += 1
                else:
                    outliers.append((d, pl))

            rate = exact / checked if checked else 0.0
            print(f"# {entry.citation()}\n")
            print(f"Recomputed standard PPR from raw stats vs Sleeper's own pts_ppr.")
            print(f"Offensive skill positions only — the reference ruleset has no K/DST rules.")
            print(f"  players checked : {checked}")
            print(f"  exact to ±0.01  : {exact}  ({rate:.1%})")
            if outliers:
                print(f"  mismatches      : {len(outliers)}")
                for d, pl in sorted(outliers, key=lambda x: -abs(x[0]))[:5]:
                    print(f"      {d:+7.2f}  {pl.name} ({pl.position})")
                print("\n  Known: two-way players (e.g. Travis Hunter) carry a pts_ppr that"
                      "\n  its own stat line does not reproduce. Isolated, not systematic.")
            # A systematic key change would break far more than a handful of players.
            ok = rate >= 0.98
            print(f"\n{'PASS' if ok else 'FAIL'} — dot product is "
                  f"{'sound' if ok else 'BROKEN; projection stat keys may have changed'}")
            return 0 if ok else 1

        if args.command == "coverage":
            entry, board = _board(client, args.league, args.ttl)
            print(f"# {entry.citation()}\n")
            if (w := _override_banner(args.league)):
                print(f"{w}\n")
            print(f"{args.league}: {len(board.rules)} scoring rules, "
                  f"{len(board.players)} players projected\n")
            if board.unscored_rules:
                print("RULES THE PROJECTIONS CANNOT SCORE (treated as absent, not zero):")
                for k in board.unscored_rules:
                    print(f"   {k:22} {board.rules[k]:+g}")
                print("\nAny recommendation sensitive to these must say so.")
            else:
                print("All scoring rules are covered by the projection feed.")
            if board.unused_stats:
                print(f"\nProjected stats this league does not score: "
                      f"{', '.join(board.unused_stats)}")
            return 0

        if args.command == "board":
            entry, board = _board(client, args.league, args.ttl)
            players = board.by_position(args.position) if args.position else board.players

            ranks = None
            if not args.no_ecr:
                try:
                    ranks = load_rankings()
                except FileNotFoundError:
                    pass  # ECR overlay is optional; the board stands on its own

            print(f"# {entry.citation()}")
            if ranks:
                print(f"# {ranks.citation()}")
            print(f"# {args.league} scoring applied to Sleeper projections "
                  f"({len(board.players)} players)\n")
            if ranks and (w := ranks.staleness_warning()):
                print(f"{w}\n")

            head = f"{'#':>4} {'POS#':>5} {'PTS':>8}  {'POS':4} {'TM':4} {'PLAYER':24}"
            print(head + (f"{'ECR':>5} {'TIER':>5} {'BYE':>4}  DIVERGENCE" if ranks else ""))
            for pl in players[: args.top]:
                line = (f"{pl.rank:>4} {pl.pos_rank:>5} {pl.points:>8.1f}  "
                        f"{pl.position:4} {str(pl.team or '-'):4} {pl.name:24}")
                if ranks:
                    r = ranks.get(pl.name)
                    if r:
                        # Positive = this league values him higher than consensus does.
                        gap = r.rank - pl.rank
                        flag = f"{gap:+d} vs ECR" if abs(gap) >= 15 else ""
                        line += f"{r.rank:>5} {str(r.tier or '-'):>5} {str(r.bye or '-'):>4}  {flag}"
                    else:
                        line += f"{'—':>5} {'—':>5} {'—':>4}  (no ECR match)"
                print(line)

            if ranks:
                matched = sum(1 for pl in board.players if ranks.get(pl.name))
                print(f"\nECR matched for {matched}/{len(board.players)} projected players.")
            if board.unscored_rules:
                print(f"NOTE: {len(board.unscored_rules)} scoring rule(s) unscorable from "
                      f"this feed — run `coverage {args.league}`.")
            return 0

        if args.command == "draft":
            cfg = load_leagues().get(args.league)
            if cfg is None:
                raise SleeperError(f"Unknown league {args.league!r}")
            entry, board = _board(client, args.league, args.ttl)

            # Roster shape: live from Sleeper, or from the league's scoring JSON for ESPN.
            if cfg.get("platform") == "sleeper" and cfg.get("league_id"):
                lg = client.league(cfg["league_id"], ttl=args.ttl).payload
                roster_positions = lg["roster_positions"]
                teams = lg["total_rosters"]
                rounds = 15
            else:
                roster_positions = cfg["roster_positions"]
                teams = cfg["teams"]
                rounds = cfg.get("draft_rounds", 15)

            ranks = None
            try:
                ranks = load_rankings()
            except FileNotFoundError:
                pass

            vol, median_cv = None, 0.56
            if not args.no_volatility:
                try:
                    ids = {str(r["player_id"]): " ".join(
                               x for x in ((r.get("player") or {}).get("first_name"),
                                           (r.get("player") or {}).get("last_name")) if x)
                           for r in client.projections(SEASON, ttl=args.ttl).payload}
                    series = fetch_weekly_series(client, SEASON - 1)
                    vol, median_cv = build_volatility(series, ids, normalize_name)
                except Exception as exc:
                    print(f"(volatility unavailable: {exc})\n")

            sharks, sharks_note = None, None
            if not args.no_sharks:
                # Prefer the uploaded CSVs (250 players, all three tables) over the
                # scraped free tier (150, rankings only).
                try:
                    csv_data = sharks_csv.load_csvs()
                except Exception:
                    csv_data = None
                if csv_data:
                    sharks = sharks_csv.by_name(csv_data, normalize_name)
                    sharks_note = csv_data.citation()
                else:
                    try:
                        sd = sharks_source.load()
                        sharks = sharks_source.by_name(sd, normalize_name)
                        sharks_note = sd.citation()
                    except Exception as exc:
                        print(f"(Draft Sharks unavailable: {exc})\n")

            signals = None
            if not args.no_signals:
                try:
                    ud = load_underdog()
                    signals = build_signals(ud, normalize_name)
                except Exception as exc:  # network/shape change — board still stands
                    print(f"(2025 usage signals unavailable: {exc})\n")

            rows, levels = build_vor_board(
                board, roster_positions, teams,
                adp_field=f"adp_{args.scoring_format}", rankings=ranks,
                signals=signals, normalize=normalize_name,
                blend=getattr(board, 'blend', None), volatility=vol,
                sharks=sharks,
            )
            slot = args.slot or cfg.get("draft_slot")

            print(f"# {entry.citation()}")
            if ranks:
                print(f"# {ranks.citation()}")
            if sharks_note:
                print(f"# {sharks_note}")
            print(f"# {cfg.get('name', args.league)} — {teams} teams, "
                  f"starters: {[p for p in roster_positions if p not in ('BN','IR','TAXI')]}")
            print(f"# VOR = projected points under THIS league's scoring, minus replacement\n")
            if ranks and (w := ranks.staleness_warning()):
                print(f"{w}\n")
            if ranks and (w := ranks.truncation_warning()):
                print(f"{w}\n")
            if (w := _override_banner(args.league)):
                print(f"{w}\n")
            corr = getattr(board, "corrections", None)
            scored_fd = [k for k in ("rush_fd", "rec_fd", "pass_fd") if board.rules.get(k)]
            if corr and scored_fd:
                print(f"ESTIMATED INPUT — this league scores {', '.join(scored_fd)}, and "
                      f"{corr.describe()}\n"
                      f"Those points are modelled, not projected (CLAUDE.md Rule 6).\n")
            if board.unscored_rules:
                print(f"WARNING: {len(board.unscored_rules)} scoring rule(s) not scorable from "
                      f"the projection feed — run `coverage {args.league}`. Affects K/DST most.\n")

            if vol:
                # Same number, opposite reading depending on what the league pays for.
                if "winner take all" in str(cfg.get("payout", "")).lower():
                    print(f"CV = 2025 week-to-week volatility (pool median {median_cv:.0%}). "
                          f"This league is WINNER-TAKE-ALL, so second place pays nothing:\n"
                          f"high CV is an ASSET here — you need the tail outcome, not a "
                          f"reliable third-place finish.\n")
                else:
                    print(f"CV = 2025 week-to-week volatility (pool median {median_cv:.0%}). "
                          f"This league pays for reaching and surviving the playoffs, so "
                          f"floor generally beats ceiling.\n")

            if args.replacement:
                print_replacement_table(levels, teams)
                print()

            print_board(rows, league=args.league, top=args.top, position=args.position,
                        slot=slot, teams=teams, rounds=rounds, rankings=ranks,
                        median_cv=median_cv)
            if slot:
                print(f"\n  '<<' marks picks at slot {slot}: "
                      f"{snake_picks(slot, teams, rounds)[:6]}...")

            if args.values:
                print_values(rows, undervalued=True)
                print_values(rows, undervalued=False)
            if args.vona and slot:
                print_vona(rows, slot, teams, rounds)
            if args.plan and slot:
                print_slot_plan(rows, slot, teams, rounds)
            return 0

        if args.command == "live":
            import os
            import time

            cfg = load_leagues().get(args.league)
            if cfg is None:
                raise SleeperError(f"Unknown league {args.league!r}")
            slot = args.slot or cfg.get("draft_slot")
            if not slot:
                raise SleeperError(
                    f"No draft slot known for {args.league!r}. Pass --slot N."
                )

            rows, levels, teams, rounds, roster_positions = _vor_for(client, args.league, args.ttl)
            by_id = {str(r.player.player_id): r for r in rows}
            state = DraftState(teams=teams, rounds=rounds, my_slot=slot,
                               roster_positions=roster_positions)
            state.levels = levels

            # --feed: one-shot, stateless. The whole feed is re-parsed every time, so
            # there is no accumulated state to get out of step with the real draft --
            # which is the failure mode of typing picks in one at a time.
            if args.feed:
                text = open(args.feed, encoding="utf-8").read()
                picks, is_feed = parse_espn_feed(text, teams)
                if not is_feed:
                    raise SleeperError(
                        f"{args.feed} does not look like an ESPN picks feed "
                        "(expected lines like '* Jahmyr Gibbs / DET RB')."
                    )
                my_name = (cfg.get("my_team_name") or "").strip().lower()
                unmatched = []
                for e in picks:
                    key = normalize_name(e["name"])
                    if key in state.drafted_names:
                        continue
                    match = next((r for r in rows if normalize_name(r.name) == key), None)
                    if match is None:
                        hits, _ = resolve_name(
                            e["name"],
                            [r for r in rows
                             if normalize_name(r.name) not in state.drafted_names],
                            normalize_name)
                        match = hits[0] if len(hits) == 1 else None
                    if match is None:
                        unmatched.append(f"{e['name']} ({e['position']})")
                        continue
                    state.drafted_names.add(normalize_name(match.name))
                    pick_no = e["pick_no"] or (len(state.pick_log) + 1)
                    state.pick_log.append((pick_no, match.name, match.position))
                    ft = (e.get("fantasy_team") or "").strip().lower()
                    mine = (ft == my_name) if (ft and my_name) else (pick_no in state.my_picks)
                    if mine:
                        state.my_players.append(match)
                state.pick_log.sort(key=lambda t: t[0])

                if (w := _override_banner(args.league)):
                    print(f"{w}\n")
                print(f"{cfg.get('name', args.league)} — from feed, slot {slot}  "
                      f"[{len(state.pick_log)} picks read]")
                if unmatched:
                    print(f"UNMATCHED ({len(unmatched)}) — check these are real players: "
                          + ", ".join(unmatched[:8]))
                print("=" * 100)
                print(render(rows, state, top=args.top))
                return 0

            manual = args.manual or cfg.get("platform") != "sleeper"
            draft_id = args.draft_id
            if draft_id and manual and cfg.get("platform") != "sleeper":
                raise SleeperError(
                    f"--draft-id reads a Sleeper draft, but {args.league!r} is on "
                    f"{cfg.get('platform')}. Use a Sleeper league for mock practice."
                )
            if args.draft_id:
                manual = False

            if not manual:
                if draft_id is None:
                    drafts = client.drafts(cfg["league_id"], ttl=0).payload
                    if not drafts:
                        raise SleeperError("No draft found for this league.")
                    draft_id = drafts[0]["draft_id"]

                dobj = client.draft(draft_id, ttl=0).payload
                dset = dobj.get("settings") or {}
                # A mock draft has its own team count and length — use them for the pick
                # maths, but keep THIS league's scoring and lineup, which is the point of
                # practising in it.
                m_teams = dset.get("teams") or teams
                m_rounds = dset.get("rounds") or rounds
                if (m_teams, m_rounds) != (teams, rounds):
                    print(f"NOTE: this draft is {m_teams} teams x {m_rounds} rounds; "
                          f"{args.league} is {teams} x {rounds}.\n"
                          f"      Using the draft's shape for pick numbers, and "
                          f"{args.league}'s scoring and lineup for values.\n")
                teams, rounds = m_teams, m_rounds

                # Find your own slot from draft_order rather than trusting a default —
                # a mock assigns slots randomly and it will not be your league slot.
                if not args.slot:
                    order = dobj.get("draft_order") or {}
                    uname = cfg.get("my_username")
                    if order and uname:
                        try:
                            uid = str((client.user(uname).payload or {}).get("user_id"))
                            if uid in order:
                                slot = order[uid]
                                print(f"Detected your slot in this draft: {slot}\n")
                        except Exception:
                            pass
                    if not order:
                        print("NOTE: draft order not set yet — using slot "
                              f"{slot} from leagues.json. Re-run once the order is "
                              "drawn, or pass --slot N.\n")
                state = DraftState(teams=teams, rounds=rounds, my_slot=slot,
                                   roster_positions=roster_positions)
                state.levels = levels

            def show():
                # Only clear when attached to a real terminal — piping or redirecting
                # otherwise emits terminal noise into the output.
                if not args.once and sys.stdout.isatty():
                    os.system("clear" if os.name != "nt" else "cls")
                if (w := _override_banner(args.league)):
                    print(w)
                print(f"{cfg.get('name', args.league)} — live draft, slot {slot}"
                      + ("  [MANUAL ENTRY]" if manual else f"  [auto, draft {draft_id}]"))
                print("=" * 100)
                print(render(rows, state, top=args.top))

            if manual:
                show()
                if args.once:
                    return 0
                print("\nType a drafted player (surname is usually enough), "
                      "'undo', or 'q' to quit.")
                while True:
                    try:
                        raw = input("> ").strip()
                    except (EOFError, KeyboardInterrupt):
                        print()
                        return 0
                    if raw.lower() in {"q", "quit", "exit"}:
                        return 0
                    if raw.lower() == "undo":
                        if state.pick_log:
                            _, nm, _ = state.pick_log.pop()
                            state.drafted_names.discard(normalize_name(nm))
                            state.my_players[:] = [
                                p for p in state.my_players if p.name != nm
                            ]
                        show()
                        continue
                    if not raw:
                        show()
                        continue

                    # A lone "R1, P2 - Team Name" line arrives when a multi-line paste
                    # is delivered a line at a time. Drop it without comment.
                    if is_espn_metadata_only(raw):
                        continue

                    # An ESPN picks-feed paste is handled by a dedicated parser, because
                    # its metadata lines ("R1, P2 - Lamb Chops") contain fantasy team
                    # names that often embed player surnames. Treating those as picks
                    # would silently draft CeeDee Lamb or Joe Mixon and poison the board.
                    espn_picks, is_feed = parse_espn_feed(raw, teams)
                    if is_feed:
                        added, problems = [], []
                        my_name = (cfg.get("my_team_name") or "").strip().lower()
                        for e in espn_picks:
                            key = normalize_name(e["name"])
                            if key in state.drafted_names:
                                continue  # already entered; re-pasting is safe
                            match = next((r for r in rows if normalize_name(r.name) == key), None)
                            if match is None:
                                hits, _ = resolve_name(
                                    e["name"],
                                    [r for r in rows
                                     if normalize_name(r.name) not in state.drafted_names],
                                    normalize_name)
                                match = hits[0] if len(hits) == 1 else None
                            if match is None:
                                problems.append(f"{e['name']!r} ({e['position']}): no match")
                                continue
                            state.drafted_names.add(normalize_name(match.name))
                            pick_no = e["pick_no"] or state.on_the_clock
                            state.pick_log.append((pick_no, match.name, match.position))
                            # Identify your own picks by fantasy team name when the
                            # metadata line is present -- robust even if the paste is
                            # partial or out of order. When lines arrive one at a time
                            # there IS no metadata, so fall back to pick arithmetic.
                            # Without this fallback your own picks are never recorded and
                            # "still need" stays wrong for the whole draft.
                            ft = (e.get("fantasy_team") or "").strip().lower()
                            mine = (ft == my_name) if (ft and my_name) else (pick_no in state.my_picks)
                            if mine:
                                state.my_players.append(match)
                            added.append(match)
                        state.pick_log.sort(key=lambda t: t[0])
                        show()
                        if added:
                            print(f"\n  entered {len(added)} pick(s) from ESPN feed: "
                                  + ", ".join(f"{p.name}" for p in added[:8])
                                  + ("..." if len(added) > 8 else ""))
                        for pr in problems:
                            print(f"  !! {pr}")
                        print("\nPaste more of the feed, or type names. 'undo', 'q' to quit.")
                        continue

                    # Otherwise: free-form. One line may hold several picks, typed as
                    # "gibbs, chase, nacua". Each resolves independently.
                    entries = split_entries(raw)
                    added, problems = [], []
                    for entry in entries:
                        undrafted = [r for r in rows
                                     if normalize_name(r.name) not in state.drafted_names]
                        hits, how = resolve_name(entry, undrafted, normalize_name)
                        if not hits:
                            problems.append(f"{entry!r}: no undrafted match")
                            continue
                        if len(hits) > 1:
                            problems.append(
                                f"{entry!r}: ambiguous — "
                                + ", ".join(f"{h.name} ({h.position})" for h in hits[:4]))
                            continue
                        pick = hits[0]
                        pick_no = state.on_the_clock
                        state.drafted_names.add(normalize_name(pick.name))
                        state.pick_log.append((pick_no, pick.name, pick.position))
                        if pick_no in state.my_picks:
                            state.my_players.append(pick)
                        added.append(pick)

                    show()
                    if added:
                        print("\n  entered: " + ", ".join(
                            f"{p.name} ({p.position})" for p in added))
                    for pr in problems:
                        print(f"  !! {pr}")
                    print("\nType picks (several at once is fine), 'undo', or 'q'.")

            # Sleeper: poll the live pick feed.
            while True:
                picks = client.draft_picks(draft_id, ttl=0).payload or []
                apply_sleeper_picks(state, picks, by_id)
                show()
                if args.once:
                    return 0
                if state.picks_made >= teams * rounds:
                    print("\nDraft complete.")
                    return 0
                print(f"\n(refreshing every {args.refresh:.0f}s — Ctrl-C to stop)")
                try:
                    time.sleep(args.refresh)
                except KeyboardInterrupt:
                    print()
                    return 0

        if args.command == "trade":
            from .lineup import load_roster, roster_positions_for
            from .advice import bye_report
            from . import trades as td

            cfg = load_leagues().get(args.league)
            if cfg is None:
                raise SleeperError(f"Unknown league {args.league!r}")
            rows, levels, _t, _r, _rp = _vor_for(client, args.league, args.ttl)
            by_id = {str(r.player.player_id): r for r in rows}
            rp = roster_positions_for(client, args.league, cfg, args.ttl)
            R, me, unresolved, stamp = {}, None, [], ""

            if cfg.get("platform") == "sleeper" and cfg.get("league_id"):
                lid = cfg["league_id"]
                users = {u["user_id"]: ((u.get("metadata") or {}).get("team_name")
                                        or u.get("display_name") or "?")
                         for u in (client.users(lid, ttl=0).payload or [])}
                for r in (client.rosters(lid, ttl=0).payload or []):
                    who = users.get(r.get("owner_id"), "?")
                    R[who] = [by_id[str(p)] for p in (r.get("players") or [])
                              if str(p) in by_id]
                want = (args.username or cfg.get("my_username") or "").strip().lower()
                for u in (client.users(lid, ttl=0).payload or []):
                    if (u.get("display_name") or "").lower() == want:
                        me = users.get(u["user_id"])
            else:
                # No API — but a transcription of the platform's own League Rosters page
                # carries everything this needs: who owns whom, for every team. Without
                # it there is nothing to search and the command has to refuse.
                from .espn_activity import load_league_rosters, league_rosters_file

                lr, age = load_league_rosters(args.league)
                if not lr.complete:
                    raise SleeperError(
                        f"{args.league} has no API, so other teams' rosters must be "
                        f"supplied. Transcribe the league's Rosters page into "
                        f"{league_rosters_file(args.league)} — see the file header for "
                        f"the format — and re-run.")
                by_name = {normalize_name(r.player.name): r for r in rows}
                by_def = {(r.player.team or "").upper(): r
                          for r in rows if r.position == "DEF"}
                for team, squad in lr.squads.items():
                    picked = []
                    for name, nfl, pos in squad:
                        hit = (by_def.get(nfl) if pos == "DEF"
                               else by_name.get(normalize_name(name)))
                        if hit is None:
                            unresolved.append(f"{name} ({team})")
                        else:
                            picked.append(hit)
                    R[team] = picked
                mine_file, _a = load_roster(client, args.league, cfg,
                                            username=args.username)
                mykeys = {normalize_name(n) for n in mine_file}
                me = max(R, key=lambda t: sum(
                    1 for p in R[t] if normalize_name(p.player.name) in mykeys))
                stamp = (f"rosters transcribed {age:.1f}d ago from "
                         f"{league_rosters_file(args.league)}")

            if me is None or me not in R:
                raise SleeperError("could not identify your team; pass --username")

            def _br(pl, rpx):
                return bye_report(pl, rpx, levels)

            shapes = {t: td.shape(t, v, rp, levels, bye_report=_br)
                      for t, v in R.items()}

            print(f"{cfg.get('name', args.league)} — TRADE BOARD")
            print("=" * 92)
            print("Season projections under this league's scoring. A trade is a "
                  "rest-of-season bet, so this is NOT the weekly matchup number.")
            if stamp:
                print(f"You are {me}. {stamp} — re-export after any move.")
            if unresolved:
                print(f"  !! {len(unresolved)} roster entries could not be matched to a "
                      f"projected player and are missing from the search: "
                      f"{', '.join(unresolved[:8])}"
                      + (" ..." if len(unresolved) > 8 else ""))
            print()

            mine = shapes[me]
            sur = ", ".join(f"{k} x{len(v)} ({', '.join(p.name.split()[-1] for p in v)})"
                            for k, v in mine.surplus.items()) or "none"
            print(f"YOUR SHAPE — {mine.total} projected")
            print(f"  tradeable surplus: {sur}")
            print(f"  slots you fill below replacement: {mine.weak_slots or 'none'}")
            if mine.hollow:
                print(f"  !! slots this total fills with somebody NOT PLAYING: "
                      f"{', '.join(mine.hollow)} — the 2207-style number above counts "
                      f"him at his healthy season total.")

            print("\nWHO IS UNDER PRESSURE (why they would deal)")
            any_trig = False
            for t, sh in sorted(shapes.items(), key=lambda kv: -kv[1].total):
                if t == me or not sh.triggers:
                    continue
                any_trig = True
                need = ", ".join(sh.weak_slots) or "-"
                print(f"  {t[:26]:27}{sh.total:>8.1f}  needs {need:10} "
                      f"| {'; '.join(sh.triggers[:2])}")
            if not any_trig:
                print("  nobody — no injured starters, no bye crunch, no structural hole.")
                print("  This is the honest answer: without pressure, a fair offer gets "
                      "declined. Re-run after an injury.")

            ideas = td.find_trades(me, R, rp, levels, shapes=shapes, limit=args.top)
            print("\nOFFERS THAT IMPROVE BOTH TEAMS")
            if not ideas:
                print("  none. Every combination tested leaves one side worse off.")
            def _tag(p):
                st = (getattr(p, "status", "") or "").strip()
                return f" [{st}]" if st else ""

            for t in ideas:
                g = ", ".join(f"{p.name} ({p.points:.0f}){_tag(p)}" for p in t.give)
                r = ", ".join(f"{p.name} ({p.points:.0f}){_tag(p)}" for p in t.get)
                print(f"  you +{t.my_gain:>5.1f} / them +{t.their_gain:>5.1f}   "
                      f"{t.partner[:28]}")
                print(f"      send {g}")
                print(f"      get  {r}")
                hurt = td.sidelined_in(list(t.give) + list(t.get))
                if hurt:
                    print(f"      !! {', '.join(p.name for p in hurt)} ruled out — those "
                          f"points are a healthy-season projection. Both gains above are "
                          f"overstated by however long he misses.")
                if t.hollow_mine:
                    print(f"      !! HOLLOW SLOT — this leaves YOU starting somebody who "
                          f"is not playing: {', '.join(t.hollow_mine)}. The gain counts "
                          f"him at his healthy season total; those weeks have nobody.")
                if t.hollow_theirs:
                    print(f"      !! Leaves THEM starting somebody who is not playing: "
                          f"{', '.join(t.hollow_theirs)} — expect them to see it too.")
                if t.reasons:
                    print(f"      why now: {'; '.join(t.reasons[:2])}")
            print("\nRanked by the SMALLER of the two gains — that is what decides "
                  "whether they say yes.")
            return 0

        if args.command == "espn-rosters":
            from pathlib import Path as _P
            from .espn_activity import (parse_league_rosters_paste, render_league_rosters,
                                        league_rosters_file, load_league_rosters)
            from .lineup import load_manual_roster
            from .uploads import normalize_name as _nn

            cfg = load_leagues().get(args.league) or {}
            teams = parse_league_rosters_paste(_P(args.paste).read_text(encoding="utf-8"))
            want = int(cfg.get("teams") or 10)
            # A partial copy would silently free every player on the teams it missed.
            # Absence from this file is treated as PROOF a player is free, so refuse.
            if len(teams) != want:
                raise SystemExit(f"Found {len(teams)} teams in {args.paste}, expected "
                                 f"{want}: {[t[0] for t in teams]}. Copy the whole page.")
            cap = len([x for x in (cfg.get("roster_positions") or [])]) or 16
            for name, _rec, players in teams:
                if not players or len(players) > cap:
                    raise SystemExit(f"{name}: {len(players)} players parsed — the paste "
                                     f"looks malformed. Nothing written.")

            mine, _age = load_manual_roster(args.league)
            mine_keys = {_nn(x) for x in mine}
            me = max(teams, key=lambda t: len(mine_keys & {_nn(p.name) for p in t[2]}))
            mine_paste = {_nn(p.name) for p in me[2] if p.pos not in {"D/ST", "DST", "DEF"}}

            old, _ = load_league_rosters(args.league)
            old_owner = dict(old.owner_by_name)
            new_owner = {_nn(p.name): t[0] for t in teams for p in t[2]
                         if p.pos not in {"D/ST", "DST", "DEF"}}
            names = {_nn(p.name): p.name for t in teams for p in t[2]}
            freed = sorted(k for k in old_owner if k not in new_owner)
            added = sorted(k for k in new_owner if k not in old_owner)

            print(f"{len(teams)} teams parsed; you are {me[0]} ({me[1]}).")
            print(f"  newly rostered ({len(added)}): "
                  + ", ".join(f"{names[k]} -> {new_owner[k]}" for k in added))
            print(f"  now FREE ({len(freed)}): " + ", ".join(freed))
            # Your roster file is hand-kept; the paste is ESPN's own word.
            miss = sorted(k for k in mine_paste if k not in mine_keys)
            extra = sorted(k for k in mine_keys if k not in mine_paste
                           and not any(w in k for w in ("ravens", "d st", "dst")))
            if miss or extra:
                print(f"  !! your roster file disagrees with ESPN — on ESPN, not in the "
                      f"file: {miss or '-'}; in the file, not on ESPN: {extra or '-'}")
            else:
                print("  your roster file matches ESPN.")

            path = league_rosters_file(args.league)
            text = path.read_text(encoding="utf-8") if path.exists() else ""
            import re as _re
            import time
            m = _re.search(r"^## ", text, _re.M)
            header = text[:m.start()] if m else "# ESPN League Rosters\n"
            header = _re.sub(r"refreshed \S+ from .*?\.", time.strftime(
                "refreshed %Y-%m-%d from a pasted copy of the page (all ten teams)."),
                header, count=1)
            if args.dry_run:
                print("  (dry run — nothing written)")
            else:
                path.write_text(render_league_rosters(teams, header, me[0]),
                                encoding="utf-8")
                print(f"  wrote {path}")
            return 0

        if args.command == "usage":
            from . import usage as us
            from .weekly import weekly_board
            from .lineup import load_roster, resolve
            from . import waivers as wv

            cfg = load_leagues().get(args.league)
            if cfg is None:
                raise SleeperError(f"Unknown league {args.league!r}")
            rules = _rules_for(client, args.league, args.ttl)
            u = us.build(client, ttl=args.ttl)
            wk = client.state(ttl=0).payload.get("week") or 1
            players, _rep = weekly_board(client, args.league, wk, rules, ttl=args.ttl)
            roster, rr = load_roster(client, args.league, cfg, username=args.username)
            mine, _m = resolve(roster, players, rr["source"])
            my_ids = {p.player_id for p in mine}
            owned, _k = wv.league_ownership(client, cfg, ttl=args.ttl, players=players,
                                            league_slug=args.league)
            season_rows = {}
            try:
                _sr, *_ = _vor_for(client, args.league, args.ttl)
                season_rows = {x.player.player_id: x for x in _sr}
            except Exception:
                pass
            finds = us.find_roles(u, season_rows, owned, my_ids, free_only=args.free,
                                  limit=args.top, min_share=args.min_share)
            if args.position:
                finds = [f for f in finds
                         if f.usage.position == args.position.upper()][:args.top]
            games = max((f.usage.games for f in finds), default=0)
            print(f"{cfg.get('name', args.league)} — MEASURED ROLE, {games} game(s) played")
            print("=" * 92)
            print("Snaps and targets that actually happened, NOT a projection. Ranked on\n"
                  "opportunity share (targets + carries) ABOVE THE POSITION'S OWN MEDIAN,\n"
                  "never on efficiency — the point is to find the role before the\n"
                  "production arrives. `+pos` is that edge.\n")
            print(f"  {'':3}{'player':21}{'tm':4}{'+pos':>6}{'tgt%':>6}{'snp%':>6}"
                  f"{'tg/g':>6}{'PPR':>7}{'VOR':>8}  owner")
            for f in finds:
                x = f.usage
                def pct(v):
                    return f"{v:.0%}" if v is not None else "  -"
                print(f"  {x.position:3}{x.name[:20]:21}{x.team:4}"
                      f"{f'+{f.edge:.0%}':>6}{pct(x.target_share):>6}"
                      f"{pct(x.snap_share):>6}{x.targets_per_game:>6.1f}{x.ppr:>7.1f}"
                      f"{(f'{f.vor:.0f}' if f.vor is not None else '-'):>8}  "
                      f"{f.owner[:18]}")
                if f.why:
                    print(f"       {'; '.join(f.why)}")
            print(f"\n  {games} game(s) is a tiny sample. Snap share stabilises within a\n"
                  f"  few weeks, target share takes longer, efficiency barely stabilises at\n"
                  f"  all — so read this as 'look at him', never as a projection.")
            return 0

        if args.command == "calibrate":
            from .calibrate import calibrate

            cfg = load_leagues().get(args.league)
            if cfg is None:
                raise SleeperError(f"Unknown league {args.league!r}")
            if cfg.get("platform") != "sleeper" or not cfg.get("league_id"):
                raise SleeperError(
                    f"{args.league} has no API, so per-player actual scores cannot be "
                    f"read. Calibration works for the Sleeper leagues only.")
            rules = _rules_for(client, args.league, args.ttl)
            cal = calibrate(client, args.league, rules, cfg["league_id"],
                            weeks=list(range(1, args.through + 1)), ttl=args.ttl)
            print(f"{cfg.get('name', args.league)} — CALIBRATION, weeks "
                  f"{cal.weeks[0]}-{cal.weeks[-1]}")
            print("=" * 92)
            if not cal.n:
                print("  no completed weeks with both a projection and a result.")
                return 0
            a, b = cal.adjusted, cal.blind
            print(f"{cal.n} rostered player-weeks projected above {3.0:.0f} points.\n")
            print(f"{'':26}{'bias':>9}{'mean abs err':>15}{'median abs err':>17}")
            print(f"  {'matchup-adjusted':24}{a['mean']:>+9.2f}{a['mae']:>15.2f}"
                  f"{a['median_ae']:>17.2f}")
            print(f"  {'matchup-blind (base)':24}{b['mean']:>+9.2f}{b['mae']:>15.2f}"
                  f"{b['median_ae']:>17.2f}")
            print()
            helped = cal.matchup_helped
            if abs(helped) < 0.25:
                print(f"  The matchup adjustment is INDISTINGUISHABLE from no adjustment "
                      f"here ({helped:+.2f} pts of mean absolute error).")
            elif helped > 0:
                print(f"  The matchup adjustment removes {helped:.2f} points of mean "
                      f"absolute error.")
            else:
                print(f"  The matchup adjustment ADDS {abs(helped):.2f} points of mean "
                      f"absolute error — it is not earning its place.")
            if len(cal.weeks) < 4:
                print(f"  {len(cal.weeks)} week(s) of outcomes is far too small to "
                      f"conclude anything. Re-run as the season accumulates.")
            print(f"\n  A projected gap smaller than about {cal.worth_acting_on} points "
                  f"is inside this error bar.")
            print(f"  For comparison the tool currently calls {1.5} a coin flip and acts "
                  f"on anything above it.")
            if args.by_position:
                print(f"\n  {'pos':6}{'n':>6}{'mean abs err':>15}{'bias':>9}")
                for pos, d in sorted(cal.by_position().items(),
                                     key=lambda kv: -kv[1]["n"]):
                    print(f"  {pos:6}{d['n']:>6}{d['mae']:>15.2f}{d['bias']:>+9.2f}")
            return 0

        if args.command == "week":
            from .weekly import weekly_board
            from .lineup import (load_roster, resolve, optimize, week_locks,
                                 roster_positions_for, ir_slot_count, CLOSE_CALL)
            from . import waivers as wv

            cfg = load_leagues().get(args.league)
            if cfg is None:
                raise SleeperError(f"Unknown league {args.league!r}")
            rules = _rules_for(client, args.league, args.ttl)
            players, rep = weekly_board(client, args.league, args.week, rules,
                                        ttl=args.ttl)
            roster, rr = load_roster(client, args.league, cfg,
                                     username=args.username, ttl=args.ttl)
            rp = roster_positions_for(client, args.league, cfg, args.ttl)
            mine, missing = resolve(roster, players, rr["source"])
            locks = week_locks(client, cfg, args.week, mine, rr, rp,
                               started=[x for x in args.started.split(",") if x.strip()])
            lu = optimize(mine, rp, args.league, args.week, missing=missing,
                          pins=locks["pins"])

            name = cfg.get("name", args.league)
            print(f"{name} — WEEK {args.week}")
            print("=" * 92)
            if (w := _override_banner(args.league)):
                print(f"{w}\n")
            if rr.get("reserve"):
                _rm = client.players(ttl=args.ttl).payload or {}
                _names = ", ".join(
                    f"{(_rm.get(x) or {}).get('full_name') or x}"
                    f" [{(_rm.get(x) or {}).get('injury_status') or '?'}]"
                    for x in rr["reserve"])
                print(f"  on IR, NOT startable: {_names}")
                if cfg.get("platform") == "sleeper" and cfg.get("league_id"):
                    from .lineup import ir_eligible
                    _set = (client.league(cfg["league_id"], ttl=0).payload or {}).get(
                        "settings") or {}
                    for x in rr["reserve"]:
                        _st = (_rm.get(x) or {}).get("injury_status") or ""
                        if not ir_eligible(_st, _set):
                            print(f"  !! {(_rm.get(x) or {}).get('full_name') or x} is "
                                  f"[{_st or 'healthy'}] and NOT IR-eligible in this "
                                  f"league. Sleeper blocks every add until he is moved "
                                  f"off IR.")
            print(f"roster: {len(roster)} via {rr['source']}"
                  + (f" ({rr['age_days']:.1f}d old — edit it after any move)"
                     if rr["age_days"] and rr["age_days"] > 0.9 else ""))
            if missing:
                # Sleeper rosters are ids, so an unresolved entry prints as a bare
                # number — "11604" tells you nothing about who is missing from your
                # lineup, which is the whole point of reporting it.
                _meta = client.players(ttl=args.ttl).payload or {}

                # A manual roster carries names, not ids. Look the name up among
                # offensive players only: "Justin Jefferson" is also a Browns linebacker.
                from .uploads import normalize_name as _nn
                _by_nm: dict[str, list] = {}
                for _m in _meta.values():
                    if _m.get("position") in {"QB", "RB", "WR", "TE", "K"} and _m.get("team"):
                        _by_nm.setdefault(_nn(_m.get("full_name") or ""), []).append(_m)

                def _rec(entry):
                    m = _meta.get(str(entry)) or {}
                    if not m and len(_by_nm.get(_nn(str(entry)), [])) == 1:
                        m = _by_nm[_nn(str(entry))][0]
                    return m

                def _who(entry):
                    m = _rec(entry)
                    nm = m.get("full_name") or (m.get("team") if m.get("position") == "DEF"
                                                else None)
                    st = m.get("injury_status")
                    return (f"{nm or entry}"
                            + (f" ({m['position']})" if m.get("position") else "")
                            + (f" [{st}]" if st else ""))

                # A bye is the commonest reason for no projection and the least
                # alarming. Say it, rather than file him with the injured.
                _byes = set(locks.get("byes") or [])
                _on_bye = [x for x in missing if _rec(x).get("team") in _byes]
                _other = [x for x in missing if x not in _on_bye]
                if _other:
                    print(f"  !! NOT PROJECTED, excluded from the lineup: "
                          f"{', '.join(_who(x) for x in _other)}")
                if _on_bye:
                    print(f"  on BYE this week: {', '.join(_who(x) for x in _on_bye)}")
                if ir_slot_count(client, cfg, rp, ttl=args.ttl) == 0:
                    # No IR slot: every injured player is a bench spot doing nothing,
                    # for as long as he is out. Byes are excluded: they cost one week.
                    _dead = len(_other) + len(lu.sidelined)
                    _bench = sum(1 for x in rp if x.upper() == "BN")
                    if _dead:
                        print(f"     NO IR SLOT in this league — {_dead} of your "
                              f"{_bench} bench spots hold injured players.")
            if rep.get("matchup_applied", True):
                print(f"projections: {rep['scored']} players, matchup applied to "
                      f"{rep['with_matchup']}")
            else:
                print(f"projections: {rep['scored']} players, league-scored Sleeper "
                      f"lines. FantasyPros' matchup is recorded for "
                      f"{rep['with_matchup']} but NOT applied — it never beat no "
                      f"adjustment (scoring calibrate).")
            # Yours only, IR included: the one you are about to activate is exactly the
            # player whose export number predates his news.
            _held = {p.player_id for p in mine} | set(rr.get("reserve") or [])
            _by_id = {p.player_id: p for p in players}
            if rep.get("fp_missing"):
                print(f"  NO FantasyPros export for week {args.week} — the FP column is blank. "
                      f"Lineup math is unaffected (it uses Sleeper's line only).")
            _stale = [_by_id[i] for i in rep.get("stale_export", []) if i in _held]
            for p in _stale:
                print(f"  ~ {p.name}: {p.reasons[-1]} ({p.base:.1f}; "
                      f"FantasyPros had {p.fp_proj})")
            if locks.get("error"):
                print(f"  !! could not read the schedule ({locks['error']}) — games "
                      f"already played are NOT locked below. Check the app.")
            elif locks["pins"]:
                print(f"  LOCKED — kicked off: {', '.join(locks['teams'])}. "
                      f"Those players stay where they are; only open slots are chosen.")
                if locks["assumed_bench"]:
                    print(f"    ESPN cannot say where they sit, so these are ASSUMED "
                          f"benched: {', '.join(p.name for p in locks['assumed_bench'])}."
                          f"\n    Started one? Re-run with --started \"Surname\".")
            print()

            print(f"BEST LINEUP — {lu.total} projected")
            for sl in lu.slots:
                p = sl.player
                if p is None:
                    print(f"  {sl.slot:5} -- EMPTY --")
                    continue
                tag = ""
                if sl.locked:
                    tag = "  LOCKED (game kicked off)"
                elif p.stale_export:
                    tag = "  <- FP export stale on him, base used"
                elif sl.flipped:
                    tag = "  <- matchup flips this"
                elif sl.margin is not None and sl.margin <= CLOSE_CALL:
                    tag = f"  <- coin flip (+{sl.margin} over {sl.alternative.name})"
                st = f" [{p.status}]" if p.status else ""
                mx = (f"base {p.base:>5.1f} x{p.matchup:.2f}" if rep.get("matchup_applied", True)
                      else f"FP {p.fp_proj if p.fp_proj is not None else '-':>5}")
                print(f"  {sl.slot:5}{p.name[:22]:23}{p.proj:>6.1f}  "
                      f"{mx}  vs {p.opponent or '?':4}{st}{tag}")
            if lu.bench:
                print("  bench: " + ", ".join(
                    f"{_surname(b.name)} {b.proj:.0f}" + (" LOCKED" if b.locked else "")
                    for b in lu.bench[:8]))
            if lu.sidelined:
                from .lineup import provisional_out, FINAL_REPORT_DAYS
                import datetime as _dt
                _dates, _today = locks.get("game_dates") or {}, locks.get("today")
                _prov = [p for p in lu.sidelined if _today and
                         provisional_out(p.status, p.team, _dates, _today)]
                _firm = [p for p in lu.sidelined if p not in _prov]
                if _firm:
                    print("  RULED OUT, held back from the lineup: " + ", ".join(
                        f"{p.name} [{p.status}] (would have projected {p.proj:.1f})"
                        for p in _firm))
                    print("    Neither feed zeroes a player who will not play, so this "
                          "is an exclusion this tool makes, not one the projection made.")
                for p in _prov:
                    # Who he would displace if he clears: the weakest starter in a slot
                    # he can fill.
                    from .vor import FLEX_SLOTS as _FS, _norm as _nm
                    _fits = [sl for sl in lu.slots if sl.player and not sl.locked and
                             p.position in _FS.get(sl.slot, {_nm(sl.slot)})]
                    _weak = min(_fits, key=lambda sl: sl.player.proj, default=None)
                    _check = _dates[p.team] - _dt.timedelta(days=FINAL_REPORT_DAYS)
                    swap = (f"; if he plays he starts over {_weak.player.name} "
                            f"({_weak.player.proj:.1f})"
                            if _weak and p.proj > _weak.player.proj else "")
                    print(f"  ?? {p.name} [{p.status}] is PROVISIONAL — no final injury "
                          f"report until {_check:%a %m-%d}. Held out for now, projects "
                          f"{p.proj:.1f}{swap}. Re-check then.")

            if args.ranks:
                from .lineup import rank_disagreements
                print("\n  CONSENSUS RANK CHECK (FantasyPros weekly positional rank)")
                for sl in lu.slots:
                    p = sl.player
                    if p is None or p.position in {"K", "DEF"}:
                        continue
                    ecr = f"{p.position}{p.ecr}" if p.ecr else "unranked"
                    lean = ("matchup carrying it" if p.matchup >= 1.20 else
                            "matchup dragging it" if p.matchup <= 0.85 else "")
                    print(f"    {sl.slot:5}{p.name[:20]:21}{ecr:>8}{p.proj:>7.1f}"
                          f"  x{p.matchup:.2f}  {lean}")
                dis = rank_disagreements(lu)
                if dis:
                    print("    !! consensus ranks a benched player higher:")
                    for slot, st, bn in dis:
                        print(f"       {slot:5} starting {st.name} ({st.position}{st.ecr}) "
                              f"over {bn.name} ({bn.position}{bn.ecr})")
                else:
                    print("    No slot where a benched player outranks your starter.")
                print("    NOTE: rank and projection are not independent — the weekly\n"
                      "    projection is scaled by the same FantasyPros export the rank\n"
                      "    comes from. Agreement is partly built in; only disagreement\n"
                      "    carries information.")

            if lu.close_calls or any(s.flipped for s in lu.slots):
                print()
                print("The close calls are inside projection noise — treat them as "
                      "preference, not instruction. A 'matchup flips this' line means "
                      "league-exact scoring preferred the other player and FantasyPros' "
                      "view of the week preferred this one.")

            if args.waivers or args.injuries or args.all:
                owned, known = wv.league_ownership(client, cfg, ttl=args.ttl,
                                                   players=players,
                                                   league_slug=args.league)
                my_ids = {p.player_id for p in mine}
                fas = [p for p in players
                       if p.player_id not in my_ids
                       and (p.player_id not in owned if known else True)]
                season_rows = {}
                try:
                    _sr, _lv, _t, _r, _rp = _vor_for(client, args.league, args.ttl)
                    season_rows = {x.player.player_id: x for x in _sr}
                except Exception:
                    pass
                if known and cfg.get("platform") != "sleeper":
                    from .espn_activity import load_league_rosters
                    _lr, _lr_age = load_league_rosters(args.league)
                    print(f"\n  ownership: COMPLETE — {sum(len(v) for v in _lr.squads.values())} "
                          f"players across {len(_lr.squads)} rosters, transcribed from "
                          f"ESPN's League Rosters page {_lr_age:.1f}d ago.")
                    print(f"     Absence from that list IS proof a player is free. The "
                          f"ADP heuristic is not used. Re-export after waivers run.")
                if not known:
                    from .espn_activity import (load as _load_activity, activity_file,
                                                load_free_agents, week_fa_exports)
                    act, act_age = _load_activity(args.league)
                    falist, fa_age = load_free_agents(
                        args.league, week_fa_exports(args.week))
                    rounds = int(cfg.get("draft_rounds") or len(rp))
                    teams = int(cfg.get("teams") or 10)
                    fas, drafted, arep = wv.presume_available(
                        fas, season_rows, teams, rounds, activity=act, fa_list=falist)
                    print(f"\n  !! {args.league} has no API. Ownership comes from the "
                          f"pasted activity log where it covers a player, and from ADP "
                          f"otherwise.")
                    if arep["fa_rows"]:
                        comp = sorted(getattr(falist, "complete", set()) or [])
                        print(f"     ESPN free-agent list: {arep['fa_rows']} rows, "
                              f"{fa_age:.1f}d old — {arep['listed_free']} confirmed "
                              f"addable now, {arep.get('listed_waivers', 0)} on waivers "
                              f"(claim, not an instant add).")
                        if comp:
                            print(f"     complete for {', '.join(comp)} — absence from "
                                  f"the list IS proof of ownership at "
                                  f"{'those' if len(comp) > 1 else 'that'} position"
                                  f"{'s' if len(comp) > 1 else ''}. Everywhere else the "
                                  f"list is paginated, so absence proves nothing.")
                    if arep["moves"]:
                        print(f"     activity log: {arep['moves']} moves, "
                              f"{act_age:.1f}d old — {arep['known_rostered']} known "
                              f"rostered, {arep['known_free']} known free")
                    else:
                        print(f"     no activity log. Paste ESPN's Recent Activity into "
                              f"{activity_file(args.league)} to replace guesses with "
                              f"facts.")
                    print(f"     {arep['assumed_rostered']} more hidden by ADP (top "
                          f"{drafted} = {teams} teams x {rounds} rounds) — a heuristic. "
                          f"Verify in the app before claiming.")

                if args.waivers or args.all:
                    starts_all = {}
                    for slot in rp:
                        su = slot.upper()
                        if su in {"BN", "IR", "TAXI", "FLEX"}:
                            continue
                        starts_all[su] = starts_all.get(su, 0) + 1
                    sp = wv.surplus_streamers(mine, starts_all, season_rows)
                    if sp:
                        print("\nFREE ROSTER SPOT — you are carrying a spare streamer")
                        for x in sp:
                            print(f"    drop {x.drop.name[:20]:21}keep {x.keep.name[:20]:21}"
                                  f"{x.season_gap:+.0f} season pts / "
                                  f"{x.week_gap:+.1f} this week"
                                  + _locked_drop(x.drop))
                        print("    You can only start one. This is a roster spot you "
                              "already own — spend it before dropping anybody real.")
                    ups = wv.find_upgrades(lu, fas)
                    print(f"\nWAIVER UPGRADES ({len(fas)} available)")
                    if not ups:
                        print("  none — nobody available out-projects a starter this week")
                    for u in ups:
                        why = ("; " + "; ".join(u.reasons)) if u.reasons else ""
                        over = (u.drop_from_lineup.name[:18] if u.drop_from_lineup
                                else "EMPTY")
                        print(f"  +{u.gain:>5.1f}  {u.add.name[:20]:21} {u.add.position:4}"
                              f"-> {u.slot:5} over {over}{why}")
                    try:
                        have = {}
                        for q in mine:
                            have[q.position] = have.get(q.position, 0) + 1
                        starts = {}
                        for slot in rp:
                            su = slot.upper()
                            if su in {"BN", "IR", "TAXI", "FLEX"}:
                                continue
                            starts[su] = starts.get(su, 0) + 1
                        vors = [getattr(season_rows.get(q.player_id), "vor", None)
                                for q in mine]
                        vors = [v for v in vors if v is not None]
                        st = wv.find_stashes(fas, season_rows, my_ids, have=have,
                                             starts=starts,
                                             rounds=int(cfg.get("draft_rounds") or 16),
                                             drop_line=(min(vors) if vors else None))
                        if st:
                            print("\n  REST-OF-SEASON STASHES (ranked on role, not this week)")
                            for x in st:
                                why = ("  " + "; ".join(x.reasons)) if x.reasons else ""
                                print(f"    {x.player.name[:20]:21}{x.player.position:4}"
                                      f"season VOR {x.season_vor:>7.1f}{why}")
                        bu = wv.find_bench_upgrades(
                            fas, mine, season_rows, have=have, starts=starts,
                            starting={s_.player.player_id for s_ in lu.slots
                                      if s_.player},
                            rounds=int(cfg.get("draft_rounds") or 16))
                        if bu:
                            print("\n  BENCH UPGRADES (better than someone you hold, "
                                  "on BOTH season value and this week)")
                            for b in bu:
                                why = ("  " + "; ".join(b.reasons)) if b.reasons else ""
                                print(f"    +{b.season_gain:>5.1f} season / "
                                      f"+{b.week_gain:>4.1f} wk  "
                                      f"{b.add.name[:20]:21}{b.add.position:4}"
                                      f"for {b.drop.name[:20]}{why}"
                                      + _locked_drop(b.drop))
                    except Exception as exc:
                        print(f"  (season board unavailable: {exc})")

                if args.injuries or args.all:
                    hits = wv.injury_watch(client, players, owned, my_ids, ttl=args.ttl)
                    print("\nINJURY WATCH")
                    if not hits:
                        print("  nothing designated on your roster or rivals'")
                    for h in hits:
                        hc = ""
                        if h.handcuff:
                            word = "handcuff" if h.position == "RB" else "beneficiary"
                            hc = (f"  {word} {h.handcuff.name[:18]}"
                                  + (" << CLAIMABLE" if h.handcuff_free else " (rostered)"))
                        mark = "!!" if wv._severity(h.status) >= wv.ACTIONABLE else "  "
                        print(f"  {mark} {h.status[:12]:13}{h.player_name[:20]:21}"
                              f"{h.position:4}{h.owner[:18]:19}{hc}")
                    print("     Questionable is reported, not actionable — most play. "
                          "!! marks Out/Doubtful/IR/PUP.")

            if rep.get("unscored_rules"):
                print(f"\nNOTE: {len(rep['unscored_rules'])} scoring rule(s) this feed "
                      f"cannot score — run `coverage {args.league}`.")
            return 0

        if args.command == "mock":
            cfg = load_leagues().get(args.league)
            if cfg is None:
                raise SleeperError(f"Unknown league {args.league!r}")
            slot = args.slot or cfg.get("draft_slot")
            if not slot:
                raise SleeperError(f"No draft slot for {args.league!r}. Pass --slot N.")

            rows, _lv, teams, rounds, rp = _vor_for(client, args.league, args.ttl)
            state = DraftState(teams=teams, rounds=rounds, my_slot=slot,
                               roster_positions=rp)
            state.levels = _lv
            if (w := _override_banner(args.league)):
                print(f"{w}\n")
            print(f"MOCK DRAFT — {cfg.get('name', args.league)}, slot {slot}, "
                  f"{teams} teams x {rounds} rounds"
                  + (f", seed {args.seed}" if args.seed is not None else "") + "\n")

            def choose(avail):
                from .advice import suggest

                recs = suggest(rows, state, getattr(state, 'levels', None), top=5)
                if args.auto:
                    if not recs:
                        return avail[0]
                    sg = recs[0]
                    print(f"  >> auto-pick: {sg.player.name} ({sg.player.position}) "
                          f"— {sg.reason}")
                    return sg.player
                if recs:
                    print("  suggested:")
                    for sg in recs:
                        print(f"     {sg.player.name:24} {sg.player.position:4} "
                              f"VOR {sg.player.vor:>6.1f}   {sg.reason}")
                while True:
                    try:
                        raw = input("YOUR PICK (name, '?' for more, 'q' to quit) > ").strip()
                    except (EOFError, KeyboardInterrupt):
                        print()
                        return None
                    if raw.lower() in {"q", "quit", "exit"}:
                        return None
                    if raw == "?":
                        for r in avail[:30]:
                            print(f"   {r.vor_rank:>4} {r.vor:>7.1f} {r.position:4} "
                                  f"{r.name:24} adp {r.adp if r.adp else '—'}")
                        continue
                    if not raw:
                        continue
                    hits, _how = resolve_name(raw, avail, normalize_name)
                    if not hits:
                        print(f"  no available player matching {raw!r}")
                        continue
                    if len(hits) > 1:
                        print("  ambiguous: "
                              + ", ".join(f"{h.name} ({h.position})" for h in hits[:6]))
                        continue
                    return hits[0]

            result = run_mock(rows, state, on_my_pick=choose, render_fn=render,
                              seed=args.seed, verbose=not args.auto)
            mine = result[slot].players
            print("\n" + "=" * 78)
            print(f"YOUR TEAM — {cfg.get('name', args.league)} mock, slot {slot}\n")
            print(summarize_roster(mine, rp))
            print("\nNote: bots draft by ADP with noise, so this is practice for the "
                  "interface and\nthe shape of the board — not a prediction of your actual "
                  "draft.")
            return 0

        if args.command == "sheet":
            cfg = load_leagues().get(args.league)
            if cfg is None:
                raise SleeperError(f"Unknown league {args.league!r}")
            slot = args.slot or cfg.get("draft_slot")
            if not slot:
                raise SleeperError(f"No draft slot for {args.league!r}. Pass --slot N.")
            rows, _lv, teams, rounds, rp = _vor_for(client, args.league, args.ttl)
            sh = build_sheet(rows, slot, teams, rounds, rp,
                             per_pick=args.per_pick, max_rounds=args.rounds)
            banner = _override_banner(args.league)
            text = render_sheet(sh, league_name=cfg.get("name", args.league), slot=slot,
                                citation=(banner.splitlines()[0] if banner else ""))
            print(text)
            if args.out:
                open(args.out, "w", encoding="utf-8").write(text + "\n")
                print(f"\n(written to {args.out})")
            return 0

        if args.command == "moves":
            ranks = load_rankings()
            if not ranks.superseded:
                print("Only one export per source — nothing to compare.\n"
                      "Upload a newer export alongside the old one to see what moved.")
                return 0
            for old in ranks.superseded:
                new = next((x for x in ranks.sources if x.fmt == old.fmt), None)
                if new is None:
                    continue
                moved, entered = diff_sources(old, new, top=args.top, max_rank=args.max_rank)
                print(f"{new.name}: {old.exported_at:%m/%d} -> {new.exported_at:%m/%d} "
                      f"(top {args.max_rank} only)\n")
                print(f"  {'PLAYER':24} {'POS':5} {'WAS':>5} {'NOW':>5} {'MOVE':>6}")
                for name, pos, o, n_, d in moved:
                    print(f"  {name:24} {pos:5} {o:>5} {n_:>5} {d:>+6}")
                if entered:
                    print(f"\n  newly inside top {args.max_rank}: "
                          + ", ".join(f"{n} ({p} #{r})" for n, p, _, r, _ in entered[:10]))
                print("\n  Movement is news, not expert disagreement — a player who climbed"
                      "\n  in six days moved on camp reports, depth chart, or someone's injury.")
            return 0

        if args.command == "player":
            cfg = load_leagues().get(args.league)
            if cfg is None:
                raise SleeperError(f"Unknown league {args.league!r}")
            entry, board = _board(client, args.league, args.ttl)
            matches = board.find(args.name)
            if not matches:
                print(f"No player matching {args.name!r}")
                return 1

            ranks = None
            try:
                ranks = load_rankings()
            except (FileNotFoundError, ValueError):
                pass
            try:
                sk_all = sharks_csv.by_name(sharks_csv.load_csvs(), normalize_name)
            except Exception:
                sk_all = {}
            try:
                ud = build_signals(load_underdog(), normalize_name)
            except Exception:
                ud = {}
            notes_by_name = _load_notes(client, args.ttl)
            # Upside lives on the VOR rows, not on the scored board this command builds.
            try:
                _vrows, *_ = _vor_for(client, args.league, args.ttl)
                up_by_name = {normalize_name(x.name): x.upside for x in _vrows
                              if getattr(x, "upside", None)}
            except Exception:
                up_by_name = {}

            print(f"# {entry.citation()}\n")
            for pl in matches[:3]:
                key = normalize_name(pl.name)
                sk, sg = sk_all.get(key), ud.get(key)
                print(f"{pl.name}  ({pl.position}, {pl.team})  —  {cfg.get('name', args.league)}")
                print(f"  league-scored : {pl.points:.1f} pts   (overall #{pl.rank}, "
                      f"{pl.position}{pl.pos_rank})")
                if ranks:
                    rk = ranks.ranks(pl.name)
                    if rk:
                        print(f"  rankings      : " + ", ".join(f"{k} #{v}" for k, v in rk.items())
                              + (f"   spread {ranks.disagreement(pl.name)}"
                                 if ranks.disagreement(pl.name) else ""))
                    r = ranks.get(pl.name)
                    if r and (r.tier or r.bye):
                        print(f"  tier / bye    : {r.tier or '-'} / {r.bye or '-'}")
                b = getattr(board, "blend", {}).get(key)
                if b and b.per_source_points:
                    print(f"  by model      : " +
                          ", ".join(f"{k} {v:.0f}" for k, v in b.per_source_points.items())
                          + (f"   gap {b.disagreement:.0f} ({b.disagreement_pct:.0f}%)"
                             if b.disagreement is not None else ""))
                if sk:
                    print(f"  draft sharks  : ADP {sk.adp}  tier {sk.tier}  injury risk "
                          f"{sk.injury_risk}%  floor {sk.floor_proj} / DS {sk.ds_proj} / "
                          f"ceiling {sk.ceiling_proj}")
                    if sk.category_points:
                        cats = {k: v for k, v in sk.category_points.items() if v}
                        print(f"  pts by type   : {cats}")
                if sg:
                    print(f"  2025 usage    : {sg.hppr} PPG vs {sg.expected} expected "
                          f"({sg.efficiency:+.0f}% efficiency, {sg.games} games)"
                          + (f"  [{sg.regression_flag}]" if sg.regression_flag else "")
                          + (f"  [{sg.role_change}]" if sg.role_change else ""))
                up = up_by_name.get(key)
                if up:
                    bits = []
                    if up.age:
                        bits.append(f"age {up.age}")
                    if up.is_rookie:
                        bits.append("rookie")
                    if up.depth:
                        bits.append(f"depth {up.depth}")
                    print(f"  upside        : {up.score:.1f}"
                          + (f"  [{up.label()}]" if up.label() else "")
                          + ("  " + ", ".join(bits) if bits else ""))
                    for why in up.reasons:
                        print(f"                  - {why}")
                    print("                  (ceiling/youth — used on BENCH picks only, "
                          "never as a starter metric)")
                nm = notes_by_name.get(key)
                if nm and (nm.values or nm.ranks or nm.qualified or nm.ambiguous):
                    LBL = {"yards_per_route_run": "yds/route run",
                           "target_share": "target share",
                           "first_read_share": "first-read share",
                           "rec_yards_per_game": "rec yds/game",
                           "first_downs_per_route_run": "1st downs/route",
                           "explosive_run_rate": "explosive run rate",
                           "snap_share": "snap share",
                           "route_win_rate": "route win rate",
                           "missed_tackles_forced": "missed tackles"}
                    PCT = {"target_share", "first_read_share", "snap_share",
                           "route_win_rate", "explosive_run_rate"}
                    print("  2025 fantasy points data (parsed from analyst notes):")
                    for mk in sorted(set(nm.values) | set(nm.ranks)):
                        v, rnk = nm.values.get(mk), nm.ranks.get(mk)
                        val = ("—" if v is None
                               else (f"{v}%" if mk in PCT else f"{v:g}"))
                        print(f"    {LBL.get(mk, mk):22} {val:>8}"
                              + (f"   (rank {rnk})" if rnk else ""))
                    for mk in sorted(nm.qualified):
                        if mk in nm.values:
                            continue
                        v, why, _cl = nm.qualified[mk][0]
                        print(f"    {LBL.get(mk, mk):22} {'—':>8}   "
                              f"withheld: {why} ({v:g})")
                    for mk in sorted(nm.ambiguous):
                        print(f"    {LBL.get(mk, mk):22} {'—':>8}   "
                              f"withheld: conflicting values in the note")
                if sk and sk.bottom_line:
                    print("  draft sharks take:")
                    import textwrap as _tw
                    for line in _tw.wrap(sk.bottom_line, 88):
                        print(f"    {line}")
                print()
            return 0

        if args.command == "strategy":
            rows, _lv, teams, rounds, rp = _vor_for(client, args.league, args.ttl)
            cfg = load_leagues().get(args.league) or {}
            if (w := _override_banner(args.league)):
                print(f"{w}\n")
            shape = _strategy.build_shape(rows, teams, rp)
            slot = args.slot or cfg.get("draft_slot")
            picks = snake_picks(slot, teams, rounds) if slot else None
            note = None
            if cfg.get("payout", "").startswith("winner"):
                note = ("PAYOUT: winner-take-all. Second place pays what tenth pays, so "
                        "weight ceiling\n  over floor — a high-CV roster is an asset "
                        "here, not a risk.")
            print(_strategy.render(shape, args.league, teams, picks, note))
            return 0

        if args.command == "upside":
            rows, _lv, _t, _r, _rp = _vor_for(client, args.league, args.ttl)
            if (w := _override_banner(args.league)):
                print(f"{w}\n")
            pool = [r for r in rows if getattr(r, "upside", None) and r.upside.score > 0]
            if args.position:
                pool = [r for r in pool if r.position == args.position.upper()]

            # A ceiling you cannot start is not upside. Without this the list is
            # roster-blind: it ranked a third TE first in a one-TE league, which is
            # exactly how a real draft ended up TE-heavy.
            suppressed = []
            if args.have:
                from .advice import position_cap
                have: dict[str, int] = {}
                for tok in args.have.replace(" ", "").upper().split(","):
                    if tok:
                        have[tok] = have.get(tok, 0) + 1
                starts: dict[str, int] = {}
                for slot_name in _rp:
                    u = slot_name.upper()
                    if u in {"BN", "IR", "TAXI"} or u in FLEX_SLOTS:
                        continue
                    starts[u] = starts.get(u, 0) + 1
                for pos, n in have.items():
                    cap = position_cap(pos, starts.get(pos, 0), 15)
                    if n >= cap:
                        suppressed.append(f"{pos} (have {n}, cap {cap})")
                        pool = [r for r in pool if r.position != pos]
            # Late-round targets only: a first-rounder's ceiling is not the question here.
            pool = [r for r in pool if r.adp is None or r.adp >= args.min_adp]
            pool.sort(key=lambda r: -r.upside.score)
            print(f"HIGH-CEILING TARGETS — {args.league}, going at pick "
                  f"{args.min_adp:.0f} or later\n")
            print(f"  {'UP':>5} {'POS':4} {'PLAYER':22} {'ADP':>5} {'VOR':>7} {'AGE':>4} "
                  f"{'DEP':>4}  WHY")
            for r in pool[:args.top]:
                u = r.upside
                print(f"  {u.score:>5.1f} {r.position:4} {r.name[:21]:22} "
                      f"{(f'{r.adp:.0f}' if r.adp else '—'):>5} {r.vor:>7.1f} "
                      f"{str(u.age or '-'):>4} {str(u.depth or '-'):>4}  "
                      f"{'; '.join(u.reasons)[:52]}")
            print("\nCeiling and youth, not projected points — these are BENCH picks by "
                  "design.\nTheir low median projection is exactly why they last this "
                  "long. Depth chart is a\ngate: without snaps there is no ceiling.")
            if suppressed:
                print(f"\nSuppressed (already at the roster cap): {', '.join(suppressed)}."
                      "\nA ceiling you cannot start is not upside.")
            elif not args.have:
                print("\nThis list is ROSTER-BLIND. Pass --have QB,RB,WR,TE,... so it can "
                      "drop positions\nyou cannot start another of.")
            return 0

        if args.command == "notes":
            rows, _lv, _t, _r, _rp = _vor_for(client, args.league, args.ttl)
            by_key = _load_notes(client, args.ttl)
            nb = by_key
            metric = args.metric
            pool = []
            for r in rows:
                nm = by_key.get(normalize_name(r.name))
                if not nm:
                    continue
                v = nm.season(metric)
                if v is None:
                    continue
                if args.position and r.position != args.position.upper():
                    continue
                if args.min_adp is not None and (r.adp is None or r.adp < args.min_adp):
                    continue
                pool.append((v, r, nm))
            pool.sort(key=lambda x: -x[0])
            print(f"# {fpnotes.citation()}  —  parsed from prose, season-long values only\n")
            print(f"2025 {metric.replace('_', ' ')} — {args.league}"
                  + (f", going at pick {args.min_adp:.0f}+" if args.min_adp else "") + "\n")
            print(f"  {'VALUE':>7} {'RK':>4}  {'POS':4} {'PLAYER':22} {'ADP':>5} "
                  f"{'VOR':>7} {'TGT%':>6} {'EFF':>7}")
            for v, r, nm in pool[:args.top]:
                ts = nm.season("target_share")
                eff = f"{r.signal.efficiency:+.0f}%" if (r.signal and r.signal.efficiency
                                                        is not None) else "—"
                print(f"  {v:>7g} {str(nm.ranks.get(metric) or '-'):>4}  {r.position:4} "
                      f"{r.name[:21]:22} {(f'{r.adp:.0f}' if r.adp else '—'):>5} "
                      f"{r.vor:>7.1f} {(f'{ts:g}%' if ts else '—'):>6} {eff:>7}")
            held = sum(1 for m in nb.values() if metric in m.qualified
                       and metric not in m.values)
            amb = sum(1 for m in nb.values() if metric in m.ambiguous)
            print(f"\n{len(pool)} shown. {held} more players mention this metric only in a "
                  f"conditional or\npartial-season clause and {amb} give conflicting "
                  f"values; both are withheld rather\nthan reported as season figures. "
                  f"See `scoring player <league> <name>` for those.")
            return 0

        if args.command == "compare":
            ea, ba = _board(client, args.a, args.ttl)
            _, bb = _board(client, args.b, args.ttl)
            rows = compare(ba, bb, position=args.position, top=args.top)
            print(f"# {ea.citation()}\n")
            print(f"Biggest valuation gaps: {args.a} vs {args.b}"
                  f"{' (' + args.position.upper() + ')' if args.position else ''}\n")
            print(f"{'PLAYER':24} {'POS':4} {args.a[:8]:>9} {args.b[:8]:>9} "
                  f"{'#'+args.a[:5]:>8} {'#'+args.b[:5]:>8} {'MOVE':>6}")
            for name, pos, pa, pb, ra, rb, d in rows:
                print(f"{name:24} {pos:4} {pa:9.1f} {pb:9.1f} {ra:8} {rb:8} {d:+6}")
            print("\nSame projections, different scoring. A player's value is not "
                  "portable between these leagues (CLAUDE.md Rule 3).")
            return 0

    except (SleeperError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
