# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Architecture

The project is an **autonomous AI trading bot** with three processes:

```
Frontend (React/Vite) -- port 5173
  |  (HTTP polling every 5s)
Backend API (FastAPI)   -- port 8000
  |  (daemon thread loop, adaptive cadence)
  |-- TradingBot._loop() -- scheduler/executor with failure backoff
  |     |-- AutonomousTradingAgent (market-wide scan: MARKET_UNIVERSE +
  |     |     Yahoo screeners → scores opportunities, builds watchlist,
  |     |     learns symbol reputation, adaptive interval; ignores dust positions)
  |     |-- RiskManager (deterministic pre-checks: daily loss guard, cooldown, max pos)
  |     |-- MarketDataService (cached yfinance bars/news, computes RSI/MACD/ATR/SMA/EMA)
  |     |-- AIEngine (news sentiment via Groq qwen3-32b)
  |     |-- AgentTradingEngine (7-agent LangGraph pipeline)
  |     |-- alpaca_service (Alpaca brokerage, paper by default)
  |     +-- database (SQLite: portfolio, positions, orders, decisions, backtest_runs, logs, agent_state)
  |
  |-- BacktestRunner (replays history through same agent pipeline, gates paper trading)

LLM Proxy (groq_proxy.py) -- port 4000
     (translates Anthropic Messages API to Groq via LiteLLM; maps claude-* to qwen3-32b/llama)
```

### Directories

- `backend/` — Python FastAPI backend. All `.py` files are standalone modules.
- `frontend/` — React 19 + Vite 8 + Recharts 3 dashboard.
- `config.yaml` — LiteLLM proxy model routing.
- `groq_proxy.py` — Standalone FastAPI proxy (Anthropic → Groq format translation).

### Key Backend Files

| File | Role |
|---|---|
| `main.py` | FastAPI server: REST endpoints for portfolio, positions, orders, decisions, logs, risk, backtests, settings, bot start/stop |
| `bot.py` | `TradingBot` daemon loop. Calls stop-loss/take-profit checks, then iterates the autonomous watchlist through market features → sentiment → agent decision → execute. `autostart()` launches the agent on API boot (safety-gated) |
| `autonomous_agent.py` | Self-directed planning layer: scans `MARKET_UNIVERSE` + screened symbols, scores opportunities (momentum/RSI/MACD/volume/volatility), builds the cycle watchlist (core + discoveries + held), adapts cadence to volatility, derives per-symbol reputation from closed round trips, tracks health for self-healing backoff |
| `market_screener.py` | Market-wide discovery: pulls Yahoo predefined screeners (`most_actives`, `day_gainers`, `day_losers`, …), dedupes results, caches for `SCREENER_TTL_MINUTES`. Symbols are scored with batched `yf.download` bars |
| `agent_engine.py` | **7-agent LangGraph pipeline**: MarketData → NewsSentiment → Regime → Portfolio → Strategy → RiskManager → FinalDecision. Falls back to sequential if LangGraph not installed |
| `ai_engine.py` | Groq LLM sentiment analysis + decision. Delegates to `AgentTradingEngine.decide()`, falls back to RSI/MACD rules on failure |
| `risk_manager.py` | Deterministic rules: confidence threshold (0.62), max position (20% equity), max exposure (85%), max 8 positions, 3% daily loss cap, 15-min cooldown |
| `market_data_service.py` | `YFinanceProvider` for bars/news. `MarketDataService.build_features()` computes technical indicators via `ta` lib |
| `backtest_runner.py` | Replays historical bars through agent pipeline, tracks win rate/drawdown/return. Quality gate: win rate >= 45%, drawdown <= 20% |
| `alpaca_service.py` | Alpaca brokerage integration. Paper API by default. Account snapshot, positions, orders |
| `database.py` | SQLite via sqlite3. 6 tables, schema migration helper, CRUD for all entities |
| `schemas.py` | Pydantic models: MarketFeatures, SentimentSnapshot, AgentDecision, AgentTrace, RiskVerdict, BacktestRun |
| `config.py` | Singleton config via env vars (GROQ_API_KEY, ALPACA_*, LIVE_TRADING, RISK_TOLERANCE, STOP_LOSS_PCT, etc.) |
| `test_bot.py` | Unit tests (unittest + mock) for DB init, sentiment fallback, decision fallback, full iteration |

### Agent Pipeline (agent_engine.py)

The 7-agent LangGraph `StateGraph` runs in order. Each agent reads/writes `AgentState` (TypedDict):

1. **MarketDataAgent** — records price, RSI, MACD, ATR, volume, trend
2. **NewsSentimentAgent** — records sentiment score and headlines
3. **RegimeAgent** — classifies: trending-up, trending-down, volatile, low-liquidity, mean-reverting
4. **PortfolioAgent** — records cash, buying power, positions, exposure
5. **StrategyAgent** — proposes BUY/SELL/HOLD with qty, confidence, ATR stop-loss/take-profit, risk/reward
6. **RiskManagerAgent** — runs RiskManager.evaluate(), can veto or resize
7. **FinalDecisionAgent** — emits validated AgentDecision

### Safety Model

- **Paper-first**: LIVE_TRADING requires ALPACA_PAPER=True
- **Backtest-gated**: GATED_BY_BACKTEST (default True) blocks bot start without a passing backtest
- **Autonomous start, still gated**: `AUTONOMOUS_START` (default True) launches the loop on API boot; `AUTO_BOOTSTRAP_BACKTEST` lets the agent run its own backtest to satisfy the gate, never bypass it
- **Self-directed watchlist**: user `TRADING_SYMBOLS` are always traded; discoveries from `MARKET_UNIVERSE` and Yahoo screeners are added only above the opportunity-score threshold; held positions are always included so exits are evaluated
- **Dust positions ignored**: Alpaca positions below $1 / 6-decimal precision are excluded from the position list, so they cannot trip `MAX_OPEN_POSITIONS` or spam failed-exit errors
- **Self-healing**: consecutive loop failures double the sleep interval up to a 1-hour cap; health/watchlist/learning are persisted in `agent_state`
- **Deterministic pre-checks** skip LLM calls for: daily loss guard, cooldown, max positions, insufficient funds, max exposure
- **RiskManager.evaluate()** on every decision: confidence floor, position sizing, buying power, exposure cap
- **ATR-based** stop-loss/take-profit (not just fixed percentages)

## Commands

### Backend (Python)

```bash
# Run the API server (hot-reload enabled)
cd backend && python main.py

# Run tests
cd backend && python -m unittest test_bot.py -v

# Run a single test method
cd backend && python -m unittest test_bot.TestBot.test_full_iteration

# Dont Start Groq proxy (needed for Anthropic-API-compatible LLM calls)
# python groq_proxy.py

# Initialize database tables manually
cd backend && python -c "from database import init_db; init_db()"

# Install backend dependencies
cd backend && pip install -r requirements.txt
# Additional deps not in requirements.txt:
pip install groq alpaca-trade-api langgraph langchain-core
```

### Frontend (React/Vite)

```bash
cd frontend && npm install
cd frontend && npm run dev      # dev server on port 5173
cd frontend && npm run build    # production build
cd frontend && npm run lint     # ESLint
```

### End-to-end startup (three terminals)

```bash
# Terminal 1: LLM proxy
# python groq_proxy.py

# Terminal 2: Backend API
cd backend && python main.py

# Terminal 3: Frontend
cd frontend && npm run dev
```

### Environment

Copy `backend/.env` with these keys (see `backend/config.py` for all options):

- `GROQ_API_KEY` — Groq API key for LLM calls
- `TRADING_SYMBOLS` — comma-separated symbols (default: `AAPL,MSFT,NVDA,BTC-USD`)
- `TRADING_INTERVAL` — minutes between bot loop iterations (default: 5)F
- `RISK_TOLERANCE` — Conservative / Moderate / Aggressive
- `INITIAL_BALANCE` — paper starting balance
- `LIVE_TRADING` / `ALPACA_PAPER` / `GATED_BY_BACKTEST` — safety flags
- `ALPACA_API_KEY` / `ALPACA_API_SECRET` — Alpaca brokerage credentials
- `STOP_LOSS_PCT` / `TAKE_PROFIT_PCT` — fallback fixed percentages
- `MARKET_UNIVERSE` — comma-separated symbols the agent scans for opportunities (default: 16 liquid stocks/ETFs/crypto)
- `AUTONOMOUS_START` — auto-launch the agent when the API boots (default True)
- `AUTO_BOOTSTRAP_BACKTEST` — let the agent run a backtest to satisfy the startup gate (default True)
- `MARKET_SCREENING` — discover symbols market-wide via Yahoo screeners (default True)
- `SCREENER_TYPES` — comma-separated Yahoo screener IDs (default `most_actives,day_gainers,day_losers`)
- `SCREENER_SYMBOLS_PER_TYPE` — symbols per screener (default 25)
- `SCREENER_TTL_MINUTES` — how long screener results are cached (default 15)
- `MAX_SCAN_SYMBOLS` — cap on symbols scored per cycle after merging lists (default 40)
