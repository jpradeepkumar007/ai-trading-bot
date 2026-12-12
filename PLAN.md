# Agentic Trading Intelligence Upgrade Plan

## Summary
Upgrade the bot from a single LLM invoker plus RSI/MACD fallback into a paper-first, agentic decision system using LangGraph. The new engine will combine technical analysis, broker/account state, news/sentiment, market regime, risk controls, and backtest evidence before producing any trade decision.

Assumed defaults:
- Autonomy: paper-first autonomous execution only.
- Market scope: US stocks/ETFs first.
- Agent platform: LangGraph.

## Key Changes
- Replace `AIEngine.get_trading_decision(...)` with an agent workflow:
  - `MarketDataAgent`: fetches bars, volume, volatility, trend, RSI/MACD/EMA/ATR.
  - `NewsSentimentAgent`: summarizes yfinance/news headlines and scores sentiment.
  - `RegimeAgent`: classifies market state as trending, mean-reverting, volatile, or low-liquidity.
  - `PortfolioAgent`: reads Alpaca buying power, positions, exposure, and current risk.
  - `StrategyAgent`: proposes BUY/SELL/HOLD with entry, size, stop, take-profit, and confidence.
  - `RiskManagerAgent`: can veto or resize trades based on max position size, buying power, daily loss, exposure, volatility, and duplicate orders.
  - `FinalDecisionAgent`: emits one validated structured decision.

- Introduce a structured decision contract:
  - `symbol`, `decision`, `quantity`, `confidence`, `entry_price`, `stop_loss`, `take_profit`, `risk_reward`, `time_horizon`, `agents_used`, `rationale`, `veto_reason`.
  - Store the full agent trace in the DB so the UI can show why a trade happened.

- Add a knowledge-source layer:
  - Alpaca account, positions, orders, and buying power remain source of truth.
  - yfinance remains initial market/news source.
  - Add pluggable providers behind interfaces so Polygon/Alpaca Market Data/Finnhub/SEC/news APIs can be added later without changing strategy logic.

- Add strategy safety and efficiency improvements:
  - Cache market data per loop so each symbol is not refetched repeatedly.
  - Avoid LLM calls when deterministic risk or market filters already force HOLD.
  - Use ATR-based dynamic stop/take-profit instead of only fixed percentages.
  - Add confidence thresholds: low-confidence decisions become HOLD.
  - Add cooldowns after trades to prevent repeated churn on the same symbol.
  - Add portfolio-level exposure caps, daily max-loss guard, and max open positions.

- Add backtesting and scoring:
  - Implement a backtest runner that replays historical bars through the same decision engine in dry-run mode.
  - Track win rate, max drawdown, Sharpe-like return/risk, average trade return, and rejected-risk decisions.
  - Gate paper/live autonomy behind passing backtest thresholds.

## Implementation Plan
- Backend architecture:
  - Add `agent_engine.py` for LangGraph workflow orchestration.
  - Add `market_data_service.py` for cached bars/news/features.
  - Add `risk_manager.py` for deterministic trade validation and sizing.
  - Add `schemas.py` for Pydantic models used by agents, DB, API, and tests.
  - Keep `bot.py` as the scheduler/executor, but move decision-making out of it.

- Database/API:
  - Extend `decisions` to store structured JSON trace and risk verdict.
  - Add tables or JSON columns for backtest runs and strategy metrics.
  - Add API endpoints for latest agent trace, risk status, and backtest summaries.
  - Keep existing UI endpoints compatible where possible.

- Frontend:
  - Update Brain Feed to show agent stages, risk vetoes, confidence, and data sources.
  - Add a compact “Risk Guard” panel showing buying power, max exposure, daily loss status, and blocked trades.
  - Add backtest results view before enabling stronger autonomy.

## Test Plan
- Unit tests:
  - Agent state transitions produce valid structured decisions.
  - Risk manager vetoes insufficient buying power, oversize positions, duplicate orders, and max-loss breaches.
  - Market data cache prevents repeated fetches in one loop.
  - LLM JSON parsing falls back safely to HOLD on malformed output.

- Integration tests:
  - Full agent workflow with mocked market data, news, Alpaca account, and positions.
  - Paper execution only submits orders after risk approval.
  - Backtest runner produces deterministic metrics from fixed historical data.
  - Existing dashboard APIs continue returning portfolio, positions, orders, decisions.

- Acceptance criteria:
  - No trade can bypass deterministic risk checks.
  - A BUY decision uses Alpaca buying power and portfolio exposure, not local defaults.
  - Every decision has a trace showing inputs, agent rationale, final decision, and any veto.
  - Bot can run with no LLM key using deterministic strategy agents.
  - Paper mode is the default for autonomous execution.

## Assumptions
- LangGraph is acceptable as the agentic platform.
- First version optimizes US stocks/ETFs; crypto can be added as a separate market adapter.
- The system should become more autonomous in paper trading first, not immediately live autonomous.
- Existing Groq integration can remain as the first LLM provider, wrapped behind a provider interface.
