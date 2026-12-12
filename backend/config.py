import os
from dotenv import load_dotenv

# Load env variables from .env file in backend directory
load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

class Config:
    GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
    
    # AI Trading configurations
    TRADING_SYMBOLS = os.getenv("TRADING_SYMBOLS", "AAPL,MSFT,NVDA,BTC-USD").split(",")
    TRADING_INTERVAL = int(os.getenv("TRADING_INTERVAL", "5"))  # In minutes
    RISK_TOLERANCE = os.getenv("RISK_TOLERANCE", "Moderate")  # Conservative, Moderate, Aggressive
    INITIAL_BALANCE = float(os.getenv("INITIAL_BALANCE", "100000.0"))
    
    # Live vs Paper trading
    LIVE_TRADING = os.getenv("LIVE_TRADING", "False").lower() in ("true", "1", "yes")
    
    # Alpaca credentials (optional, for real brokerage paper/live trading)
    ALPACA_API_KEY = os.getenv("ALPACA_API_KEY", "")
    ALPACA_API_SECRET = os.getenv("ALPACA_API_SECRET", "")
    ALPACA_PAPER = os.getenv("ALPACA_PAPER", "True").lower() in ("true", "1", "yes")
    
    # Risk controls
    STOP_LOSS_PCT = float(os.getenv("STOP_LOSS_PCT", "0.02"))  # 2% stop loss
    TAKE_PROFIT_PCT = float(os.getenv("TAKE_PROFIT_PCT", "0.05"))  # 5% take profit
    
    # Safety rules
    GATED_BY_BACKTEST = os.getenv("GATED_BY_BACKTEST", "True").lower() in ("true", "1", "yes")

    # Autonomous agent
    # Universe the agent scans autonomously for opportunities. The user-configured
    # TRADING_SYMBOLS are always traded; discoveries from this universe are added
    # when their opportunity score passes the agent's threshold.
    MARKET_UNIVERSE = [
        s.strip().upper() for s in os.getenv(
            "MARKET_UNIVERSE",
            "AAPL,MSFT,NVDA,AMZN,GOOGL,META,TSLA,AMD,AVGO,JPM,SPY,QQQ,IWM,GLD,BTC-USD,ETH-USD",
        ).split(",") if s.strip()
    ]
    AUTONOMOUS_START = os.getenv("AUTONOMOUS_START", "True").lower() in ("true", "1", "yes")
    AUTO_BOOTSTRAP_BACKTEST = os.getenv("AUTO_BOOTSTRAP_BACKTEST", "True").lower() in ("true", "1", "yes")

    # Market-wide screening: pull most-active / top-mover symbols from Yahoo so
    # the agent discovers opportunities beyond MARKET_UNIVERSE.
    MARKET_SCREENING = os.getenv("MARKET_SCREENING", "True").lower() in ("true", "1", "yes")
    SCREENER_TYPES = [
        s.strip() for s in os.getenv(
            "SCREENER_TYPES", "most_actives,day_gainers,day_losers",
        ).split(",") if s.strip()
    ]
    SCREENER_SYMBOLS_PER_TYPE = int(os.getenv("SCREENER_SYMBOLS_PER_TYPE", "25"))
    SCREENER_TTL_MINUTES = int(os.getenv("SCREENER_TTL_MINUTES", "15"))
    MAX_SCAN_SYMBOLS = int(os.getenv("MAX_SCAN_SYMBOLS", "40"))

    # Database
    DB_PATH = os.path.join(os.path.dirname(__file__), "trading_bot.db")
    
    # Active engine flag
    BOT_ACTIVE = False

    @classmethod
    def get_dict(cls):
        return {
            "trading_symbols": cls.TRADING_SYMBOLS,
            "trading_interval": cls.TRADING_INTERVAL,
            "risk_tolerance": cls.RISK_TOLERANCE,
            "initial_balance": cls.INITIAL_BALANCE,
            "live_trading": cls.LIVE_TRADING,
            "stop_loss_pct": cls.STOP_LOSS_PCT,
            "take_profit_pct": cls.TAKE_PROFIT_PCT,
            "bot_active": cls.BOT_ACTIVE,
            "has_groq_key": bool(cls.GROQ_API_KEY),
            "has_alpaca_keys": bool(cls.ALPACA_API_KEY and cls.ALPACA_API_SECRET),
            "alpaca_paper": cls.ALPACA_PAPER,
            "gated_by_backtest": cls.GATED_BY_BACKTEST,
            "market_universe": cls.MARKET_UNIVERSE,
            "autonomous_start": cls.AUTONOMOUS_START,
            "auto_bootstrap_backtest": cls.AUTO_BOOTSTRAP_BACKTEST,
            "market_screening": cls.MARKET_SCREENING,
            "screener_types": cls.SCREENER_TYPES,
            "screener_symbols_per_type": cls.SCREENER_SYMBOLS_PER_TYPE,
            "max_scan_symbols": cls.MAX_SCAN_SYMBOLS,
        }
