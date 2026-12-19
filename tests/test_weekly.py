"""Run with: PYTHONPATH=src .venv/bin/python -m unittest discover tests

Stdlib unittest, so nothing new goes in requirements.txt. The cases are the real
week-4 rows that motivated `is_stale_export` (see the weekly.py docstring).
"""

import unittest
from datetime import datetime

from scoring.weekly import is_stale_export, live_status

EXPORT = datetime(2026, 9, 29, 8, 15).timestamp()           # week-4 files saved


def ms(*args) -> float:
    return datetime(*args).timestamp() * 1000


class StaleExport(unittest.TestCase):

    def test_cleared_after_export_uses_base(self):
        # Puka Nacua: FP 8.7 vs Sleeper 19.1 while hurt; cleared Friday, no tag now.
        self.assertTrue(is_stale_export(0.45, "", ms(2026, 10, 2, 14, 55), EXPORT))

    def test_news_before_export_keeps_discount(self):
        # Jauan Jennings: his news predates the export, so FantasyPros had it.
        self.assertFalse(is_stale_export(0.45, "", ms(2026, 9, 29, 0, 55), EXPORT))

    def test_still_designated_keeps_discount(self):
        # Nico Collins: newer news, but Questionable now — the discount prices that.
        self.assertFalse(is_stale_export(0.44, "Questionable",
                                         ms(2026, 10, 2, 12, 25), EXPORT))

    def test_inside_clamp_is_a_matchup(self):
        # A real matchup read is never second-guessed, however fresh the news.
        self.assertFalse(is_stale_export(0.86, "", ms(2026, 10, 2, 15, 0), EXPORT))
        self.assertFalse(is_stale_export(1.27, "", ms(2026, 10, 2, 15, 0), EXPORT))

    def test_above_ceiling_stays_clamped(self):
        # Not a discount, so nothing can have cleared. Tried symmetric first: it fired
        # on 16 fringe players whose only "news" was Sleeper's routine updates.
        self.assertFalse(is_stale_export(1.70, "", ms(2026, 10, 2, 10, 0), EXPORT))

    def test_missing_timestamps_change_nothing(self):
        # Defenses carry no news_updated; unknown is not evidence of staleness.
        self.assertFalse(is_stale_export(0.45, "", None, EXPORT))
        self.assertFalse(is_stale_export(0.45, "", ms(2026, 10, 2), None))


class LiveStatus(unittest.TestCase):

    def test_projection_row_beats_day_old_dump(self):
        # A.J. Brown, Saturday of week 6: dump said IR, projections said Questionable.
        row = {"player": {"injury_status": "Questionable"}}
        self.assertEqual(live_status(row, {"injury_status": "IR"}), "Questionable")

    def test_cleared_in_row_means_healthy_even_if_dump_says_out(self):
        self.assertEqual(live_status({"player": {"injury_status": None}},
                                     {"injury_status": "Out"}), "")

    def test_falls_back_to_dump_when_row_lacks_the_field(self):
        self.assertEqual(live_status({}, {"injury_status": "Out"}), "Out")


if __name__ == "__main__":
    unittest.main()
