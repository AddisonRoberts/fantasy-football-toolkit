"""Read-only client for the Sleeper API (no auth required)."""

from .client import SleeperClient, SleeperError, load_leagues, resolve

__all__ = ["SleeperClient", "SleeperError", "load_leagues", "resolve"]
