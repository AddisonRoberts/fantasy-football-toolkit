"""CLI for the Sleeper client.

    python -m sleeper summary league-a
    python -m sleeper compare league-a league-b     # scoring/roster diff between two leagues
    python -m sleeper sync                  # snapshot settings to leagues/snapshots/
    python -m sleeper drift                 # live settings vs last snapshot
"""

from __future__ import annotations

import argparse
import datetime
import json
import sys
from pathlib import Path

from .client import (
    LEAGUE_TYPES,
    WAIVER_DAYS,
    WAIVER_TYPES,
    SleeperClient,
    SleeperError,
    load_leagues,
    resolve,
)

SNAPSHOT_DIR = Path("leagues/snapshots")


def _fmt_ts(ms: int | None) -> str:
    if not ms:
        return "not scheduled"
    return datetime.datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d %H:%M %Z").strip()


def cmd_summary(client: SleeperClient, slug: str, ttl: int | None) -> int:
    lid = resolve(slug)
    league = client.league(lid, ttl=ttl)
    if client.dry_run:
        return 0
    d = league.payload
    s = d["settings"]

    print(f"# {league.citation()}\n")
    print(f"{d['name']}  ({slug})")
    print(f"  season       {d['season']}  [{d['status']}]")
    print(f"  teams        {d['total_rosters']}")
    print(f"  type         {LEAGUE_TYPES.get(s.get('type'), s.get('type'))}, max_keepers={s.get('max_keepers')}")
    print(f"  starters     {[p for p in d['roster_positions'] if p != 'BN']}")
    print(f"  bench        {d['roster_positions'].count('BN')}   IR {s.get('reserve_slots')}")
    print(f"  waivers      {WAIVER_TYPES.get(s.get('waiver_type'))}, budget {s.get('waiver_budget')}, "
          f"day {WAIVER_DAYS.get(s.get('waiver_day_of_week'))}, clear {s.get('waiver_clear_days')}d")
    print(f"  trade        deadline wk {s.get('trade_deadline')}, review {s.get('trade_review_days')}d, "
          f"pick trading {'on' if s.get('pick_trading') else 'off'}")
    print(f"  playoffs     start wk {s.get('playoff_week_start')}, {s.get('playoff_teams')} teams")

    for dr in client.drafts(lid, ttl=ttl).payload:
        ds = dr.get("settings", {})
        print(f"  draft        {dr['type']}, {ds.get('rounds')} rounds, "
              f"{ds.get('pick_timer')}s timer, {_fmt_ts(dr.get('start_time'))}")

    print("\n  scoring:")
    for k, v in sorted(d["scoring_settings"].items()):
        print(f"    {k:22} {v}")
    return 0


def cmd_compare(client: SleeperClient, a: str, b: str, ttl: int | None) -> int:
    la, lb = client.league(resolve(a), ttl=ttl).payload, client.league(resolve(b), ttl=ttl).payload
    if client.dry_run:
        return 0

    print(f"Comparing {a} ({la['name']}) vs {b} ({lb['name']})\n")

    ra = [p for p in la["roster_positions"] if p != "BN"]
    rb = [p for p in lb["roster_positions"] if p != "BN"]
    if ra != rb:
        print("STARTING LINEUP DIFFERS")
        print(f"  {a:10} {ra}")
        print(f"  {b:10} {rb}")
        for pos in sorted(set(ra) | set(rb)):
            ca, cb = ra.count(pos), rb.count(pos)
            if ca != cb:
                print(f"    {pos:6} {a}={ca}  {b}={cb}")
        print()

    sa, sb = la["scoring_settings"], lb["scoring_settings"]
    diffs = [k for k in sorted(set(sa) | set(sb)) if sa.get(k) != sb.get(k)]
    if not diffs:
        print("SCORING IDENTICAL")
        return 0

    print(f"SCORING DIFFERS in {len(diffs)} settings")
    print(f"  {'stat':24} {a:>12} {b:>12}")
    for k in diffs:
        va = sa.get(k, "—")
        vb = sb.get(k, "—")
        print(f"  {k:24} {str(va):>12} {str(vb):>12}")
    print(
        "\nA player's value is NOT transferable between these leagues. Re-weight "
        "projections per league before recommending (CLAUDE.md Rule 3)."
    )
    return 0


def _snapshot(d: dict) -> dict:
    """The settings that matter for recommendations — the drift surface."""
    return {
        "name": d["name"],
        "season": d["season"],
        "status": d["status"],
        "total_rosters": d["total_rosters"],
        "roster_positions": d["roster_positions"],
        "scoring_settings": d["scoring_settings"],
        "settings": d["settings"],
    }


def cmd_sync(client: SleeperClient, ttl: int | None) -> int:
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    for slug, cfg in load_leagues().items():
        if cfg.get("platform") != "sleeper" or not cfg.get("league_id"):
            print(f"  skip  {slug:10} ({cfg.get('platform')})")
            continue
        entry = client.league(cfg["league_id"], ttl=0 if ttl is None else ttl)
        path = SNAPSHOT_DIR / f"{slug}.json"
        path.write_text(json.dumps(_snapshot(entry.payload), indent=2, sort_keys=True) + "\n")
        print(f"  wrote {slug:10} -> {path}")
    print("\nCommit these. Future `drift` runs compare against them, and git diff shows "
          "any mid-season settings change.")
    return 0


def cmd_drift(client: SleeperClient) -> int:
    found = False
    for slug, cfg in load_leagues().items():
        if cfg.get("platform") != "sleeper" or not cfg.get("league_id"):
            continue
        path = SNAPSHOT_DIR / f"{slug}.json"
        if not path.exists():
            print(f"  {slug}: no snapshot — run `python -m sleeper sync` first")
            continue
        old = json.loads(path.read_text())
        new = _snapshot(client.league(cfg["league_id"], ttl=0).payload)
        for section in ("roster_positions", "scoring_settings", "settings", "status"):
            o, n = old.get(section), new.get(section)
            if o == n:
                continue
            found = True
            print(f"\n  {slug} :: {section} CHANGED")
            if isinstance(o, dict) and isinstance(n, dict):
                for k in sorted(set(o) | set(n)):
                    if o.get(k) != n.get(k):
                        print(f"      {k:24} {o.get(k, '—')}  ->  {n.get(k, '—')}")
            else:
                print(f"      {o}  ->  {n}")
    if not found:
        print("No drift. League settings match the last snapshot.")
    else:
        print("\nLeague settings changed. Update leagues/*.md, then re-run `sync`.")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="sleeper")
    p.add_argument("--ttl", type=int, default=None, help="Cache TTL override; 0 forces refetch.")
    p.add_argument("--dry-run", action="store_true")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("summary", help="League settings summary")
    s.add_argument("league")

    s = sub.add_parser("compare", help="Diff two leagues' scoring and lineups")
    s.add_argument("a")
    s.add_argument("b")

    sub.add_parser("sync", help="Snapshot league settings to leagues/snapshots/")
    sub.add_parser("drift", help="Compare live settings against the last snapshot")

    args = p.parse_args(argv)
    client = SleeperClient(dry_run=args.dry_run)

    try:
        if args.command == "summary":
            return cmd_summary(client, args.league, args.ttl)
        if args.command == "compare":
            return cmd_compare(client, args.a, args.b, args.ttl)
        if args.command == "sync":
            return cmd_sync(client, args.ttl)
        if args.command == "drift":
            return cmd_drift(client)
    except SleeperError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
