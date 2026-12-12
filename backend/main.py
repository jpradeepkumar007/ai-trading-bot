import os
import threading
from contextlib import asynccontextmanager

import yfinance as yf
from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from typing import List, Optional

from config import Config
from bot import TradingBot
import alpaca_service
import database as db
from autonomous_agent import autonomous_agent
from backtest_runner import BacktestRunner
from risk_manager import RiskManager
from ai_engine import AIEngine

# Initialize database tables on startup
db.init_db()


@asynccontextmanager
async def lifespan(app: FastAPI):
    # The agent launches itself (safety gates intact) unless disabled.
    if Config.AUTONOMOUS_START and not TradingBot.is_running():
        threading.Thread(target=TradingBot.autostart, daemon=True).start()
    yield


app = FastAPI(title="Autonomous AI Trading Bot API", lifespan=lifespan)

# Configure CORS so React (running on a different port) can talk to us
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # For local development, allow all origins
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Pydantic Schemas
class SettingsUpdate(BaseModel):
    groq_api_key: Optional[str] = None
    trading_symbols: List[str] = Field(default=["AAPL", "MSFT", "NVDA", "BTC-USD"])
    trading_interval: int = Field(default=5, ge=1, le=60)
    risk_tolerance: str = Field(default="Moderate")
    initial_balance: float = Field(default=100000.0, ge=100.0)
    live_trading: bool = Field(default=False)
    alpaca_api_key: Optional[str] = None
    alpaca_api_secret: Optional[str] = None
    stop_loss_pct: float = Field(default=0.02, ge=0.005, le=0.2)
    take_profit_pct: float = Field(default=0.05, ge=0.01, le=1.0)
    gated_by_backtest: Optional[bool] = Field(default=True)
    market_universe: Optional[List[str]] = None
    autonomous_start: Optional[bool] = None
    auto_bootstrap_backtest: Optional[bool] = None
    market_screening: Optional[bool] = None
    screener_types: Optional[List[str]] = None
    screener_symbols_per_type: Optional[int] = Field(default=None, ge=1, le=100)
    max_scan_symbols: Optional[int] = Field(default=None, ge=5, le=200)

# Routes
@app.get("/api/status")
def get_status():
    return {
        "status": "RUNNING" if TradingBot.is_running() else "STOPPED",
        "config": Config.get_dict()
    }

@app.post("/api/start")
def start_bot():
    success, reason = TradingBot.start()
    if not success:
        raise HTTPException(status_code=400, detail=reason or "Bot failed to start.")
    return {"message": "Bot started successfully."}

@app.post("/api/stop")
def stop_bot():
    success = TradingBot.stop()
    if not success:
        return {"message": "Bot is not running or failed to stop."}
    return {"message": "Bot stopped successfully."}

@app.get("/api/portfolio")
def get_portfolio():
    if alpaca_service.is_configured():
        try:
            return alpaca_service.get_account_snapshot(include_history=True)
        except Exception as e:
            db.add_log("ERROR", f"Failed to retrieve Alpaca account values: {str(e)}")
            raise HTTPException(status_code=502, detail=f"Failed to retrieve Alpaca account values: {str(e)}")
    return db.get_portfolio()

@app.get("/api/positions")
def get_positions():
    if alpaca_service.is_configured():
        try:
            positions = alpaca_service.list_positions()
            return positions if positions is not None else []
        except Exception as e:
            db.add_log("ERROR", f"Failed to retrieve Alpaca positions: {str(e)}")
            raise HTTPException(status_code=502, detail=f"Failed to retrieve Alpaca positions: {str(e)}")

    positions = db.get_positions()
    result = []
    for pos in positions:
        symbol = pos["symbol"]
        shares = pos["shares"]
        avg_cost = pos["average_cost"]
        try:
            ticker = yf.Ticker(symbol)
            history = ticker.history(period="1d")
            current_price = float(history["Close"].iloc[-1]) if not history.empty else avg_cost
        except Exception:
            current_price = avg_cost
        
        market_value = shares * current_price
        pnl = market_value - (shares * avg_cost)
        pnl_pct = ((current_price - avg_cost) / avg_cost) * 100 if avg_cost > 0 else 0.0
        
        result.append({
            "symbol": symbol,
            "shares": shares,
            "average_cost": avg_cost,
            "current_price": round(current_price, 2),
            "market_value": round(market_value, 2),
            "pnl": round(pnl, 2),
            "pnl_pct": round(pnl_pct, 2)
        })
    return result

@app.get("/api/orders")
def get_orders():
    if alpaca_service.is_configured():
        try:
            orders = alpaca_service.list_orders(limit=50)
            return orders if orders is not None else []
        except Exception as e:
            db.add_log("ERROR", f"Failed to retrieve Alpaca orders: {str(e)}")
            raise HTTPException(status_code=502, detail=f"Failed to retrieve Alpaca orders: {str(e)}")
    return db.get_orders(limit=50)

@app.get("/api/decisions")
def get_decisions():
    return db.get_decisions(limit=50)

@app.get("/api/agent-trace/latest")
def get_latest_agent_trace():
    """Return the latest agent decision trace showing full agent pipeline stages."""
    trace = AIEngine._last_agent_trace
    if trace is None:
        return {"symbol": None, "workflow": None, "stages": [], "decision": None}
    return trace

@app.get("/api/agent/status")
def get_agent_status():
    """Autonomous agent state: watchlist, scan, learning, health, cadence."""
    status = autonomous_agent.status()
    status["running"] = TradingBot.is_running()
    return status

@app.get("/api/logs")
def get_logs():
    return db.get_logs(limit=100)

@app.get("/api/risk")
def get_risk_status():
    portfolio = get_portfolio()
    positions = get_positions()
    orders = get_orders()
    return RiskManager.snapshot(portfolio, positions, orders[:20])

@app.get("/api/backtests")
def get_backtests():
    return db.get_backtest_runs(limit=10)

@app.post("/api/backtests/run")
def run_backtest():
    try:
        return BacktestRunner.run(Config.TRADING_SYMBOLS, period="3mo", interval="1d", initial_cash=Config.INITIAL_BALANCE)
    except Exception as e:
        db.add_log("ERROR", f"Backtest failed: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Backtest failed: {str(e)}")

@app.post("/api/settings")
def update_settings(settings: SettingsUpdate):
    try:
        # Update config runtime values
        if settings.groq_api_key is not None:
            Config.GROQ_API_KEY = settings.groq_api_key
        
        Config.TRADING_SYMBOLS = settings.trading_symbols
        Config.TRADING_INTERVAL = settings.trading_interval
        Config.RISK_TOLERANCE = settings.risk_tolerance
        Config.INITIAL_BALANCE = settings.initial_balance
        Config.LIVE_TRADING = settings.live_trading
        
        if settings.alpaca_api_key is not None:
            Config.ALPACA_API_KEY = settings.alpaca_api_key
        if settings.alpaca_api_secret is not None:
            Config.ALPACA_API_SECRET = settings.alpaca_api_secret
        alpaca_service.reset_client()
            
        Config.STOP_LOSS_PCT = settings.stop_loss_pct
        Config.TAKE_PROFIT_PCT = settings.take_profit_pct
        if settings.gated_by_backtest is not None:
            Config.GATED_BY_BACKTEST = settings.gated_by_backtest
        if settings.market_universe is not None:
            Config.MARKET_UNIVERSE = [s.strip().upper() for s in settings.market_universe if s.strip()]
        if settings.autonomous_start is not None:
            Config.AUTONOMOUS_START = settings.autonomous_start
        if settings.auto_bootstrap_backtest is not None:
            Config.AUTO_BOOTSTRAP_BACKTEST = settings.auto_bootstrap_backtest
        if settings.market_screening is not None:
            Config.MARKET_SCREENING = settings.market_screening
        if settings.screener_types is not None:
            Config.SCREENER_TYPES = [s.strip() for s in settings.screener_types if s.strip()]
        if settings.screener_symbols_per_type is not None:
            Config.SCREENER_SYMBOLS_PER_TYPE = settings.screener_symbols_per_type
        if settings.max_scan_symbols is not None:
            Config.MAX_SCAN_SYMBOLS = settings.max_scan_symbols

        # Save to .env file in backend/
        env_path = os.path.join(os.path.dirname(__file__), ".env")
        with open(env_path, "w") as f:
            f.write(f"GROQ_API_KEY={Config.GROQ_API_KEY}\n")
            f.write(f"TRADING_SYMBOLS={','.join(Config.TRADING_SYMBOLS)}\n")
            f.write(f"TRADING_INTERVAL={Config.TRADING_INTERVAL}\n")
            f.write(f"RISK_TOLERANCE={Config.RISK_TOLERANCE}\n")
            f.write(f"INITIAL_BALANCE={Config.INITIAL_BALANCE}\n")
            f.write(f"LIVE_TRADING={str(Config.LIVE_TRADING).upper()}\n")
            f.write(f"ALPACA_API_KEY={Config.ALPACA_API_KEY}\n")
            f.write(f"ALPACA_API_SECRET={Config.ALPACA_API_SECRET}\n")
            f.write(f"STOP_LOSS_PCT={Config.STOP_LOSS_PCT}\n")
            f.write(f"TAKE_PROFIT_PCT={Config.TAKE_PROFIT_PCT}\n")
            f.write(f"GATED_BY_BACKTEST={str(Config.GATED_BY_BACKTEST).upper()}\n")
            f.write(f"MARKET_UNIVERSE={','.join(Config.MARKET_UNIVERSE)}\n")
            f.write(f"AUTONOMOUS_START={str(Config.AUTONOMOUS_START).upper()}\n")
            f.write(f"AUTO_BOOTSTRAP_BACKTEST={str(Config.AUTO_BOOTSTRAP_BACKTEST).upper()}\n")
            f.write(f"MARKET_SCREENING={str(Config.MARKET_SCREENING).upper()}\n")
            f.write(f"SCREENER_TYPES={','.join(Config.SCREENER_TYPES)}\n")
            f.write(f"SCREENER_SYMBOLS_PER_TYPE={Config.SCREENER_SYMBOLS_PER_TYPE}\n")
            f.write(f"SCREENER_TTL_MINUTES={Config.SCREENER_TTL_MINUTES}\n")
            f.write(f"MAX_SCAN_SYMBOLS={Config.MAX_SCAN_SYMBOLS}\n")
            
        db.add_log("INFO", "Configuration settings updated and saved to .env")
        return {"message": "Settings updated successfully", "config": Config.get_dict()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to update settings: {str(e)}")

@app.post("/api/reset")
def reset_simulation():
    try:
        was_running = TradingBot.is_running()
        if was_running:
            TradingBot.stop()
            
        db.reset_simulation(Config.INITIAL_BALANCE)
        
        if was_running:
            TradingBot.start()
            
        return {"message": "Simulation reset completed. All records wiped."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to reset simulation: {str(e)}")

if __name__ == "__main__":
    import uvicorn

    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8000"))
    reload_enabled = os.getenv("UVICORN_RELOAD", "").lower() in ("1", "true", "yes")

    # Start web server on port 8000
    uvicorn.run("main:app", host=host, port=port, reload=reload_enabled)
