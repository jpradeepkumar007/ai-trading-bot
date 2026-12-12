<div align="center">

# Aegis Trading Bot

**A self-directed AI trading agent that scans the whole market, reasons in seven steps, and cannot place a trade without deterministic risk approval.**

![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.111-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?style=for-the-badge&logo=react&logoColor=black)
![LangGraph](https://img.shields.io/badge/LangGraph-7%20agents-1C3C3C?style=for-the-badge)
![License](https://img.shields.io/badge/License-MIT-3DA639?style=for-the-badge)
![PRs](https://img.shields.io/badge/PRs-welcome-8B5CF6?style=for-the-badge)

[Quick start](#quick-start) · [Architecture](#architecture) · [The 7-agent pipeline](#the-7-agent-decision-pipeline) · [Safety](#safety-model) · [Configuration](#configuration) · [REST API](#rest-api)

</div>

![Aegis dashboard](docs/dashboard.png)

<p align="center"><em>Live dashboard: equity curve, holdings, AI decision feed, order log, risk guard, and backtest lab. Simulated results shown — not a performance claim.</em></p>

Aegis is an open-source, local-first autonomous trading system. Every cycle it scans a broad market universe plus Yahoo Finance screeners, builds its own watchlist, and routes each candidate through a seven-agent LangGraph pipeline. A deterministic risk manager — not another LLM — has the final say on whether anything executes.

It runs with **zero API keys** in a fully local simulator, supports **Alpaca paper trading** out of the box, and keeps **live trading behind two explicit switches plus a passing backtest**.

> **Paper-first by design.** No broker keys means simulated trades in local SQLite. Live trading requires both `LIVE_TRADING=true` and `ALPACA_PAPER=false`, and is blocked unless a backtest clears the quality gate.

---

## Features

| Capability | What it does |
|---|---|
| **Self-directed watchlist** | Scans `MARKET_UNIVERSE` plus Yahoo's most-active, gainers, and losers screeners, scores up to 40 candidates on momentum, RSI, MACD, volume, and volatility, then trades only the strongest opportunities (up to 10 per cycle) alongside held positions and your core symbols. |
| **7-agent LangGraph pipeline** | Market data → news sentiment → market regime → portfolio → strategy → risk → final decision. Each step reads and writes a shared typed state; the full trace is persisted for inspection. |
| **LLM news reasoning** | Groq-hosted Qwen scores headlines from `-1.0` to `+1.0`. If the LLM is unavailable, Aegis falls back to deterministic RSI/MACD rules instead of failing. |
| **Deterministic risk guard** | Confidence floor, position sizing, exposure cap, position count, daily loss circuit breaker, and per-symbol cooldown — all enforced in plain Python on every decision. |
| **ATR-adaptive exits** | Stop-loss and take-profit widen automatically for volatile assets: `max(2%, 1.5 × ATR%)` and `max(5%, 2.2 × ATR%)`. |
| **Learning loop** | Derives win rate and per-symbol reputation from closed round trips; reputation feeds back into opportunity scoring. |
| **Self-healing scheduler** | Sleep interval adapts to market volatility; consecutive failures trigger exponential backoff capped at one hour. Learning is re-derived from the persisted order history. |
| **Backtest-gated startup** | The bot can run its own historical replay to satisfy the startup gate — but it cannot bypass the gate. Win rate ≥ 45% and max drawdown ≤ 20% to pass. |
| **Broker-ready** | Alpaca paper/live integration with fractional share and crypto time-in-force handling, plus a local simulator for working offline. |
| **Readable dashboard** | React 19 + Vite dashboard with an equity curve, active holdings, live AI decision feed, order log, risk widget, and a backtest lab. Polls the API every five seconds. |
| **Tests included** | 57 offline unit tests covering the bot loop, risk evaluator, agent pipeline, backtests, screener, learning, and safety fallbacks. |

## Architecture

```mermaid
flowchart TD
    UI["React dashboard<br/>Vite + Recharts · :5173"]
    API["FastAPI REST layer<br/>:8000"]
    LOOP["TradingBot loop<br/>adaptive cadence · failure backoff"]

    UI <-->|"poll every 5s"| API
    API --> LOOP

    LOOP --> SCAN["Market scan<br/>universe + Yahoo screeners"]
    SCAN --> RANK["Opportunity scoring<br/>momentum · RSI · MACD · volume · volatility"]
    RANK --> WATCH["Watchlist<br/>core + discoveries + held positions"]
    LEARN["Learning store<br/>win rate · symbol reputation"] --> RANK
    WATCH --> PIPE

    subgraph PIPE["7-agent LangGraph pipeline"]
        direction LR
        M1["1 · Market data"] --> M2["2 · News sentiment"]
        M2 --> M3["3 · Regime"]
        M3 --> M4["4 · Portfolio"]
        M4 --> M5["5 · Strategy"]
        M5 --> M6["6 · Risk manager"]
        M6 --> M7["7 · Final decision"]
    end

    DATA["MarketDataService<br/>yfinance bars + ta indicators"]
    LLM["Groq LLM<br/>headline sentiment"]
    RISK["RiskManager<br/>deterministic veto"]
    BROKER["Alpaca paper/live<br/>or local simulator"]
    DB[("SQLite<br/>portfolio · positions · orders<br/>decisions · logs · agent state")]

    DATA --> M1
    LLM --> M2
    M6 -.->|"delegates to"| RISK
    M7 --> BROKER
    LOOP --> DB
    API --> DB
```

## The 7-agent decision pipeline

The pipeline is a LangGraph `StateGraph`. Every agent reads from and writes to a typed `AgentState`; if LangGraph is not installed, the same sequence runs as a fallback.

| # | Agent | Responsibility |
|---|---|---|
| 1 | **MarketDataAgent** | Records price, RSI, MACD, ATR, volume, and trend from cached yfinance bars. |
| 2 | **NewsSentimentAgent** | Scores recent headlines with an LLM; falls back to rules if the call fails. |
| 3 | **RegimeAgent** | Classifies the tape as trending-up, trending-down, volatile, low-liquidity, or mean-reverting. |
| 4 | **PortfolioAgent** | Snapshots cash, buying power, exposure, and open positions. |
| 5 | **StrategyAgent** | Proposes BUY/SELL/HOLD with quantity, confidence, ATR-based stops, and risk/reward. |
| 6 | **RiskManagerAgent** | Runs the deterministic `RiskManager.evaluate()` — may veto or resize the proposal. |
| 7 | **FinalDecisionAgent** | Emits the validated decision and a complete agent trace. |

Every decision is stored with its trace and exposed at `GET /api/agent-trace/latest`, so you can see exactly why the bot acted — or why it refused to.

## Self-directed operation

Aegis is not a hardcoded watchlist on a timer:

- **Discovery** — pulls symbols from Yahoo's `most_actives`, `day_gainers`, and `day_losers` screeners (configurable), dedupes them, and caches results for 15 minutes by default.
- **Ranking** — batch-downloads bars for up to `MAX_SCAN_SYMBOLS` (default 40) and scores each symbol on momentum, RSI positioning, MACD, volume, and volatility.
- **Selection** — builds a per-cycle watchlist from your core `TRADING_SYMBOLS`, the strongest discoveries above the opportunity threshold, and every held position (so exits are always evaluated).
- **Adaptation** — shortens the cycle when volatility rises and lengthens it when the market is quiet.
- **Learning** — matches SELL orders to the most recent unmatched BUY, computes realized returns, and maintains a per-symbol reputation in `[-1, 1]`.
- **Self-healing** — tracks consecutive failures and doubles the sleep interval, capped at one hour, instead of hot-looping on errors.

## Safety model

This is the part that matters most. The LLM proposes; deterministic code disposes.

| Guard | Default |
|---|---|
| Minimum decision confidence | `0.62` |
| Max single position | `20%` of equity |
| Max total exposure | `85%` of equity |
| Max open positions | `8` |
| Daily loss circuit breaker | `3%` |
| Per-symbol trade cooldown | `15 minutes` |
| Stop-loss | `max(2%, 1.5 × ATR%)` |
| Take-profit | `max(5%, 2.2 × ATR%)` |

Additional invariants:

- **Paper-first.** With no Alpaca keys, orders execute against the local simulator. Dust positions below $1 (or at 6-decimal precision) are ignored so they cannot trip position limits.
- **Two-key live trading.** `LIVE_TRADING=true` is refused unless `ALPACA_PAPER=false` is also set explicitly.
- **Backtest gate.** `GATED_BY_BACKTEST=true` blocks the bot from starting without a passing backtest. `AUTO_BOOTSTRAP_BACKTEST` lets the agent run one itself — it never skips the gate.
- **LLM cannot override risk.** The FinalDecisionAgent can only emit a decision that the RiskManagerAgent approved. Rejected proposals are still logged with their reasoning.
- **Local data.** API keys, trades, and decisions stay in `backend/.env` and `backend/trading_bot.db` on your machine.

## Quick start

### Prerequisites

- Python **3.10+** (3.12 recommended)
- Node **20.19+** or **22.12+** (required by Vite 8)
- Optional: a free [Groq API key](https://console.groq.com/keys) for LLM reasoning
- Optional: an [Alpaca paper account](https://alpaca.markets/) for broker execution

### 1. Clone and install the backend

```bash
git clone https://github.com/jpradeepkumar007/ai-trading-bot.git
cd ai-trading-bot

python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

pip install -r backend/requirements.txt
pip install groq alpaca-trade-api langgraph langchain-core
```

### 2. Configure

```bash
cp backend/.env.example backend/.env
```

Open `backend/.env`. Everything is optional — the bot runs in simulated mode with no keys. Add `GROQ_API_KEY` to enable LLM news sentiment and reasoning; add Alpaca paper keys if you want broker execution.

### 3. Run

Two terminals:

```bash
# Terminal 1 — backend API (http://localhost:8000)
cd backend && python main.py

# Terminal 2 — frontend (http://localhost:5173)
cd frontend && npm install && npm run dev
```

Open **http://localhost:5173**. On first boot, `AUTONOMOUS_START=true` launches the agent, which runs a backtest to satisfy the startup gate — and then begins its own scan/decide/execute cycle if it passes. You can also run backtests manually from the **Backtest Lab** tab.

> **Optional:** `python groq_proxy.py` exposes an Anthropic Messages API–compatible endpoint on `:4000`, translated to Groq through LiteLLM. The backend calls Groq directly and does not need this proxy.

### Trading modes

| Mode | Requirements | Notes |
|---|---|---|
| **Simulated** | None | Trades recorded in local SQLite. Best for first runs and development. |
| **Alpaca Paper** | `ALPACA_API_KEY`, `ALPACA_API_SECRET`, `ALPACA_PAPER=true` | Real broker mechanics against a paper account. |
| **Alpaca Live** | Paper credentials + `ALPACA_PAPER=false` + `LIVE_TRADING=true` | Refused unless both live switches are set. Use at your own risk. |

## Configuration

All configuration lives in `backend/.env` and is read by `backend/config.py`. The most useful variables:

### Core

| Variable | Default | Purpose |
|---|---|---|
| `GROQ_API_KEY` | — | Groq key for LLM sentiment and decisions. Without it, deterministic rules are used. |
| `TRADING_SYMBOLS` | `AAPL,MSFT,NVDA,BTC-USD` | Core symbols that are always evaluated. |
| `TRADING_INTERVAL` | `5` | Base minutes between cycles (the agent adapts this). |
| `RISK_TOLERANCE` | `Moderate` | `Conservative`, `Moderate`, or `Aggressive`. |
| `INITIAL_BALANCE` | `100000` | Starting cash for the local simulator. |

### Autonomous discovery

| Variable | Default | Purpose |
|---|---|---|
| `MARKET_UNIVERSE` | 16 liquid stocks, ETFs, crypto | Symbols the agent may scan beyond your core list. |
| `MARKET_SCREENING` | `true` | Enable Yahoo Finance screeners. |
| `SCREENER_TYPES` | `most_actives,day_gainers,day_losers` | Screeners to query. |
| `SCREENER_SYMBOLS_PER_TYPE` | `25` | Symbols pulled from each screener. |
| `SCREENER_TTL_MINUTES` | `15` | Screener cache lifetime. |
| `MAX_SCAN_SYMBOLS` | `40` | Maximum candidates scored per cycle. |
| `AUTONOMOUS_START` | `true` | Launch the agent when the API boots. |
| `AUTO_BOOTSTRAP_BACKTEST` | `true` | Let the agent run a backtest to satisfy the gate. |

### Safety and broker

| Variable | Default | Purpose |
|---|---|---|
| `GATED_BY_BACKTEST` | `true` | Block trading until a backtest passes (win rate ≥ 45%, drawdown ≤ 20%). |
| `LIVE_TRADING` | `false` | Master live-trading switch. |
| `ALPACA_PAPER` | `true` | Must be `false` for live trading. |
| `ALPACA_API_KEY` / `ALPACA_API_SECRET` | — | Alpaca credentials. Omit for simulated mode. |
| `STOP_LOSS_PCT` / `TAKE_PROFIT_PCT` | `0.02` / `0.05` | Fixed floors; ATR logic may widen them. |

## REST API

The backend exposes the full state of the agent over HTTP:

| Method | Endpoint | Returns |
|---|---|---|
| `GET` | `/api/status` | Bot status and effective configuration. |
| `POST` | `/api/start` / `/api/stop` | Start or stop the trading loop. |
| `GET` | `/api/portfolio` | Cash, holdings, total value, equity history. |
| `GET` | `/api/positions` | Open positions with live marks. |
| `GET` | `/api/orders` | Order history. |
| `GET` | `/api/decisions` | AI decisions with confidence and risk status. |
| `GET` | `/api/agent-trace/latest` | Full trace of the most recent agent run. |
| `GET` | `/api/agent/status` | Watchlist, learning, and health state. |
| `GET` | `/api/risk` | Exposure, drawdown, guard status. |
| `GET` | `/api/logs` | Application log tail. |
| `GET` | `/api/backtests` | Stored backtest runs and verdicts. |
| `POST` | `/api/backtests/run` | Execute a historical replay. |
| `POST` | `/api/settings` | Update runtime configuration. |
| `POST` | `/api/reset` | Wipe simulation state and restart from the initial balance. |

Interactive docs are available at **http://localhost:8000/docs** while the API is running.

## Testing

```bash
cd backend
python -m unittest test_bot.py -v
```

57 tests, all offline and mock-based — no API keys or network access required. Coverage includes the full trading iteration, risk evaluation and pre-checks, agent pipeline and fallbacks, backtest runner, market screener, autonomous agent learning/planning, and safety invariants.

```bash
cd frontend
npm run lint
npm run build
```

## Project layout

```
ai-trading-bot/
├── backend/
│   ├── main.py                 # FastAPI app and REST endpoints
│   ├── bot.py                  # daemon loop: exits → decisions → execution
│   ├── autonomous_agent.py     # scanning, scoring, watchlist, learning, health
│   ├── market_screener.py      # Yahoo screener discovery with TTL cache
│   ├── agent_engine.py         # 7-agent LangGraph pipeline
│   ├── ai_engine.py            # Groq sentiment and decision fallbacks
│   ├── risk_manager.py         # deterministic risk rules and vetoes
│   ├── market_data_service.py  # yfinance bars/news and indicator calculation
│   ├── backtest_runner.py      # historical replay and quality gate
│   ├── alpaca_service.py       # broker integration
│   ├── database.py             # SQLite persistence and migrations
│   ├── schemas.py              # Pydantic models
│   ├── config.py               # environment configuration
│   └── test_bot.py             # 57 offline unit tests
├── frontend/
│   └── src/                    # React dashboard and components
├── docs/
│   └── dashboard.png
├── groq_proxy.py               # optional Anthropic-compatible Groq proxy
└── config.yaml                 # optional LiteLLM routing
```

## Roadmap

- [ ] One-command Docker Compose stack
- [ ] WebSocket/SSE push updates instead of 5-second polling
- [ ] GitHub Actions CI for tests and frontend lint
- [ ] Benchmark returns against SPY with Sharpe/Sortino metrics
- [ ] Pluggable strategy interface and community strategies
- [ ] Optional PostgreSQL backend for multi-instance deployments
- [ ] Additional broker adapters

Have an idea or found a bug? [Open an issue](https://github.com/jpradeepkumar007/ai-trading-bot/issues) — feature requests and honest critiques are both welcome.

## Contributing

Contributions are welcome. To keep the project safe and reviewable:

1. Fork the repo and create a feature branch.
2. Run `cd backend && python -m unittest test_bot.py -v` before opening a PR.
3. Preserve the safety invariants: no change may let the LLM bypass `RiskManager`, and live trading must stay behind explicit opt-ins.
4. For dashboard changes, include a screenshot in the PR.

## Disclaimer

Aegis is **educational and research software**, not financial advice. Trading involves substantial risk, including loss of principal. LLM output can be wrong, stale, or confidently nonsensical; technical indicators are not predictions. Past or simulated performance does not indicate future results. Use paper trading first, never trade money you cannot afford to lose, and review every component before pointing this at a funded account. The authors accept no liability for financial losses or other damages arising from use of this software.

## License

Released under the [MIT License](LICENSE) © 2026 jpradeepkumar007.

---

<div align="center">

**If Aegis is useful to you, a ⭐ helps other builders find it.**

[Star the repo](https://github.com/jpradeepkumar007/ai-trading-bot) · [Report an issue](https://github.com/jpradeepkumar007/ai-trading-bot/issues) · [Fork it](https://github.com/jpradeepkumar007/ai-trading-bot/fork)

</div>
