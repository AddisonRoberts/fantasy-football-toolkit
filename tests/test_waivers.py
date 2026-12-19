"""Run with: PYTHONPATH=src .venv/bin/python -m unittest discover tests"""

import unittest
from types import SimpleNamespace as NS

from scoring.lineup import optimize
from scoring.waivers import find_bench_upgrades, find_upgrades
from scoring.weekly import WeeklyPlayer


def wp(pid, name, pos, proj):
    return WeeklyPlayer(player_id=pid, name=name, position=pos, team="X",
                        base=proj, proj=proj)


class EmptySlots(unittest.TestCase):

    def test_empty_slot_offers_fillers(self):
        # Week 6 League C: QB and K on bye, so both slots are empty.
        mine = [wp("1", "Bijan Robinson", "RB", 21.8)]
        lu = optimize(mine, ["QB", "RB", "K", "BN"], "ec", 6)
        fas = [wp("q1", "Tyler Shough", "QB", 15.0), wp("q2", "Geno Smith", "QB", 14.0),
               wp("k1", "Chris Boswell", "K", 8.0), wp("r1", "Bench RB", "RB", 3.0)]
        ups = find_upgrades(lu, fas)
        filled = {(u.slot, u.add.name) for u in ups if u.drop_from_lineup is None}
        self.assertIn(("QB", "Tyler Shough"), filled)
        self.assertIn(("K", "Chris Boswell"), filled)


class BenchUpgrades(unittest.TestCase):

    def setUp(self):
        self.wilson = wp("w", "Emanuel Wilson", "RB", 15.7)   # starter, stale VOR
        self.bench = wp("b", "Khalil Shakir", "WR", 7.0)
        self.rows = {"w": NS(vor=-122.0), "b": NS(vor=-20.0),
                     "fa": NS(vor=5.0), "qb": NS(vor=60.0)}

    def test_never_drops_a_starter(self):
        fa = wp("fa", "Free WR", "WR", 16.0)
        out = find_bench_upgrades([fa], [self.wilson, self.bench], self.rows,
                                  have={"RB": 1, "WR": 1}, starts={"RB": 2, "WR": 2},
                                  starting={"w"})
        self.assertTrue(out)
        self.assertTrue(all(b.drop.name != "Emanuel Wilson" for b in out))

    def test_no_backup_qb_behind_a_healthy_starter(self):
        qb = wp("qb", "Sam Darnold", "QB", 16.4)
        out = find_bench_upgrades([qb], [self.wilson, self.bench], self.rows,
                                  have={"QB": 1, "RB": 1, "WR": 1},
                                  starts={"QB": 1, "RB": 2, "WR": 2}, starting={"w"})
        self.assertEqual(out, [])


if __name__ == "__main__":
    unittest.main()
