import logging
from statistics import mean, pstdev

import yfinance as yf

import database as db
from agent_engine import AgentTradingEngine
from market_data_service import MarketDataService
from schemas import BacktestRun, SentimentSnapshot

logger = logging.getLogger("trading_bot.backtest")


class BacktestRunner:
    @classmethod
    def run(cls, symbols: list[str], period: str = "3mo", interval: str = "1d", initial_cash: float = 100000.0) -> dict:
        trades: list[float] = []
        wins = 0
        losses = 0
        rejected = 0
        equity_curve: list[float] = [initial_cash]

        for symbol in symbols:
            try:
                history = yf.Ticker(symbol).history(period=period, interval=interval)
            except Exception as exc:
                logger.warning("Backtest data fetch failed for %s: %s", symbol, exc)
                continue

            if history.empty or len(history) < 35:
                continue

            cash = initial_cash / max(len(symbols), 1)
            shares = 0.0
            avg_cost = 0.0
            data_service = MarketDataService()

            for idx in range(35, len(history)):
                window = history.iloc[:idx].copy()
                features = data_service.build_features(symbol, bars=window)
                market_value = shares * features.price
                total_value = cash + market_value
                portfolio = {
                    "cash": cash,
                    "buying_power": cash,
                    "total_value": total_value,
                    "holdings_value": market_value,
                    "daily_change": 0.0,
                    "open_positions": 1 if shares > 0 else 0,
                    "source": "backtest",
                }
                position = {
                    "symbol": symbol,
                    "shares": shares,
                    "average_cost": avg_cost,
                    "current_price": features.price,
                    "market_value": market_value,
                }
                sentiment = SentimentSnapshot(
                    sentiment_score=0.0,
                    summary="Backtest neutral sentiment; news replay not enabled.",
                    source="backtest",
                )
                decision, _trace = AgentTradingEngine.decide(
                    symbol,
                    features,
                    sentiment,
                    portfolio,
                    position,
                    recent_orders=[],
                )

                if decision.get("risk_status") == "REJECTED":
                    rejected += 1

                if decision["decision"] == "BUY" and decision["quantity"] > 0 and cash >= decision["quantity"] * features.price:
                    cost = decision["quantity"] * features.price
                    avg_cost = ((shares * avg_cost) + cost) / (shares + decision["quantity"]) if shares + decision["quantity"] > 0 else 0.0
                    shares += decision["quantity"]
                    cash -= cost
                elif decision["decision"] == "SELL" and shares > 0:
                    qty = min(decision["quantity"], shares)
                    proceeds = qty * features.price
                    trade_return = ((features.price - avg_cost) / avg_cost) * 100 if avg_cost > 0 else 0.0
                    trades.append(trade_return)
                    wins += 1 if trade_return > 0 else 0
                    losses += 1 if trade_return <= 0 else 0
                    cash += proceeds
                    shares -= qty
                    if shares <= 0:
                        avg_cost = 0.0

                equity_curve.append(cash + shares * features.price)

        total_return_pct = ((equity_curve[-1] - initial_cash) / initial_cash) * 100 if equity_curve else 0.0
        max_drawdown_pct = cls._max_drawdown(equity_curve)
        win_rate = (wins / len(trades)) * 100 if trades else 0.0
        avg_trade = mean(trades) if trades else 0.0
        volatility = pstdev(trades) if len(trades) > 1 else 0.0
        # Simple trade-level Sharpe ratio: avg return / volatility
        sharpe_ratio = avg_trade / volatility if volatility > 0 and len(trades) > 1 else 0.0
        quality_note = "Pass" if trades and win_rate >= 45 and max_drawdown_pct <= 20 else "Needs more paper validation"

        run = BacktestRun(
            symbols=symbols,
            period=f"{period}/{interval}",
            trades=len(trades),
            wins=wins,
            losses=losses,
            win_rate=round(win_rate, 2),
            total_return_pct=round(total_return_pct, 2),
            max_drawdown_pct=round(max_drawdown_pct, 2),
            average_trade_return_pct=round(avg_trade, 2),
            rejected_trades=rejected,
            sharpe_ratio=round(sharpe_ratio, 2),
            summary=f"{quality_note}. Sharpe={sharpe_ratio:.2f}, Volatility={volatility:.2f}%.",
        )
        payload = run.model_dump()
        payload["id"] = db.add_backtest_run(payload)
        return payload

    @staticmethod
    def _max_drawdown(equity_curve: list[float]) -> float:
        peak = equity_curve[0] if equity_curve else 0.0
        max_dd = 0.0
        for equity in equity_curve:
            peak = max(peak, equity)
            if peak > 0:
                max_dd = max(max_dd, (peak - equity) / peak)
        return max_dd * 100
