"""Run with: PYTHONPATH=src .venv/bin/python -m unittest discover tests

The fixture is the real week-4 League B after Thursday's PIT @ CLE game: Boston and
Fannin locked in FLEX, Judkins locked at RB (see the lineup.py docstring).
"""

import datetime
import unittest

from scoring.lineup import (PIN_ANY, PIN_BENCH, build_pins, bye_teams, ir_slot_count,
                            kicked_off, optimize)
from scoring.waivers import find_upgrades
from scoring.weekly import WeeklyPlayer

FRI = datetime.date(2026, 10, 2)
SCHEDULE = [
    {"week": 4, "status": "complete", "date": "2026-10-01", "home": "CLE", "away": "PIT"},
    {"week": 4, "status": "pre_game", "date": "2026-10-04", "home": "PHI", "away": "LAR"},
    {"week": 4, "status": "pre_game", "date": "2026-10-04", "home": "MIN", "away": "MIA"},
    {"week": 4, "status": "pre_game", "date": "2026-10-04", "home": "NYG", "away": "ARI"},
    {"week": 3, "status": "complete", "date": "2026-09-27", "home": "NYG", "away": "DAL"},
]
SLOTS = ["QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "FLEX", "BN", "BN", "BN"]


def wp(pid, name, pos, team, proj):
    return WeeklyPlayer(player_id=pid, name=name, position=pos, team=team,
                        base=proj, proj=proj)


def roster():
    return [
        wp("1", "Josh Allen", "QB", "BUF", 22.5),
        wp("2", "Jeremiyah Love", "RB", "NYG", 16.7),
        wp("3", "Quinshon Judkins", "RB", "CLE", 11.5),
        wp("4", "Puka Nacua", "WR", "LAR", 19.1),
        wp("5", "Michael Wilson", "WR", "ARI", 12.5),
        wp("6", "Jordan Addison", "WR", "MIN", 11.7),
        wp("7", "Denzel Boston", "WR", "CLE", 10.7),
        wp("8", "Brock Bowers", "TE", "LV", 16.0),
        wp("9", "Harold Fannin", "TE", "CLE", 10.1),
        wp("10", "Carnell Tate", "WR", "TEN", 10.5),
    ]


# Sleeper's starters array, in starting-slot order: QB RB RB WR WR TE FLEX FLEX.
STARTERS = ["1", "2", "3", "4", "5", "8", "7", "9"]
STARTING = [s for s in SLOTS if s != "BN"]


class KickedOff(unittest.TestCase):

    def test_complete_game_locks_both_teams(self):
        self.assertEqual(kicked_off(SCHEDULE, 4, FRI), {"CLE", "PIT"})

    def test_other_weeks_ignored(self):
        self.assertNotIn("DAL", kicked_off(SCHEDULE, 4, FRI))

    def test_past_date_locks_even_if_status_never_flipped(self):
        stale = [{"week": 4, "status": "pre_game", "date": "2026-10-01",
                  "home": "CLE", "away": "PIT"}]
        self.assertEqual(kicked_off(stale, 4, FRI), {"CLE", "PIT"})

    def test_in_progress_counts(self):
        live = [{"week": 4, "status": "in_game", "date": "2026-10-04",
                 "home": "PHI", "away": "LAR"}]
        self.assertEqual(kicked_off(live, 4, datetime.date(2026, 10, 4)), {"PHI", "LAR"})


class SleeperPins(unittest.TestCase):

    def test_reads_the_real_slots(self):
        pins, assumed = build_pins(roster(), {"CLE", "PIT"}, starters=STARTERS,
                                   starting_slots=STARTING)
        self.assertEqual(pins, {"3": "RB", "7": "FLEX", "9": "FLEX"})
        self.assertEqual(assumed, [])

    def test_fannin_stays_in_flex_and_addison_is_the_open_question(self):
        mine = roster()
        pins, _ = build_pins(mine, {"CLE", "PIT"}, starters=STARTERS,
                             starting_slots=STARTING)
        lu = optimize(mine, SLOTS, "league-b", 4, pins=pins)
        by_slot = [(s.slot, s.player.name, s.locked) for s in lu.slots]
        self.assertIn(("FLEX", "Harold Fannin", True), by_slot)
        self.assertIn(("FLEX", "Denzel Boston", True), by_slot)
        self.assertIn(("RB", "Quinshon Judkins", True), by_slot)
        # The open WR slot is Wilson over Addison, and that is the only live decision.
        wr = [s for s in lu.slots if s.slot == "WR" and not s.locked]
        self.assertEqual({s.player.name for s in wr}, {"Puka Nacua", "Michael Wilson"})
        self.assertIn("Jordan Addison", [b.name for b in lu.bench])

    def test_unpinned_optimizer_would_have_benched_fannin(self):
        # The bug, kept as a regression: without pins Addison takes Fannin's FLEX.
        lu = optimize(roster(), SLOTS, "league-b", 4)
        flex = {s.player.name for s in lu.slots if s.slot == "FLEX"}
        self.assertNotIn("Harold Fannin", flex)

    def test_locked_bench_player_is_not_an_option(self):
        mine = roster()
        starters = ["1", "2", "3", "4", "5", "8", "6", "10"]   # Boston, Fannin benched
        pins, _ = build_pins(mine, {"CLE", "PIT"}, starters=starters,
                             starting_slots=STARTING)
        lu = optimize(mine, SLOTS, "league-b", 4, pins=pins)
        started = {s.player.name for s in lu.slots}
        self.assertNotIn("Denzel Boston", started)
        self.assertNotIn("Harold Fannin", started)
        self.assertTrue(all(b.locked for b in lu.bench if b.team == "CLE"))

    def test_no_waiver_upgrade_into_a_locked_slot(self):
        mine = roster()
        pins, _ = build_pins(mine, {"CLE", "PIT"}, starters=STARTERS,
                             starting_slots=STARTING)
        lu = optimize(mine, SLOTS, "league-b", 4, pins=pins)
        fa = wp("99", "Free Agent", "RB", "NYG", 30.0)
        ups = find_upgrades(lu, [fa])
        self.assertTrue(ups)
        self.assertTrue(all(u.drop_from_lineup.team != "CLE" for u in ups))


class EspnPins(unittest.TestCase):

    def test_locked_players_assumed_benched_and_reported(self):
        pins, assumed = build_pins(roster(), {"CLE", "PIT"})
        self.assertEqual(set(pins.values()), {PIN_BENCH})
        self.assertEqual({p.name for p in assumed},
                         {"Quinshon Judkins", "Denzel Boston", "Harold Fannin"})

    def test_started_by_surname(self):
        pins, assumed = build_pins(roster(), {"CLE", "PIT"}, started=["fannin"])
        self.assertEqual(pins["9"], PIN_ANY)
        self.assertNotIn("Harold Fannin", [p.name for p in assumed])
        lu = optimize(roster(), SLOTS, "ec", 4, pins=pins)
        self.assertIn(("Harold Fannin", True),
                      [(s.player.name, s.locked) for s in lu.slots if s.player])

    def test_started_defense_by_nickname_or_code(self):
        # Week 9 EC: "--started Ravens" matched nothing, since the name is "BAL DEF".
        mine = roster() + [wp("12", "CLE DEF", "DEF", "CLE", 6.0)]
        for name in ("Browns", "CLE", "Cleveland Browns"):
            pins, _ = build_pins(mine, {"CLE", "PIT"}, started=[name])
            self.assertEqual(pins["12"], PIN_ANY, name)

    def test_ambiguous_or_unknown_name_raises(self):
        mine = roster() + [wp("11", "Juwan Boston", "TE", "PIT", 5.0)]
        with self.assertRaises(ValueError):
            build_pins(mine, {"CLE", "PIT"}, started=["boston"])
        with self.assertRaises(ValueError):
            build_pins(roster(), {"CLE", "PIT"}, started=["nacua"])   # not locked


class ByesAndIr(unittest.TestCase):

    def test_bye_is_every_team_not_playing_this_week(self):
        # Week 4 here lists only CLE/PIT/PHI/LAR/MIN/MIA/NYG/ARI; DAL plays only week 3.
        self.assertEqual(bye_teams(SCHEDULE, 4), {"DAL"})

    def test_unknown_week_reports_no_byes_rather_than_everyone(self):
        self.assertEqual(bye_teams(SCHEDULE, 9), set())

    def test_sleeper_ir_comes_from_settings_not_roster_positions(self):
        class C:
            def league(self, _id, ttl=None):
                return type("E", (), {"payload": {"settings": {"reserve_slots": 1}}})
        cfg = {"platform": "sleeper", "league_id": "x"}
        self.assertEqual(ir_slot_count(C(), cfg, ["QB", "RB", "BN"]), 1)
        self.assertEqual(ir_slot_count(None, {}, ["QB", "BN", "BN"]), 0)


if __name__ == "__main__":
    unittest.main()


class ProvisionalOut(unittest.TestCase):

    def test_tuesday_out_is_provisional_friday_is_final(self):
        from scoring.lineup import provisional_out
        dates = {"MIN": datetime.date(2026, 10, 11)}            # Sunday game
        self.assertTrue(provisional_out("Out", "MIN", dates, datetime.date(2026, 10, 6)))
        self.assertFalse(provisional_out("Out", "MIN", dates, datetime.date(2026, 10, 9)))
        self.assertFalse(provisional_out("IR", "MIN", dates, datetime.date(2026, 10, 6)))
        self.assertTrue(provisional_out("Doubtful", "MIN", dates,
                                        datetime.date(2026, 10, 6)))
        self.assertFalse(provisional_out("Out", "BUF", dates, datetime.date(2026, 10, 6)))


class IrEligibility(unittest.TestCase):

    def test_league_a_rules(self):
        from scoring.lineup import ir_eligible
        league_a = {"reserve_allow_out": 1, "reserve_allow_doubtful": 0,
                "reserve_allow_na": 1, "reserve_allow_sus": 1}
        self.assertTrue(ir_eligible("Out", league_a))
        self.assertTrue(ir_eligible("IR", league_a))
        self.assertFalse(ir_eligible("Doubtful", league_a))     # Hall, week 6
        self.assertFalse(ir_eligible("Questionable", league_a))  # Hall, week 4
        self.assertFalse(ir_eligible("", league_a))
