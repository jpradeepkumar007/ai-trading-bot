import logging
from typing import Any, TypedDict

from config import Config
from risk_manager import RiskManager
from schemas import (
    AgentDecision,
    AgentTrace,
    MarketFeatures,
    PortfolioSnapshot,
    PositionSnapshot,
    SentimentSnapshot,
)

try:
    from langgraph.graph import END, StateGraph
    HAS_LANGGRAPH = True
except ImportError:
    END = None
    StateGraph = None
    HAS_LANGGRAPH = False

logger = logging.getLogger("trading_bot.agent_engine")


class AgentState(TypedDict, total=False):
    symbol: str
    market: MarketFeatures
    sentiment: SentimentSnapshot
    portfolio: PortfolioSnapshot
    position: PositionSnapshot
    recent_orders: list[dict]
    regime: dict[str, Any]
    proposed_decision: AgentDecision
    final_decision: AgentDecision
    trace: AgentTrace


class AgentTradingEngine:
    _compiled_graph = None

    @classmethod
    def decide(
        cls,
        symbol: str,
        market: dict | MarketFeatures,
        sentiment: dict | SentimentSnapshot,
        portfolio: dict,
        position: dict,
        recent_orders: list[dict] | None = None,
    ) -> tuple[dict, dict]:
        if isinstance(market, MarketFeatures):
            market_features = market
        else:
            market_data = {k: v for k, v in market.items() if k != "symbol"}
            market_features = MarketFeatures(symbol=symbol, **market_data)

        state: AgentState = {
            "symbol": symbol,
            "market": market_features,
            "sentiment": sentiment if isinstance(sentiment, SentimentSnapshot) else SentimentSnapshot(**sentiment),
            "portfolio": cls._portfolio_snapshot(portfolio),
            "position": cls._position_snapshot(symbol, position, market_features),
            "recent_orders": recent_orders or [],
            "trace": AgentTrace(symbol=symbol, workflow="langgraph" if HAS_LANGGRAPH else "local-agent-sequence"),
        }

        if HAS_LANGGRAPH:
            result = cls._graph().invoke(state)
        else:
            result = cls._run_local(state)

        decision = result["final_decision"]
        trace = result["trace"]
        trace.decision = decision.model_dump()
        return decision.legacy_dict(), trace.model_dump()

    @classmethod
    def _graph(cls):
        if cls._compiled_graph is None:
            graph = StateGraph(AgentState)
            graph.add_node("market_data_agent", cls._market_data_agent)
            graph.add_node("news_sentiment_agent", cls._news_sentiment_agent)
            graph.add_node("regime_agent", cls._regime_agent)
            graph.add_node("portfolio_agent", cls._portfolio_agent)
            graph.add_node("strategy_agent", cls._strategy_agent)
            graph.add_node("risk_manager_agent", cls._risk_manager_agent)
            graph.add_node("final_decision_agent", cls._final_decision_agent)
            graph.set_entry_point("market_data_agent")
            graph.add_edge("market_data_agent", "news_sentiment_agent")
            graph.add_edge("news_sentiment_agent", "regime_agent")
            graph.add_edge("regime_agent", "portfolio_agent")
            graph.add_edge("portfolio_agent", "strategy_agent")
            graph.add_edge("strategy_agent", "risk_manager_agent")
            graph.add_edge("risk_manager_agent", "final_decision_agent")
            graph.add_edge("final_decision_agent", END)
            cls._compiled_graph = graph.compile()
        return cls._compiled_graph

    @classmethod
    def _run_local(cls, state: AgentState) -> AgentState:
        for node in (
            cls._market_data_agent,
            cls._news_sentiment_agent,
            cls._regime_agent,
            cls._portfolio_agent,
            cls._strategy_agent,
            cls._risk_manager_agent,
            cls._final_decision_agent,
        ):
            state = node(state)
        return state

    @staticmethod
    def _market_data_agent(state: AgentState) -> AgentState:
        market = state["market"]
        state["trace"].market = market.model_dump()
        state["trace"].stages.append({
            "agent": "MarketDataAgent",
            "status": "OK" if market.price > 0 else "WARN",
            "summary": f"{market.symbol} price={market.price:.2f}, RSI={market.rsi:.1f}, ATR={market.atr:.2f}",
        })
        return state

    @staticmethod
    def _news_sentiment_agent(state: AgentState) -> AgentState:
        sentiment = state["sentiment"]
        state["trace"].sentiment = sentiment.model_dump()
        state["trace"].stages.append({
            "agent": "NewsSentimentAgent",
            "status": "OK",
            "summary": f"sentiment={sentiment.sentiment_score:+.2f}; {sentiment.summary[:140]}",
        })
        return state

    @staticmethod
    def _regime_agent(state: AgentState) -> AgentState:
        market = state["market"]
        atr_pct = market.atr / market.price if market.price > 0 else 0.0
        volume_ratio = market.volume / market.avg_volume if market.avg_volume > 0 else 1.0
        if atr_pct > 0.045:
            label = "volatile"
        elif volume_ratio < 0.35:
            label = "low-liquidity"
        elif market.daily_trend == "BULLISH" and market.macd >= market.macd_signal:
            label = "trending-up"
        elif market.daily_trend == "BEARISH" and market.macd < market.macd_signal:
            label = "trending-down"
        else:
            label = "mean-reverting"

        regime = {"label": label, "atr_pct": atr_pct, "volume_ratio": volume_ratio}
        state["regime"] = regime
        state["trace"].regime = regime
        state["trace"].stages.append({
            "agent": "RegimeAgent",
            "status": "OK",
            "summary": f"{label}; ATR={atr_pct:.2%}; volume={volume_ratio:.2f}x",
        })
        return state

    @staticmethod
    def _portfolio_agent(state: AgentState) -> AgentState:
        portfolio = state["portfolio"]
        position = state["position"]
        state["trace"].portfolio = portfolio.model_dump()
        state["trace"].position = position.model_dump()
        state["trace"].stages.append({
            "agent": "PortfolioAgent",
            "status": "OK",
            "summary": f"buying_power={portfolio.buying_power:.2f}, equity={portfolio.total_value:.2f}, shares={position.shares:.4f}",
        })
        return state

    @staticmethod
    def _strategy_agent(state: AgentState) -> AgentState:
        market = state["market"]
        sentiment = state["sentiment"]
        position = state["position"]
        portfolio = state["portfolio"]
        regime = state["regime"]

        decision = "HOLD"
        confidence = 0.52
        rationale = "No high-quality setup detected."
        quantity = 0.0

        if market.price <= 0:
            rationale = "Invalid market price."
        elif position.shares > 0 and position.average_cost > 0:
            pnl_pct = (market.price - position.average_cost) / position.average_cost
            if pnl_pct <= -Config.STOP_LOSS_PCT:
                decision, confidence, quantity = "SELL", 0.95, position.shares
                rationale = f"Stop-loss condition hit at {pnl_pct:.2%}."
            elif pnl_pct >= Config.TAKE_PROFIT_PCT:
                decision, confidence, quantity = "SELL", 0.90, position.shares
                rationale = f"Take-profit condition hit at {pnl_pct:.2%}."

        if decision == "HOLD" and market.price > 0:
            bullish_ta = market.rsi < 38 or (market.rsi < 48 and market.macd > market.macd_signal)
            bearish_ta = market.rsi > 68 or (market.rsi > 55 and market.macd < market.macd_signal)
            if bullish_ta and sentiment.sentiment_score >= -0.35 and regime["label"] != "low-liquidity":
                decision = "BUY"
                confidence = 0.66
                if market.daily_trend == "BULLISH":
                    confidence += 0.08
                if sentiment.sentiment_score > 0.25:
                    confidence += 0.06
                if regime["label"] == "volatile":
                    confidence -= 0.08
                risk_budget = min(portfolio.buying_power or portfolio.cash, portfolio.total_value * 0.10)
                quantity = round(max(0.0, risk_budget) / market.price, 4)
                rationale = f"Bullish setup: RSI={market.rsi:.1f}, MACD alignment, trend={market.daily_trend}, sentiment={sentiment.sentiment_score:+.2f}."
            elif bearish_ta and position.shares > 0:
                decision = "SELL"
                confidence = 0.70
                quantity = position.shares
                rationale = f"Bearish exit setup: RSI={market.rsi:.1f}, MACD below signal."

        stop_distance = max(market.atr * 1.5, market.price * Config.STOP_LOSS_PCT) if market.price > 0 else 0.0
        take_distance = max(market.atr * 2.2, market.price * Config.TAKE_PROFIT_PCT) if market.price > 0 else 0.0
        stop_loss = round(market.price - stop_distance, 2) if decision == "BUY" else 0.0
        take_profit = round(market.price + take_distance, 2) if decision == "BUY" else 0.0
        risk_reward = round(take_distance / stop_distance, 2) if stop_distance > 0 else 0.0

        proposed = AgentDecision(
            symbol=state["symbol"],
            decision=decision,
            quantity=quantity,
            confidence=min(confidence, 0.95),
            entry_price=market.price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            risk_reward=risk_reward,
            agents_used=["MarketDataAgent", "NewsSentimentAgent", "RegimeAgent", "PortfolioAgent", "StrategyAgent"],
            rationale=rationale,
            risk_status="PENDING",
        )
        state["proposed_decision"] = proposed
        state["trace"].stages.append({
            "agent": "StrategyAgent",
            "status": "OK",
            "summary": f"{proposed.decision} qty={proposed.quantity:.4f}, confidence={proposed.confidence:.2f}",
        })
        return state

    @staticmethod
    def _risk_manager_agent(state: AgentState) -> AgentState:
        decision = state["proposed_decision"]
        verdict = RiskManager.evaluate(
            decision,
            state["market"],
            state["portfolio"],
            state["position"],
            state.get("recent_orders", []),
        )
        if verdict.status == "REJECTED":
            decision.decision = "HOLD"
            decision.quantity = 0.0
            decision.veto_reason = verdict.reason
        else:
            decision.quantity = verdict.adjusted_quantity
            decision.veto_reason = verdict.reason
        decision.risk_status = verdict.status
        decision.agents_used.append("RiskManagerAgent")
        state["proposed_decision"] = decision
        state["trace"].risk = verdict.model_dump()
        state["trace"].stages.append({
            "agent": "RiskManagerAgent",
            "status": verdict.status,
            "summary": verdict.reason or f"approved qty={verdict.adjusted_quantity:.4f}",
        })
        return state

    @staticmethod
    def _final_decision_agent(state: AgentState) -> AgentState:
        decision = state["proposed_decision"]
        decision.agents_used.append("FinalDecisionAgent")
        state["final_decision"] = decision
        state["trace"].stages.append({
            "agent": "FinalDecisionAgent",
            "status": "OK",
            "summary": f"final={decision.decision}, qty={decision.quantity:.4f}, risk={decision.risk_status}",
        })
        return state

    @staticmethod
    def _portfolio_snapshot(portfolio: dict) -> PortfolioSnapshot:
        return PortfolioSnapshot(
            cash=float(portfolio.get("cash", 0.0) or 0.0),
            buying_power=float(portfolio.get("buying_power", portfolio.get("cash", 0.0)) or 0.0),
            total_value=float(portfolio.get("total_value", 0.0) or 0.0),
            holdings_value=float(portfolio.get("holdings_value", 0.0) or 0.0),
            daily_change=float(portfolio.get("daily_change", 0.0) or 0.0),
            open_positions=int(portfolio.get("open_positions", 0) or 0),
            source=str(portfolio.get("source", "local")),
        )

    @staticmethod
    def _position_snapshot(symbol: str, position: dict, market: dict | MarketFeatures) -> PositionSnapshot:
        price = market.price if isinstance(market, MarketFeatures) else float(market.get("price", 0.0) or 0.0)
        shares = float(position.get("shares", 0.0) or 0.0)
        avg_cost = float(position.get("average_cost", 0.0) or 0.0)
        current_price = float(position.get("current_price", price) or price)
        return PositionSnapshot(
            symbol=symbol,
            shares=shares,
            average_cost=avg_cost,
            current_price=current_price,
            market_value=float(position.get("market_value", shares * current_price) or 0.0),
        )
