"""Market-wide opportunity discovery via Yahoo Finance predefined screeners.

The autonomous agent's accuracy depends on *which* symbols it looks at. This
module pulls the whole market's most active / biggest mover lists from Yahoo,
caches them for a TTL, and feeds them to the agent's opportunity scorer — so
the bot discovers candidates beyond a hardcoded watchlist.
"""

import logging
import time

import yfinance as yf

from config import Config

logger = logging.getLogger("trading_bot.screener")


def _dedupe(symbols):
    seen = set()
    result = []
    for symbol in symbols:
        norm = str(symbol or "").strip().upper()
        if norm and norm not in seen:
            seen.add(norm)
            result.append(norm)
    return result


class MarketScreener:
    def __init__(self, fetch_screen=None):
        # fetch_screen(screen_id, count) -> list[symbol]  (injectable for tests)
        self._fetch_screen = fetch_screen or self._fetch_from_yahoo
        self._cache: list[str] = []
        self._fetched_at = 0.0

    def symbols(self, force: bool = False) -> list[str]:
        """Return cached market candidates, refreshing after the TTL."""
        ttl_seconds = max(60, int(getattr(Config, "SCREENER_TTL_MINUTES", 15)) * 60)
        now = time.monotonic()
        if not force and self._cache and (now - self._fetched_at) < ttl_seconds:
            return list(self._cache)

        screen_types = list(getattr(Config, "SCREENER_TYPES", None) or ["most_actives"])
        per_type = int(getattr(Config, "SCREENER_SYMBOLS_PER_TYPE", 25))

        collected: list[str] = []
        for screen_id in screen_types:
            try:
                collected.extend(self._fetch_screen(screen_id, per_type))
            except Exception as exc:
                logger.warning("Market screener '%s' failed: %s", screen_id, exc)

        symbols = _dedupe(collected)
        if symbols:
            self._cache = symbols
            self._fetched_at = now
            logger.info(
                "Market screener: %d symbols from %s",
                len(symbols), ",".join(screen_types),
            )
        elif not self._cache:
            logger.warning("Market screener returned no symbols; using configured universe only.")
        return list(self._cache)

    @staticmethod
    def _fetch_from_yahoo(screen_id: str, count: int) -> list[str]:
        result = yf.screen(screen_id, count=count)
        quotes = result.get("quotes", []) if isinstance(result, dict) else []
        return [
            q.get("symbol")
            for q in quotes
            if isinstance(q, dict) and q.get("symbol")
        ]
