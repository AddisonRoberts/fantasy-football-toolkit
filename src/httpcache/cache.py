"""Filesystem cache for FantasyPros responses, keyed by endpoint + params.

Draft prep means pulling the same rankings repeatedly. Quota is finite, so every
response lands on disk with the timestamp it was fetched at. That timestamp is not
bookkeeping — recommendations have to cite when the data was pulled, and during the
season data more than a few days old needs to be called out as stale.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class CacheEntry:
    """A cached response plus the provenance needed to cite it."""

    payload: Any
    fetched_at: float
    endpoint: str
    params: dict[str, Any]
    source: str = "FantasyPros"

    @property
    def age_seconds(self) -> float:
        return time.time() - self.fetched_at

    @property
    def fetched_at_iso(self) -> str:
        from datetime import datetime, timezone

        return (
            datetime.fromtimestamp(self.fetched_at, tz=timezone.utc)
            .astimezone()
            .isoformat(timespec="seconds")
        )

    def age_human(self) -> str:
        s = int(self.age_seconds)
        if s < 90:
            return f"{s}s"
        if s < 5400:
            return f"{s // 60}m"
        if s < 172800:
            return f"{s // 3600}h"
        return f"{s // 86400}d"

    def citation(self) -> str:
        """One-line provenance string for use in a recommendation."""
        return (
            f"{self.source} {self.endpoint} "
            f"({', '.join(f'{k}={v}' for k, v in sorted(self.params.items())) or 'no params'}), "
            f"fetched {self.fetched_at_iso} (cache age {self.age_human()})"
        )


class ResponseCache:
    """JSON-on-disk cache. Keys hash endpoint + params; the key is never part of the key."""

    def __init__(
        self, directory: Path, default_ttl: int, source: str = "FantasyPros"
    ) -> None:
        self.directory = Path(directory)
        self.default_ttl = default_ttl
        self.source = source  # named in citations, so Sleeper data isn't mislabeled

    def _key(self, endpoint: str, params: dict[str, Any]) -> str:
        canonical = json.dumps(
            {"endpoint": endpoint, "params": {k: v for k, v in sorted(params.items())}},
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode()).hexdigest()[:20]

    def path_for(self, endpoint: str, params: dict[str, Any]) -> Path:
        slug = endpoint.strip("/").replace("/", "_") or "root"
        return self.directory / f"{slug}.{self._key(endpoint, params)}.json"

    def get(
        self, endpoint: str, params: dict[str, Any], ttl: int | None = None
    ) -> CacheEntry | None:
        """Return the cached entry if present and within TTL. ttl=0 forces a miss."""
        effective_ttl = self.default_ttl if ttl is None else ttl
        if effective_ttl <= 0:
            return None

        path = self.path_for(endpoint, params)
        if not path.exists():
            return None

        try:
            raw = json.loads(path.read_text())
        except (json.JSONDecodeError, OSError):
            return None  # corrupt entry — treat as a miss and let it be overwritten

        fetched_at = raw.get("fetched_at", 0)
        if time.time() - fetched_at > effective_ttl:
            return None

        return CacheEntry(
            payload=raw.get("payload"),
            fetched_at=fetched_at,
            endpoint=raw.get("endpoint", endpoint),
            params=raw.get("params", params),
            source=self.source,
        )

    def set(self, endpoint: str, params: dict[str, Any], payload: Any) -> CacheEntry:
        entry = CacheEntry(
            payload=payload,
            fetched_at=time.time(),
            endpoint=endpoint,
            params=params,
            source=self.source,
        )
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.path_for(endpoint, params)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(
                {
                    "endpoint": entry.endpoint,
                    "params": entry.params,
                    "fetched_at": entry.fetched_at,
                    "fetched_at_iso": entry.fetched_at_iso,
                    "payload": entry.payload,
                },
                indent=2,
            )
        )
        tmp.replace(path)  # atomic — a killed process never leaves a half-written entry
        return entry

    def clear(self) -> int:
        if not self.directory.exists():
            return 0
        n = 0
        for f in self.directory.glob("*.json"):
            f.unlink()
            n += 1
        return n
