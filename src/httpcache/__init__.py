"""On-disk cache for HTTP responses, with the fetch timestamp kept alongside the body.

The timestamp is the point of this module. Rule 4 in CLAUDE.md requires every
recommendation to cite when its data was pulled, and "now" is the wrong answer when a
cached response is three hours or three days old. `CacheEntry.citation()` reports the
age the caller actually has, not the age they might assume.

This began life inside a FantasyPros API client. That client has been retired — its free
tier capped every useful endpoint at 10 rows — but the cache outlived it and is used by
the Sleeper client, so it lives here under a name that describes what it does.
"""

from .cache import CacheEntry, ResponseCache

__all__ = ["CacheEntry", "ResponseCache"]
