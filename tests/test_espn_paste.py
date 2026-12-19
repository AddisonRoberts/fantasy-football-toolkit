"""Run with: PYTHONPATH=src .venv/bin/python -m unittest discover tests"""

import unittest

from scoring.espn_activity import parse_league_rosters_paste, render_league_rosters

# Trimmed from the real week-6 copy of the League Rosters page.
PASTE = """Lamb Chops
(4-1-0)
SLOT
PLAYER
ACQ
QB
Joe BurrowJoe Burrow
Joe Burrow
CIN
QB
Draft
D/ST
Ravens D/STRavens D/ST
Ravens D/ST
BAL
D/ST
Draft
Bench
Deebo Samuel Sr.Deebo Samuel Sr.
Deebo Samuel Sr.
O
SF
WR
Free Agency
Bench
A.J. BrownA.J. Brown
A.J. Brown
IR
NE
WR
Free Agency
View Team

Team Two
(4-1-0)
SLOT
PLAYER
ACQ
Bench
Travis HunterTravis Hunter
Travis Hunter
JAX
WR, CB
Draft
Bench

Empty
View Team
Propose Trade
The Harbor Gulls
(2-3-0)
SLOT
PLAYER
ACQ
RB

Empty
Bench
Josh JacobsJosh Jacobs
Josh Jacobs
DTD
GB
RB
Draft
"""


class LeagueRostersPaste(unittest.TestCase):

    def setUp(self):
        self.teams = parse_league_rosters_paste(PASTE)

    def test_teams_and_records(self):
        self.assertEqual([(t, r) for t, r, _ in self.teams],
                         [("Lamb Chops", "4-1-0"), ("Team Two", "4-1-0"),
                          ("The Harbor Gulls", "2-3-0")])

    def test_injury_flags_are_kept_and_not_read_as_teams(self):
        mine = {p.name: p for p in self.teams[0][2]}
        self.assertEqual((mine["Deebo Samuel Sr."].nfl, mine["Deebo Samuel Sr."].status),
                         ("SF", "O"))
        self.assertEqual((mine["A.J. Brown"].nfl, mine["A.J. Brown"].status), ("NE", "IR"))
        gulls = self.teams[2][2]
        self.assertEqual([(p.name, p.nfl, p.status) for p in gulls],
                         [("Josh Jacobs", "GB", "DTD")])

    def test_empty_slots_and_dual_positions(self):
        self.assertEqual([(p.name, p.pos) for p in self.teams[1][2]],
                         [("Travis Hunter", "WR")])

    def test_render_marks_you_and_writes_dst(self):
        out = render_league_rosters(self.teams, "# header\n", "Lamb Chops")
        self.assertIn("## Lamb Chops (4-1-0)  <<< YOU", out)
        self.assertIn("Ravens D/ST | BAL DST", out)
        self.assertIn("## Team Two (4-1-0)\n", out)


if __name__ == "__main__":
    unittest.main()
