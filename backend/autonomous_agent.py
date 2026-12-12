"""Autonomous trading agent.

Wraps the existing per-symbol decision pipeline with the capabilities that make
the bot self-directed:

* opportunity scanning across a configurable market universe
* watchlist selection (core symbols + strongest opportunities + held positions)
* adaptive scheduling based on market volatility
* performance-based learning (symbol reputation from closed round trips)
* health tracking for self-healing supervision
"""

from __future__ import annotations

import json
import logging
import statistics
from datetime import datetime
from typing import Callable, Iterable, Optional

from config import Config
import database as db
from market_data_service import market_data_service
from market_screener import MarketScreener
from schemas import MarketFeatures

logger = logging.getLogger("trading_bot.autonomous")

FeatureProvider = Callable[[str], MarketFeatures]


def _dedupe(symbols: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for symbol in symbols:
        norm = str(symbol).strip().upper()
        if norm and norm not in seen:
            seen.add(norm)
            result.append(norm)
    return result


class AutonomousTradingAgent:
    """Self-directed planning layer around the 7-agent decision pipeline."""

    MAX_ACTIVE_SYMBOLS = 10
    MIN_OPPORTUNITY_SCORE = 0.05

    def __init__(
        self,
        feature_provider: Optional[FeatureProvider] = None,
        market_screener: Optional[MarketScreener] = None,
    ):
        self._uses_default_provider = feature_provider is None
        self._feature_provider = feature_provider or market_data_service.build_features
        self._screener = market_screener or MarketScreener()
        self.watchlist: list[str] = []
        self.last_scan: Optional[dict] = None
        self.adaptive_interval_minutes = float(Config.TRADING_INTERVAL)
        self.learning: dict = {
            "closed_trades": 0,
            "wins": 0,
            "losses": 0,
            "win_rate": 0.0,
            "symbol_reputation": {},
        }
        self.health: dict = {
            "state": "idle",
            "cycles": 0,
            "consecutive_failures": 0,
            "last_error": None,
            "last_cycle_at": None,
        }

    # ── Universe ──────────────────────────────────────────────────────────
    @staticmethod
    def universe() -> list[str]:
        """Symbols the agent may autonomously choose to trade."""
        symbols = list(getattr(Config, "MARKET_UNIVERSE", None) or [])
        if not symbols:
            symbols = list(Config.TRADING_SYMBOLS or [])
        return _dedupe(symbols)

    @staticmethod
    def _core_symbols() -> list[str]:
        """User-configured symbols are always traded, regardless of score."""
        return _dedupe(Config.TRADING_SYMBOLS or [])

    # ── Learning from realized trades ─────────────────────────────────────
    @classmethod
    def derive_learning(cls, orders: Iterable[dict]) -> dict:
        """Derive win rate and per-symbol reputation from closed round trips.

        A round trip is a SELL matched against the most recent unmatched BUY of
        the same symbol. Reputation ∈ [-1, 1]: +1 = every closed trade won.
        """
        ordered = sorted(orders, key=lambda o: str(o.get("timestamp", "")))
        last_buy: dict[str, float] = {}
        trades: list[float] = []
        per_symbol: dict[str, dict] = {}

        for order in ordered:
            symbol = str(order.get("symbol", "")).upper()
            side = str(order.get("side", "")).upper()
            try:
                price = float(order.get("price", 0.0) or 0.0)
            except (TypeError, ValueError):
                continue
            if not symbol or price <= 0:
                continue

            if side == "BUY":
                last_buy[symbol] = price
            elif side == "SELL" and symbol in last_buy:
                entry = last_buy.pop(symbol)
                if entry <= 0:
                    continue
                ret = (price - entry) / entry
                trades.append(ret)
                stat = per_symbol.setdefault(symbol, {"wins": 0, "losses": 0, "pnl_sum": 0.0})
                if ret > 0:
                    stat["wins"] += 1
                elif ret < 0:
                    stat["losses"] += 1
                stat["pnl_sum"] += ret

        wins = sum(1 for t in trades if t > 0)
        losses = sum(1 for t in trades if t < 0)
        closed = wins + losses
        reputation = {
            symbol: round((stat["wins"] - stat["losses"]) / (stat["wins"] + stat["losses"]), 3)
            for symbol, stat in per_symbol.items()
            if stat["wins"] + stat["losses"] > 0
        }
        return {
            "closed_trades": closed,
            "wins": wins,
            "losses": losses,
            "win_rate": round(wins / closed, 3) if closed else 0.0,
            "symbol_reputation": reputation,
        }

    def refresh_learning(self, orders: Optional[Iterable[dict]] = None) -> dict:
        if orders is None:
            try:
                orders = db.get_orders(limit=500)
            except Exception:
                orders = []
        self.learning = self.derive_learning(orders)
        try:
            db.set_agent_state("learning", json.dumps(self.learning))
        except Exception:
            pass
        return self.learning

    # ── Opportunity scoring ───────────────────────────────────────────────
    def score_features(self, features: MarketFeatures, reputation: float = 0.0) -> Optional[float]:
        """Deterministic opportunity score. Higher = more attractive entry.

        Deliberately aligned with StrategyAgent's entry rules so the symbols
        that rank highest are ones that can actually produce a BUY:
          - RSI < 38 (oversold), or
          - RSI < 48 with MACD above signal (pullback with momentum alignment)
        Momentum/trend alone does not create a buy signal, so it is only a
        small tie-breaker here.
        """
        if features.price <= 0:
            return None

        atr_pct = features.atr / features.price if features.price else 0.0
        volume_ratio = features.volume / features.avg_volume if features.avg_volume else 1.0
        momentum = (features.price / features.sma_20 - 1.0) if features.sma_20 > 0 else 0.0

        score = 0.0
        score += max(-0.15, min(0.15, momentum * 2.0))              # price vs SMA20 (tie-breaker)

        # Primary: does this match a StrategyAgent BUY trigger?
        if features.rsi < 38:
            score += 0.60                                           # oversold entry
        elif features.rsi < 48 and features.macd > features.macd_signal:
            score += 0.45                                           # pullback + MACD alignment
        elif features.rsi >= 68:
            score -= 0.35                                           # overbought / exit territory

        score += 0.20 if features.macd > features.macd_signal else -0.05
        score += 0.10 if features.daily_trend == "BULLISH" else -0.05

        if volume_ratio < 0.35:
            score -= 0.30                                           # low-liquidity regime veto
        else:
            score += 0.10 * min(2.0, volume_ratio - 0.35)           # participation

        score -= 1.50 * max(0.0, atr_pct - 0.04)                    # volatility penalty
        score += 0.25 * max(-1.0, min(1.0, reputation))             # learned reputation
        return round(score, 4)

    # ── Scanning & planning ───────────────────────────────────────────────
    def scan(
        self,
        held_symbols: Optional[Iterable[str]] = None,
        recent_orders: Optional[Iterable[dict]] = None,
    ) -> dict:
        held = _dedupe(held_symbols or [])
        learning = self.refresh_learning(recent_orders)

        # Market-wide discovery: add Yahoo screener symbols (most active /
        # top movers) to the configured universe, then cap the scan size.
        screened: list[str] = []
        if getattr(Config, "MARKET_SCREENING", False):
            try:
                screened = self._screener.symbols()
            except Exception as exc:
                logger.warning("Market screening failed; using configured universe only: %s", exc)

        universe = self.universe()
        max_scan = max(1, int(getattr(Config, "MAX_SCAN_SYMBOLS", 40) or 40))
        scan_symbols = _dedupe(universe + screened)[:max_scan]

        # Batch-download bars only for broad, screen-driven scans. Keeping the
        # small configured universe on the per-symbol path preserves fallbacks
        # and avoids surprising extra downloads when screening is disabled.
        if (
            self._uses_default_provider
            and getattr(Config, "MARKET_SCREENING", False)
            and len(scan_symbols) > 10
        ):
            try:
                market_data_service.prefetch_bars(scan_symbols)
            except Exception as exc:
                logger.debug("Batch prefetch failed: %s", exc)

        candidates: list[dict] = []
        valid_features: list[MarketFeatures] = []
        failed: list[dict] = []

        for symbol in scan_symbols:
            try:
                features = self._feature_provider(symbol)
            except Exception as exc:
                failed.append({"symbol": symbol, "error": str(exc)[:200]})
                continue
            reputation = float(learning["symbol_reputation"].get(symbol, 0.0))
            score = self.score_features(features, reputation)
            if score is None:
                continue
            valid_features.append(features)
            candidates.append({
                "symbol": symbol,
                "score": score,
                "rsi": round(features.rsi, 1),
                "atr_pct": round(features.atr / features.price, 4) if features.price else 0.0,
                "volume_ratio": round(features.volume / features.avg_volume, 2) if features.avg_volume else 1.0,
                "trend": features.daily_trend,
            })

        candidates.sort(key=lambda c: c["score"], reverse=True)
        discovered = [
            c["symbol"] for c in candidates
            if c["score"] >= self.MIN_OPPORTUNITY_SCORE
        ][: self.MAX_ACTIVE_SYMBOLS]

        # Core/user symbols first, then autonomous discoveries, then held
        # positions (so exits always get evaluated even if the setup soured).
        watchlist = _dedupe(self._core_symbols() + discovered + held)

        atr_pcts = [f.atr / f.price for f in valid_features if f.price > 0]
        median_atr = statistics.median(atr_pcts) if atr_pcts else 0.0
        base_interval = float(Config.TRADING_INTERVAL)
        if median_atr >= 0.045:
            adaptive_interval = max(1.0, base_interval / 2)
            regime_heat = "high"
        elif atr_pcts and median_atr <= 0.015:
            adaptive_interval = min(60.0, base_interval * 2)
            regime_heat = "low"
        else:
            adaptive_interval = base_interval
            regime_heat = "normal"

        return {
            "timestamp": datetime.now().isoformat(),
            "universe_size": len(universe),
            "screened_count": len(screened),
            "screened_symbols": screened[:25],
            "scan_size": len(scan_symbols),
            "watchlist": watchlist,
            "top_candidates": candidates[: self.MAX_ACTIVE_SYMBOLS],
            "failed": failed,
            "median_atr_pct": round(median_atr, 4),
            "regime_heat": regime_heat,
            "adaptive_interval_minutes": round(adaptive_interval, 2),
        }

    def plan(
        self,
        held_symbols: Optional[Iterable[str]] = None,
        recent_orders: Optional[Iterable[dict]] = None,
    ) -> list[str]:
        """Scan the universe and return the watchlist for this cycle."""
        scan = self.scan(held_symbols=held_symbols, recent_orders=recent_orders)
        self.watchlist = scan["watchlist"]
        self.last_scan = {k: v for k, v in scan.items() if k != "watchlist"}
        self.adaptive_interval_minutes = scan["adaptive_interval_minutes"]
        try:
            db.set_agent_state("watchlist", json.dumps(scan))
        except Exception:
            pass
        logger.info(
            "Autonomous scan: %d/%d candidates, watchlist=%s, interval=%.1fmin (%s volatility)",
            len(scan["top_candidates"]), scan["universe_size"],
            ",".join(self.watchlist) or "none",
            self.adaptive_interval_minutes, scan["regime_heat"],
        )
        return self.watchlist

    # ── Health / self-healing supervision ─────────────────────────────────
    def record_cycle(self, success: bool, error: Optional[str] = None) -> None:
        self.health["cycles"] += 1
        self.health["last_cycle_at"] = datetime.now().isoformat()
        if success:
            self.health["state"] = "running"
            self.health["consecutive_failures"] = 0
        else:
            self.health["state"] = "degraded"
            self.health["consecutive_failures"] += 1
            self.health["last_error"] = (error or "")[:500]

    def record_stop(self) -> None:
        self.health["state"] = "stopped"

    def suggested_sleep_seconds(self, consecutive_failures: int = 0) -> float:
        """Adaptive cadence with exponential backoff after failures."""
        base = max(60.0, float(self.adaptive_interval_minutes) * 60.0)
        if consecutive_failures <= 0:
            return base
        return min(3600.0, base * (2 ** min(consecutive_failures, 5)))

    def status(self) -> dict:
        return {
            "mode": "autonomous",
            "market_screening": bool(getattr(Config, "MARKET_SCREENING", False)),
            "screener_types": list(getattr(Config, "SCREENER_TYPES", []) or []),
            "universe": self.universe(),
            "core_symbols": self._core_symbols(),
            "watchlist": self.watchlist,
            "adaptive_interval_minutes": round(self.adaptive_interval_minutes, 2),
            "last_scan": self.last_scan,
            "learning": self.learning,
            "health": self.health,
        }


autonomous_agent = AutonomousTradingAgent()
