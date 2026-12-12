from datetime import datetime, timedelta
from typing import Iterable, Optional

from config import Config
from schemas import AgentDecision, MarketFeatures, PortfolioSnapshot, PositionSnapshot, RiskVerdict


class RiskManager:
    MIN_CONFIDENCE = 0.62
    MAX_POSITION_PCT = 0.20
    MAX_TOTAL_EXPOSURE_PCT = 0.85
    MAX_OPEN_POSITIONS = 8
    MAX_DAILY_LOSS_PCT = 0.03
    COOLDOWN_MINUTES = 15

    @classmethod
    def evaluate(
        cls,
        decision: AgentDecision,
        market: MarketFeatures,
        portfolio: PortfolioSnapshot,
        position: PositionSnapshot,
        recent_orders: Optional[Iterable[dict]] = None,
    ) -> RiskVerdict:
        checks = {
            "min_confidence": cls.MIN_CONFIDENCE,
            "max_position_pct": cls.MAX_POSITION_PCT,
            "max_total_exposure_pct": cls.MAX_TOTAL_EXPOSURE_PCT,
            "max_open_positions": cls.MAX_OPEN_POSITIONS,
            "max_daily_loss_pct": cls.MAX_DAILY_LOSS_PCT,
            "cooldown_minutes": cls.COOLDOWN_MINUTES,
        }

        if decision.decision == "HOLD":
            return RiskVerdict(approved=True, adjusted_quantity=0.0, status="APPROVED", checks=checks)

        if market.price <= 0:
            return cls._reject("Invalid market price.", checks)

        if portfolio.total_value <= 0:
            return cls._reject("Portfolio value is unavailable.", checks)

        if decision.confidence < cls.MIN_CONFIDENCE:
            return cls._reject(f"Confidence {decision.confidence:.2f} below {cls.MIN_CONFIDENCE:.2f}.", checks)

        daily_loss_pct = abs(min(portfolio.daily_change, 0.0)) / portfolio.total_value
        checks["daily_loss_pct"] = daily_loss_pct
        if daily_loss_pct >= cls.MAX_DAILY_LOSS_PCT:
            return cls._reject("Daily loss guard is active.", checks)

        cooldown_reason = cls._cooldown_reason(decision.symbol, recent_orders or [])
        if cooldown_reason:
            return cls._reject(cooldown_reason, checks)

        if decision.decision == "SELL":
            if position.shares <= 0:
                return cls._reject("No open position available to sell.", checks)
            qty = min(decision.quantity, position.shares)
            return RiskVerdict(approved=qty > 0, adjusted_quantity=qty, status="APPROVED", checks=checks)

        buying_power = portfolio.buying_power or portfolio.cash
        if buying_power <= market.price:
            return cls._reject("Buying power is below one share/unit.", checks)

        if portfolio.open_positions >= cls.MAX_OPEN_POSITIONS and position.shares <= 0:
            return cls._reject("Maximum open position count reached.", checks)

        current_position_value = position.shares * market.price
        max_position_value = portfolio.total_value * cls.MAX_POSITION_PCT
        remaining_position_value = max(0.0, max_position_value - current_position_value)
        
        # Enforce MAX_TOTAL_EXPOSURE_PCT limit
        max_allowed_exposure = portfolio.total_value * cls.MAX_TOTAL_EXPOSURE_PCT
        remaining_exposure_allocation = max(0.0, max_allowed_exposure - portfolio.holdings_value)

        max_cash_allocation = min(buying_power * 0.20, remaining_position_value, remaining_exposure_allocation)
        requested_value = max(0.0, decision.quantity * market.price)
        approved_value = min(requested_value, max_cash_allocation)

        checks.update({
            "buying_power": buying_power,
            "current_position_value": current_position_value,
            "max_position_value": max_position_value,
            "max_total_exposure": max_allowed_exposure,
            "remaining_exposure_allocation": remaining_exposure_allocation,
            "requested_value": requested_value,
            "approved_value": approved_value,
        })

        if approved_value < market.price:
            return cls._reject("Risk sizing leaves less than one share/unit to buy.", checks)

        return RiskVerdict(
            approved=True,
            adjusted_quantity=round(approved_value / market.price, 4),
            status="APPROVED" if approved_value == requested_value else "RESIZED",
            reason=None if approved_value == requested_value else "Position resized by risk manager.",
            checks=checks,
        )

    @classmethod
    def should_skip_analysis(
        cls,
        symbol: str,
        portfolio: PortfolioSnapshot,
        position: PositionSnapshot,
        recent_orders: Iterable[dict],
        price: float,
    ) -> Optional[str]:
        """
        Evaluate if a trade for this symbol would be immediately and deterministically vetoed,
        meaning we can bypass fetching headlines and performing LLM sentiment analysis.
        Returns a string reason if we should skip, otherwise None.
        """
        # 1. Daily loss guard
        if portfolio.total_value > 0:
            daily_loss_pct = abs(min(portfolio.daily_change, 0.0)) / portfolio.total_value
            if daily_loss_pct >= cls.MAX_DAILY_LOSS_PCT:
                return f"Daily loss guard active ({daily_loss_pct:.2%} >= limit {cls.MAX_DAILY_LOSS_PCT:.2%})"

        # 2. Cooldown active
        cooldown_reason = cls._cooldown_reason(symbol, recent_orders)
        if cooldown_reason:
            return cooldown_reason

        # 3. Maximum open positions reached (and we do not own the symbol)
        if portfolio.open_positions >= cls.MAX_OPEN_POSITIONS and position.shares <= 0:
            return f"Maximum open position count reached ({portfolio.open_positions} >= {cls.MAX_OPEN_POSITIONS})"

        # 4. Cash / buying power below one unit of the symbol (and we do not own it)
        buying_power = portfolio.buying_power or portfolio.cash
        if price > 0 and buying_power < price and position.shares <= 0:
            return f"Insufficient buying power (${buying_power:.2f}) to purchase one unit of {symbol} at ${price:.2f}"

        # 5. Portfolio total exposure limit already reached or exceeded (and we do not own it)
        if portfolio.total_value > 0 and position.shares <= 0:
            max_allowed_exposure = portfolio.total_value * cls.MAX_TOTAL_EXPOSURE_PCT
            if portfolio.holdings_value >= max_allowed_exposure:
                return f"Portfolio total exposure (${portfolio.holdings_value:.2f}) is at or above the limit of {cls.MAX_TOTAL_EXPOSURE_PCT*100:.0f}% of equity"

        return None

    @classmethod
    def snapshot(cls, portfolio: dict, positions: list[dict], recent_orders: list[dict]) -> dict:
        total_value = float(portfolio.get("total_value", 0.0) or 0.0)
        daily_change = float(portfolio.get("daily_change", 0.0) or 0.0)
        exposure = sum(float(p.get("market_value", 0.0) or 0.0) for p in positions)
        daily_loss_pct = abs(min(daily_change, 0.0)) / total_value if total_value > 0 else 0.0
        return {
            "buying_power": float(portfolio.get("buying_power", portfolio.get("cash", 0.0)) or 0.0),
            "cash": float(portfolio.get("cash", 0.0) or 0.0),
            "total_value": total_value,
            "open_positions": len(positions),
            "exposure_pct": exposure / total_value if total_value > 0 else 0.0,
            "daily_loss_pct": daily_loss_pct,
            "daily_loss_guard_active": daily_loss_pct >= cls.MAX_DAILY_LOSS_PCT,
            "cooldown_minutes": cls.COOLDOWN_MINUTES,
            "recent_orders": len(recent_orders),
        }

    @classmethod
    def _reject(cls, reason: str, checks: dict) -> RiskVerdict:
        return RiskVerdict(approved=False, adjusted_quantity=0.0, status="REJECTED", reason=reason, checks=checks)

    @classmethod
    def _cooldown_reason(cls, symbol: str, recent_orders: Iterable[dict]) -> Optional[str]:
        cutoff = datetime.now() - timedelta(minutes=cls.COOLDOWN_MINUTES)
        for order in recent_orders:
            if str(order.get("symbol", "")).upper() != symbol.upper():
                continue
            try:
                order_time = datetime.fromisoformat(str(order.get("timestamp", "")).replace("Z", "+00:00")).replace(tzinfo=None)
            except ValueError:
                continue
            if order_time >= cutoff and str(order.get("status", "")).upper() in {"FILLED", "SUBMITTED", "ACCEPTED", "NEW"}:
                return f"Cooldown active after recent {symbol} order."
        return None
