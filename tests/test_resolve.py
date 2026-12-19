"""Run with: PYTHONPATH=src .venv/bin/python -m unittest discover tests"""

import unittest

from scoring.lineup import defense_team, resolve
from scoring.weekly import WeeklyPlayer


class DefenseTeam(unittest.TestCase):

    def test_ways_a_defense_is_written(self):
        for entry, team in [("Baltimore Ravens", "BAL"), ("Ravens D/ST", "BAL"),
                            ("BAL DEF", "BAL"), ("BAL", "BAL"), ("49ers D/ST", "SF"),
                            ("Baltimore D/ST", "BAL"), ("NYJ DST", "NYJ"),
                            ("New York Jets", "NYJ")]:
            self.assertEqual(defense_team(entry), team, entry)

    def test_a_surname_never_contains_a_team(self):
        # The bug: "JADARIAN PRICE" contains ARI.
        for name in ["Jadarian Price", "Aaron Jones", "Jalen Tolbert", "Tank Bigsby",
                     "A.J. Brown", "Kenneth Walker", "Cooper Kupp", "Josh Downs"]:
            self.assertIsNone(defense_team(name), name)

    def test_ambiguous_city_alone_does_not_resolve(self):
        self.assertIsNone(defense_team("New York D/ST"))


class Resolve(unittest.TestCase):

    def test_unprojected_player_is_reported_missing_not_a_defense(self):
        ari = WeeklyPlayer(player_id="ARI", name="ARI DEF", position="DEF", team="ARI")
        bal = WeeklyPlayer(player_id="BAL", name="BAL DEF", position="DEF", team="BAL")
        found, missing = resolve(["Jadarian Price", "Baltimore Ravens"], [ari, bal],
                                 "leagues/rosters/league-c.txt")
        self.assertEqual([p.name for p in found], ["BAL DEF"])
        self.assertEqual(missing, ["Jadarian Price"])


if __name__ == "__main__":
    unittest.main()
