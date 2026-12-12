from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


DecisionAction = Literal["BUY", "SELL", "HOLD"]


class MarketFeatures(BaseModel):
    symbol: str
    price: float = 0.0
    rsi: float = 50.0
    rsi_trend: str = "flat"
    macd: float = 0.0
    macd_signal: float = 0.0
    sma_20: float = 0.0
    ema_50: float = 0.0
    high_24h: float = 0.0
    low_24h: float = 0.0
    atr: float = 0.0
    volume: float = 0.0
    avg_volume: float = 0.0
    daily_trend: str = "UNKNOWN"
    data_source: str = "yfinance"


class SentimentSnapshot(BaseModel):
    sentiment_score: float = 0.0
    summary: str = "No recent news headlines available."
    headlines: list[str] = Field(default_factory=list)
    source: str = "yfinance"


class PortfolioSnapshot(BaseModel):
    cash: float = 0.0
    buying_power: float = 0.0
    total_value: float = 0.0
    holdings_value: float = 0.0
    daily_change: float = 0.0
    open_positions: int = 0
    source: str = "local"


class PositionSnapshot(BaseModel):
    symbol: str
    shares: float = 0.0
    average_cost: float = 0.0
    current_price: float = 0.0
    market_value: float = 0.0


class AgentDecision(BaseModel):
    symbol: str
    decision: DecisionAction = "HOLD"
    quantity: float = 0.0
    confidence: float = 0.0
    entry_price: float = 0.0
    stop_loss: float = 0.0
    take_profit: float = 0.0
    risk_reward: float = 0.0
    time_horizon: str = "intraday"
    agents_used: list[str] = Field(default_factory=list)
    rationale: str = ""
    veto_reason: Optional[str] = None
    risk_status: str = "PENDING"

    def legacy_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "quantity": self.quantity,
            "confidence": self.confidence,
            "stop_loss": self.stop_loss,
            "take_profit": self.take_profit,
            "reasoning": self.rationale if not self.veto_reason else f"{self.rationale} Veto: {self.veto_reason}",
            "entry_price": self.entry_price,
            "risk_reward": self.risk_reward,
            "time_horizon": self.time_horizon,
            "agents_used": self.agents_used,
            "veto_reason": self.veto_reason,
            "risk_status": self.risk_status,
        }


class AgentTrace(BaseModel):
    symbol: str
    generated_at: str = Field(default_factory=lambda: datetime.now().isoformat())
    workflow: str = "langgraph-compatible"
    stages: list[dict[str, Any]] = Field(default_factory=list)
    market: dict[str, Any] = Field(default_factory=dict)
    sentiment: dict[str, Any] = Field(default_factory=dict)
    portfolio: dict[str, Any] = Field(default_factory=dict)
    position: dict[str, Any] = Field(default_factory=dict)
    regime: dict[str, Any] = Field(default_factory=dict)
    risk: dict[str, Any] = Field(default_factory=dict)
    decision: dict[str, Any] = Field(default_factory=dict)


class RiskVerdict(BaseModel):
    approved: bool = False
    adjusted_quantity: float = 0.0
    status: str = "REJECTED"
    reason: Optional[str] = None
    checks: dict[str, Any] = Field(default_factory=dict)


class BacktestRun(BaseModel):
    id: Optional[int] = None
    timestamp: str = Field(default_factory=lambda: datetime.now().isoformat())
    symbols: list[str]
    period: str
    trades: int = 0
    wins: int = 0
    losses: int = 0
    win_rate: float = 0.0
    total_return_pct: float = 0.0
    max_drawdown_pct: float = 0.0
    average_trade_return_pct: float = 0.0
    rejected_trades: int = 0
    sharpe_ratio: float = 0.0
    summary: str = ""
