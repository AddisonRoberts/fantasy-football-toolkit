"""The NFL season every board is built for.

Set FF_SEASON to move to a new year (for example `export FF_SEASON=2027`). The default is
the season this toolkit was built and tested on. Some labels and the Underdog usage
source still name the prior season; see docs/new-season.md.
"""
import os

SEASON = int(os.environ.get("FF_SEASON", "2026"))
PRIOR = SEASON - 1
