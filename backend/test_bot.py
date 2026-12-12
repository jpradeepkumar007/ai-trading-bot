import logging
import os
import unittest
from datetime import datetime
import pandas as pd
import numpy as np
from unittest.mock import patch, MagicMock

# Change directory to backend to ensure config and database load correctly
import sys
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from config import Config
# Force use a temporary test DB
Config.DB_PATH = os.path.join(os.path.dirname(__file__), "test_trading_bot.db")
Config.TRADING_SYMBOLS = ["AAPL"] # Limit to AAPL for testing speed

import database as db
from ai_engine import AIEngine
import alpaca_service
from bot import TradingBot
import market_data_service as market_data_module
from market_data_service import (
    MarketDataService, YFinanceProvider, _parse_rss_entries, market_data_service,
)
from market_screener import MarketScreener
from risk_manager import RiskManager
from agent_engine import AgentTradingEngine
from backtest_runner import BacktestRunner
from autonomous_agent import AutonomousTradingAgent
from schemas import (
    MarketFeatures, SentimentSnapshot, PortfolioSnapshot,
    PositionSnapshot, AgentDecision
)

class TestTradingBot(unittest.TestCase):
    
    @classmethod
    def setUpClass(cls):
        # Clean up existing test DB if any
        if os.path.exists(Config.DB_PATH):
            os.remove(Config.DB_PATH)
        db.init_db()
        Config.ALPACA_API_KEY = ""
        Config.ALPACA_API_SECRET = ""
        Config.LIVE_TRADING = False
        # Keep the autonomous scan isolated to AAPL for deterministic tests
        cls._original_universe = Config.MARKET_UNIVERSE
        cls._original_screening = Config.MARKET_SCREENING
        Config.MARKET_UNIVERSE = ["AAPL"]
        Config.MARKET_SCREENING = False
        alpaca_service.reset_client()
        
        # Setup mock for yfinance Ticker
        # Generate 50 intervals of price data
        dates = pd.date_range(end=pd.Timestamp.now(), periods=50, freq='5min')
        mock_data = {
            'Open': np.linspace(175, 180, 50),
            'High': np.linspace(176, 181, 50),
            'Low': np.linspace(174, 179, 50),
            'Close': np.linspace(175, 180, 50),
            'Volume': [10000] * 50
        }
        cls.df = pd.DataFrame(mock_data, index=dates)
        
        cls.mock_ticker = MagicMock()
        cls.mock_ticker.history.return_value = cls.df
        cls.mock_ticker.news = [
            {"title": "AAPL surges to record high after earnings beat", "publisher": "Reuters"},
            {"title": "Apple plans major AI upgrades in iOS 18", "publisher": "Bloomberg"}
        ]
        
        # Start patcher
        cls.ticker_patcher = patch('yfinance.Ticker', return_value=cls.mock_ticker)
        cls.ticker_patcher.start()
        
    @classmethod
    def tearDownClass(cls):
        # Stop patcher
        cls.ticker_patcher.stop()
        Config.MARKET_UNIVERSE = cls._original_universe
        Config.MARKET_SCREENING = cls._original_screening
        # Clean up database after tests
        if os.path.exists(Config.DB_PATH):
            os.remove(Config.DB_PATH)

    def setUp(self):
        # Reset the simulation before each test to ensure test isolation
        db.reset_simulation()

    def test_database_initialization(self):
        """Test that database tables are initialized and seeded correctly."""
        portfolio = db.get_portfolio()
        self.assertEqual(portfolio["cash"], Config.INITIAL_BALANCE)
        self.assertEqual(portfolio["holdings_value"], 0.0)
        self.assertEqual(portfolio["total_value"], Config.INITIAL_BALANCE)
        
    def test_ai_news_sentiment_fallback(self):
        """Test news sentiment analysis fallback when Gemini API key is missing."""
        original_key = Config.GROQ_API_KEY
        Config.GROQ_API_KEY = ""
        AIEngine._client = None
        
        headlines = [
            "AAPL shares surge after strong earnings beat",
            "Apple reports record profit growth in Q2",
            "Investors bullish on new AI products from Apple"
        ]
        
        result = AIEngine.analyze_news_sentiment("AAPL", headlines)
        self.assertIn("sentiment_score", result)
        self.assertGreater(result["sentiment_score"], 0.0) # Sentiment should be positive
        
        Config.GROQ_API_KEY = original_key
        AIEngine.setup()

    def test_ai_decision_engine_fallback(self):
        """Test AI decision engine fallback logic."""
        original_key = Config.GROQ_API_KEY
        Config.GROQ_API_KEY = ""
        AIEngine._client = None
        
        tech_data = {
            "price": 180.00,
            "rsi": 25.0, # Low RSI = Oversold (Buy Signal)
            "macd": 0.05,
            "macd_signal": 0.01,
            "sma_20": 182.00,
            "high_24h": 185.00,
            "low_24h": 178.00
        }
        
        sentiment_data = {
            "sentiment_score": 0.8,
            "summary": "Bullish news trend."
        }
        
        portfolio = {
            "cash": 10000.0,
            "total_value": 10000.0
        }
        
        position = {
            "shares": 0.0,
            "average_cost": 0.0
        }
        
        decision = AIEngine.get_trading_decision("AAPL", tech_data, sentiment_data, portfolio, position)
        self.assertEqual(decision["decision"], "BUY")
        self.assertGreater(decision["quantity"], 0.0)
        self.assertEqual(decision["stop_loss"], round(180.00 * (1 - Config.STOP_LOSS_PCT), 2))
        
        Config.GROQ_API_KEY = original_key
        AIEngine.setup()

    def test_order_time_in_force_for_fractional_equities(self):
        """Alpaca requires DAY TIF for fractional equity orders, GTC otherwise."""
        self.assertEqual(TradingBot._order_time_in_force("AAPL", 10), "gtc")
        self.assertEqual(TradingBot._order_time_in_force("AAPL", 10.5), "day")
        self.assertEqual(TradingBot._order_time_in_force("SPCX", 0.123456), "day")
        self.assertEqual(TradingBot._order_time_in_force("BTC-USD", 0.00125), "gtc")

    def test_stop_loss_uses_day_tif_for_fractional_position(self):
        """Stop-loss liquidation of a fractional equity position uses DAY TIF."""
        client = MagicMock()
        client.submit_order.return_value = MagicMock(id="order-1")
        fractional_position = {
            "symbol": "AAPL", "shares": 0.536206652, "average_cost": 200.0, "current_price": 100.0,
        }
        flat_prices = [100.0] * 50
        self.mock_ticker.history.return_value = pd.DataFrame(
            {
                "Open": flat_prices, "High": flat_prices,
                "Low": flat_prices, "Close": flat_prices,
                "Volume": [10000] * len(flat_prices),
            },
            index=pd.date_range(end=pd.Timestamp.now(), periods=len(flat_prices), freq="5min"),
        )

        originals = (Config.LIVE_TRADING, Config.TRADING_SYMBOLS)
        try:
            Config.LIVE_TRADING = True
            Config.TRADING_SYMBOLS = []
            with patch.object(TradingBot, "_get_portfolio", return_value={"cash": 1000.0, "total_value": 1000.0}), \
                 patch.object(TradingBot, "_get_positions", return_value=[fractional_position]), \
                 patch.object(TradingBot, "_get_alpaca", return_value=client), \
                 patch("bot.autonomous_agent.plan", return_value=[]):
                TradingBot.run_iteration()
        finally:
            Config.LIVE_TRADING, Config.TRADING_SYMBOLS = originals
            self.mock_ticker.history.return_value = self.df

        client.submit_order.assert_called_once()
        kwargs = client.submit_order.call_args.kwargs
        self.assertEqual(kwargs["symbol"], "AAPL")
        self.assertEqual(kwargs["side"], "sell")
        self.assertEqual(kwargs["qty"], 0.536206)
        self.assertEqual(kwargs["time_in_force"], "day")

    def test_floor_fractional_qty_never_rounds_up(self):
        """Alpaca quantities are floored to 6 decimals, never rounded above available."""
        self.assertEqual(TradingBot._floor_fractional_qty(13.0857239), 13.085723)
        self.assertEqual(TradingBot._floor_fractional_qty(0.085723759), 0.085723)
        self.assertEqual(TradingBot._floor_fractional_qty(0.0000004), 0.0)

    def _run_single_risk_iteration(self, position):
        """Run one iteration against a position that triggers the stop-loss."""
        client = MagicMock()
        client.submit_order.return_value = MagicMock(id="order-1")
        flat_prices = [100.0] * 50
        self.mock_ticker.history.return_value = pd.DataFrame(
            {
                "Open": flat_prices, "High": flat_prices,
                "Low": flat_prices, "Close": flat_prices,
                "Volume": [10000] * len(flat_prices),
            },
            index=pd.date_range(end=pd.Timestamp.now(), periods=len(flat_prices), freq="5min"),
        )
        originals = (Config.LIVE_TRADING, Config.TRADING_SYMBOLS)
        try:
            Config.LIVE_TRADING = True
            Config.TRADING_SYMBOLS = []
            with patch.object(TradingBot, "_get_portfolio", return_value={"cash": 1000.0, "total_value": 1000.0}), \
                 patch.object(TradingBot, "_get_positions", return_value=[position]), \
                 patch.object(TradingBot, "_get_alpaca", return_value=client), \
                 patch("bot.autonomous_agent.plan", return_value=[]):
                TradingBot.run_iteration()
        finally:
            Config.LIVE_TRADING, Config.TRADING_SYMBOLS = originals
            self.mock_ticker.history.return_value = self.df
        return client

    def test_exit_uses_available_shares_when_open_orders_reserve_qty(self):
        """Exit sells only the shares Alpaca reports as available, not total qty."""
        position = {
            "symbol": "AAPL", "shares": 13.085723, "available_shares": 0.085723759,
            "average_cost": 200.0, "current_price": 100.0,
        }
        client = self._run_single_risk_iteration(position)

        client.submit_order.assert_called_once()
        kwargs = client.submit_order.call_args.kwargs
        self.assertEqual(kwargs["qty"], 0.085723)
        self.assertLessEqual(kwargs["qty"], position["available_shares"])
        self.assertEqual(kwargs["time_in_force"], "day")

    def test_exit_skips_dust_and_fully_reserved_positions(self):
        """Dust positions and fully reserved positions are skipped without submitting."""
        cases = [
            ("dust", {"symbol": "NVDA", "shares": 0.0000004, "available_shares": 0.0000004,
                      "average_cost": 200.0, "current_price": 100.0}),
            ("fully reserved", {"symbol": "AAPL", "shares": 1.0, "available_shares": 0.0,
                                "average_cost": 200.0, "current_price": 100.0}),
        ]
        for label, position in cases:
            with self.subTest(label):
                client = self._run_single_risk_iteration(position)
                client.submit_order.assert_not_called()

    def test_dust_positions_are_excluded_from_open_position_count(self):
        """Alpaca dust (< $1, unsellable) must not count toward MAX_OPEN_POSITIONS."""
        dust = {"symbol": "AAPL", "shares": 0.00000076, "available_shares": 0.00000076,
                "average_cost": 200.0, "current_price": 100.0}
        real = {"symbol": "MSFT", "shares": 2.0, "available_shares": 2.0,
                "average_cost": 100.0, "current_price": 100.0}
        with patch.object(alpaca_service, "is_configured", return_value=True), \
             patch.object(alpaca_service, "list_positions", return_value=[dust, real]):
            positions = TradingBot._get_positions()

        self.assertEqual([p["symbol"] for p in positions], ["MSFT"])

    def test_bot_single_iteration(self):
        """Test running a single iteration of the trading loop with mocked pricing."""
        original_key = Config.GROQ_API_KEY
        Config.GROQ_API_KEY = ""
        AIEngine._client = None

        # Override the df inside ticker to make RSI low for a BUY signal
        # Use an exponential decay price series which drives RSI close to 0
        low_rsi_prices = [100.0 * (0.95**i) for i in range(100)]
        mock_low_data = {
            'Open': low_rsi_prices,
            'High': low_rsi_prices,
            'Low': low_rsi_prices,
            'Close': low_rsi_prices,
            'Volume': [10000] * len(low_rsi_prices)
        }
        dates = pd.date_range(end=pd.Timestamp.now(), periods=len(low_rsi_prices), freq='5min')
        low_rsi_df = pd.DataFrame(mock_low_data, index=dates)

        self.mock_ticker.history.return_value = low_rsi_df

        # Mock the news headlines to avoid live RSS/HTTP calls during tests
        with patch.object(market_data_service, 'get_news_headlines', return_value=["AAPL shows strong momentum", "Apple upgrades guidance"]):

            try:
                TradingBot.run_iteration()

                # Verify database changes
                orders = db.get_orders()
                decisions = db.get_decisions()
                portfolio = db.get_portfolio()
                positions = db.get_positions()

                self.assertGreater(len(decisions), 0)
                self.assertEqual(decisions[0]["symbol"], "AAPL")
                self.assertEqual(decisions[0]["decision"], "BUY") # Low RSI should trigger BUY in fallback

                self.assertGreater(len(orders), 0)
                self.assertEqual(orders[0]["symbol"], "AAPL")
                self.assertEqual(orders[0]["side"], "BUY")
                self.assertGreater(len(positions), 0)
                self.assertEqual(positions[0]["symbol"], "AAPL")
                self.assertGreater(positions[0]["shares"], 0)

            except Exception as e:
                self.fail(f"TradingBot.run_iteration raised an exception: {e}")

            finally:
                Config.GROQ_API_KEY = original_key
                AIEngine.setup()

    def test_floor_fractional_qty_never_rounds_up(self):
        """Regression test for conservative Alpaca fractional quantity formatting."""
        self.assertEqual(TradingBot._floor_fractional_qty(61.085724), 61.085724)
        self.assertEqual(TradingBot._floor_fractional_qty(0.536206652), 0.536206)
        self.assertEqual(TradingBot._floor_fractional_qty(0.92189256), 0.921892)
        self.assertEqual(TradingBot._floor_fractional_qty(0.0000004), 0.0)


class TestRiskManagerEvaluator(unittest.TestCase):
    """Test the RiskManager.evaluate() rejection and approval logic."""

    def setUp(self):
        self.market = MarketFeatures(
            symbol="AAPL", price=180.0, rsi=50.0, macd=0.0, macd_signal=0.0,
            atr=2.5, volume=50000000, avg_volume=45000000, daily_trend="NEUTRAL",
        )
        self.portfolio = PortfolioSnapshot(
            cash=100000.0, buying_power=100000.0, total_value=100000.0,
            holdings_value=0.0, daily_change=0.0, open_positions=0,
        )
        self.position = PositionSnapshot(
            symbol="AAPL", shares=0.0, average_cost=0.0, current_price=180.0, market_value=0.0,
        )
        self.buy_decision = AgentDecision(
            symbol="AAPL", decision="BUY", quantity=50.0, confidence=0.75,
            entry_price=180.0, stop_loss=175.0, take_profit=195.0, risk_reward=2.5,
            agents_used=["TestAgent"], rationale="Test BUY", risk_status="PENDING",
        )
        self.sell_decision = AgentDecision(
            symbol="AAPL", decision="SELL", quantity=10.0, confidence=0.85,
            entry_price=180.0, stop_loss=0.0, take_profit=0.0, risk_reward=0.0,
            agents_used=["TestAgent"], rationale="Test SELL", risk_status="PENDING",
        )

    def test_reject_confidence_below_threshold(self):
        """RiskManager rejects decisions with confidence below MIN_CONFIDENCE (0.62)."""
        low_conf = AgentDecision(
            symbol="AAPL", decision="BUY", quantity=10.0, confidence=0.50,
            entry_price=180.0, stop_loss=175.0, take_profit=195.0, risk_reward=2.0,
            agents_used=["TestAgent"], rationale="Low confidence test", risk_status="PENDING",
        )
        verdict = RiskManager.evaluate(low_conf, self.market, self.portfolio, self.position, [])
        self.assertEqual(verdict.status, "REJECTED")
        self.assertIn("Confidence", verdict.reason or "")

    def test_reject_insufficient_buying_power(self):
        """RiskManager rejects when buying power is below one share of the symbol."""
        poor_portfolio = PortfolioSnapshot(
            cash=100.0, buying_power=100.0, total_value=100.0,
            holdings_value=0.0, daily_change=0.0, open_positions=0,
        )
        verdict = RiskManager.evaluate(self.buy_decision, self.market, poor_portfolio, self.position, [])
        self.assertEqual(verdict.status, "REJECTED")
        self.assertIn("buying power", (verdict.reason or "").lower())

    def test_reject_max_positions_reached(self):
        """RiskManager rejects when at max open positions and we don't own the symbol."""
        full_portfolio = PortfolioSnapshot(
            cash=100000.0, buying_power=100000.0, total_value=100000.0,
            holdings_value=50000.0, daily_change=0.0, open_positions=8,
        )
        verdict = RiskManager.evaluate(self.buy_decision, self.market, full_portfolio, self.position, [])
        self.assertEqual(verdict.status, "REJECTED")
        self.assertIn("Maximum open position", verdict.reason or "")

    def test_reject_daily_loss_guard(self):
        """RiskManager rejects when daily loss exceeds MAX_DAILY_LOSS_PCT."""
        losing_portfolio = PortfolioSnapshot(
            cash=100000.0, buying_power=100000.0, total_value=100000.0,
            holdings_value=0.0, daily_change=-5000.0, open_positions=0,
        )
        verdict = RiskManager.evaluate(self.buy_decision, self.market, losing_portfolio, self.position, [])
        self.assertEqual(verdict.status, "REJECTED")
        self.assertIn("Daily loss", verdict.reason or "")

    def test_reject_no_shares_for_sell(self):
        """RiskManager rejects a SELL when we hold no shares."""
        verdict = RiskManager.evaluate(self.sell_decision, self.market, self.portfolio, self.position, [])
        self.assertEqual(verdict.status, "REJECTED")
        self.assertIn("No open position", verdict.reason or "")

    def test_reject_cooldown_active(self):
        """RiskManager rejects when a recent order for the same symbol exists within cooldown."""
        recent_orders = [
            {"symbol": "AAPL", "timestamp": datetime.now().isoformat(), "status": "FILLED"}
        ]
        verdict = RiskManager.evaluate(self.buy_decision, self.market, self.portfolio, self.position, recent_orders)
        self.assertEqual(verdict.status, "REJECTED")
        self.assertIn("Cooldown", verdict.reason or "")

    def test_approve_valid_buy(self):
        """RiskManager approves a valid BUY decision with sufficient resources."""
        verdict = RiskManager.evaluate(self.buy_decision, self.market, self.portfolio, self.position, [])
        self.assertIn(verdict.status, {"APPROVED", "RESIZED"})
        self.assertTrue(verdict.approved)
        self.assertGreater(verdict.adjusted_quantity, 0.0)

    def test_approve_hold_always(self):
        """RiskManager always approves HOLD regardless of conditions."""
        hold_decision = AgentDecision(
            symbol="AAPL", decision="HOLD", quantity=0.0, confidence=0.0,
            entry_price=180.0, stop_loss=0.0, take_profit=0.0, risk_reward=0.0,
            agents_used=[], rationale="Test HOLD", risk_status="PENDING",
        )
        bad_portfolio = PortfolioSnapshot(cash=0.0, buying_power=0.0, total_value=0.0, holdings_value=0.0, daily_change=0.0, open_positions=0)
        verdict = RiskManager.evaluate(hold_decision, self.market, bad_portfolio, self.position, [])
        self.assertEqual(verdict.status, "APPROVED")
        self.assertTrue(verdict.approved)

    def test_evaluate_sell_limits_quantity(self):
        """RiskManager limits SELL quantity to shares held."""
        sell_big = AgentDecision(
            symbol="AAPL", decision="SELL", quantity=100.0, confidence=0.85,
            entry_price=180.0, stop_loss=0.0, take_profit=0.0, risk_reward=0.0,
            agents_used=["TestAgent"], rationale="Test SELL big", risk_status="PENDING",
        )
        position_held = PositionSnapshot(
            symbol="AAPL", shares=25.0, average_cost=170.0, current_price=180.0, market_value=4500.0,
        )
        verdict = RiskManager.evaluate(sell_big, self.market, self.portfolio, position_held, [])
        self.assertEqual(verdict.status, "APPROVED")
        self.assertEqual(verdict.adjusted_quantity, 25.0)

    def test_evaluate_invalid_price(self):
        """RiskManager rejects when market price is zero or negative."""
        bad_market = MarketFeatures(symbol="AAPL", price=0.0, rsi=50.0, macd=0.0, macd_signal=0.0, atr=0.0, volume=0, avg_volume=0, daily_trend="UNKNOWN")
        verdict = RiskManager.evaluate(self.buy_decision, bad_market, self.portfolio, self.position, [])
        self.assertEqual(verdict.status, "REJECTED")
        self.assertIn("Invalid market price", verdict.reason or "")


class TestRiskManagerSkipAnalysis(unittest.TestCase):
    """Test RiskManager.should_skip_analysis() deterministic pre-checks."""

    def setUp(self):
        self.portfolio = PortfolioSnapshot(
            cash=100000.0, buying_power=100000.0, total_value=100000.0,
            holdings_value=0.0, daily_change=0.0, open_positions=0,
        )
        self.position = PositionSnapshot(
            symbol="AAPL", shares=0.0, average_cost=0.0, current_price=180.0, market_value=0.0,
        )

    def test_skip_daily_loss_guard(self):
        """Returns reason when daily loss exceeds MAX_DAILY_LOSS_PCT."""
        losing = PortfolioSnapshot(
            cash=100000.0, buying_power=100000.0, total_value=100000.0,
            holdings_value=0.0, daily_change=-5000.0, open_positions=0,
        )
        reason = RiskManager.should_skip_analysis("AAPL", losing, self.position, [], price=180.0)
        self.assertIsNotNone(reason)
        self.assertIn("Daily loss", reason)

    def test_skip_cooldown_active(self):
        """Returns reason when cooldown is active after recent order."""
        recent = [{"symbol": "AAPL", "timestamp": datetime.now().isoformat(), "status": "FILLED"}]
        reason = RiskManager.should_skip_analysis("AAPL", self.portfolio, self.position, recent, price=180.0)
        self.assertIsNotNone(reason)
        self.assertIn("Cooldown", reason)

    def test_skip_max_positions(self):
        """Returns reason when max open positions reached and symbol not owned."""
        full = PortfolioSnapshot(
            cash=100000.0, buying_power=100000.0, total_value=100000.0,
            holdings_value=50000.0, daily_change=0.0, open_positions=8,
        )
        reason = RiskManager.should_skip_analysis("AAPL", full, self.position, [], price=180.0)
        self.assertIsNotNone(reason)
        self.assertIn("Maximum open position", reason)

    def test_skip_insufficient_buying_power(self):
        """Returns reason when buying power is below one share and symbol not owned."""
        poor = PortfolioSnapshot(
            cash=100.0, buying_power=100.0, total_value=100000.0,
            holdings_value=0.0, daily_change=0.0, open_positions=0,
        )
        reason = RiskManager.should_skip_analysis("AAPL", poor, self.position, [], price=180.0)
        self.assertIsNotNone(reason)
        self.assertIn("Insufficient buying power", reason)

    def test_skip_returns_none_when_ok(self):
        """Returns None when all checks pass (no skip needed)."""
        reason = RiskManager.should_skip_analysis("AAPL", self.portfolio, self.position, [], price=180.0)
        self.assertIsNone(reason)

    def test_skip_cooldown_different_symbol(self):
        """Cooldown does not trigger for a different symbol's recent order."""
        recent = [{"symbol": "MSFT", "timestamp": datetime.now().isoformat(), "status": "FILLED"}]
        reason = RiskManager.should_skip_analysis("AAPL", self.portfolio, self.position, recent, price=180.0)
        self.assertIsNone(reason)

    def test_skip_max_positions_ignored_when_already_owned(self):
        """Max positions check is skipped when we already own the symbol."""
        owned = PositionSnapshot(
            symbol="AAPL", shares=10.0, average_cost=175.0, current_price=180.0, market_value=1800.0,
        )
        full = PortfolioSnapshot(
            cash=100000.0, buying_power=100000.0, total_value=100000.0,
            holdings_value=50000.0, daily_change=0.0, open_positions=8,
        )
        reason = RiskManager.should_skip_analysis("AAPL", full, owned, [], price=180.0)
        self.assertIsNone(reason)


class TestAgentTradingEngine(unittest.TestCase):
    """Test the agent engine produces valid structured decisions."""

    @classmethod
    def setUpClass(cls):
        cls.market = MarketFeatures(
            symbol="AAPL", price=180.0, rsi=35.0, macd=0.05, macd_signal=0.01,
            atr=2.5, volume=50000000, avg_volume=45000000,
            high_24h=185.0, low_24h=175.0, sma_20=178.0, ema_50=177.0,
            daily_trend="BULLISH",
        )
        cls.sentiment = SentimentSnapshot(
            sentiment_score=0.3, summary="Positive news trend.",
            headlines=["AAPL surges on earnings"],
        )
        cls.portfolio = PortfolioSnapshot(
            cash=100000.0, buying_power=100000.0, total_value=100000.0,
            holdings_value=0.0, daily_change=0.0, open_positions=0,
        )
        cls.position = PositionSnapshot(
            symbol="AAPL", shares=0.0, average_cost=0.0, current_price=180.0, market_value=0.0,
        )

    def test_decide_returns_structured_decision(self):
        """AgentTradingEngine.decide() returns a decision dict with all required fields."""
        decision, trace = AgentTradingEngine.decide("AAPL", self.market, self.sentiment, self.portfolio.model_dump(), self.position.model_dump(), recent_orders=[])
        required = ["decision", "quantity", "confidence", "entry_price", "stop_loss", "take_profit", "risk_reward", "agents_used", "reasoning", "risk_status"]
        for field in required:
            self.assertIn(field, decision, f"Missing field: {field}")
        self.assertIn(decision["decision"], ["BUY", "SELL", "HOLD"])

    def test_decide_produces_agent_trace(self):
        """AgentTradingEngine.decide() produces a trace with all 7 agent stages."""
        decision, trace = AgentTradingEngine.decide("AAPL", self.market, self.sentiment, self.portfolio.model_dump(), self.position.model_dump(), recent_orders=[])
        self.assertIsNotNone(trace)
        self.assertIn("stages", trace)
        agent_names = [s["agent"] for s in trace["stages"]]
        for expected in ["MarketDataAgent", "NewsSentimentAgent", "RegimeAgent", "PortfolioAgent", "StrategyAgent", "RiskManagerAgent", "FinalDecisionAgent"]:
            self.assertIn(expected, agent_names, f"Missing agent: {expected}")
        self.assertIn("decision", trace)
        self.assertIsNotNone(trace["decision"])

    def test_decide_hold_when_price_invalid(self):
        """AgentTradingEngine returns HOLD for invalid market price."""
        bad_market = MarketFeatures(
            symbol="AAPL", price=0.0, rsi=50.0, macd=0.0, macd_signal=0.0,
            atr=0.0, volume=0, avg_volume=0, daily_trend="UNKNOWN",
        )
        decision, trace = AgentTradingEngine.decide("AAPL", bad_market, self.sentiment, self.portfolio.model_dump(), self.position.model_dump(), recent_orders=[])
        self.assertEqual(decision["decision"], "HOLD")
        self.assertEqual(decision["quantity"], 0.0)

    def test_decide_bearish_ta_sell(self):
        """AgentTradingEngine suggests SELL when RSI is overbought and we hold shares."""
        overbought = MarketFeatures(
            symbol="AAPL", price=190.0, rsi=72.0, macd=0.0, macd_signal=0.05,
            atr=2.0, volume=50000000, avg_volume=45000000,
            daily_trend="BEARISH", sma_20=185.0, ema_50=183.0,
        )
        position_held = PositionSnapshot(
            symbol="AAPL", shares=10.0, average_cost=175.0, current_price=190.0, market_value=1900.0,
        )
        decision, trace = AgentTradingEngine.decide("AAPL", overbought, self.sentiment, self.portfolio.model_dump(), position_held.model_dump(), recent_orders=[])
        self.assertEqual(decision["decision"], "SELL")
        self.assertGreater(decision["quantity"], 0.0)
        self.assertGreater(decision["confidence"], 0.6)

    def test_decide_confidence_float(self):
        """Decision confidence is a float between 0 and 1."""
        decision, trace = AgentTradingEngine.decide("AAPL", self.market, self.sentiment, self.portfolio.model_dump(), self.position.model_dump(), recent_orders=[])
        self.assertIsInstance(decision["confidence"], float)
        self.assertGreaterEqual(decision["confidence"], 0.0)
        self.assertLessEqual(decision["confidence"], 1.0)

    def test_decide_legacy_dict_compatible(self):
        """Decision dict is compatible with legacy format (contains reasoning key)."""
        decision, trace = AgentTradingEngine.decide("AAPL", self.market, self.sentiment, self.portfolio.model_dump(), self.position.model_dump(), recent_orders=[])
        self.assertIn("reasoning", decision)
        self.assertIn("risk_status", decision)

    def test_decide_with_sentiment_neutral(self):
        """AgentTradingEngine works with neutral/empty sentiment."""
        neutral = SentimentSnapshot(sentiment_score=0.0, summary="No news.")
        decision, trace = AgentTradingEngine.decide("AAPL", self.market, neutral, self.portfolio.model_dump(), self.position.model_dump(), recent_orders=[])
        self.assertIn(decision["decision"], ["BUY", "SELL", "HOLD"])

    def test_decide_works_with_dict_inputs(self):
        """AgentTradingEngine accepts plain dict inputs (not just Pydantic models)."""
        market_dict = self.market.model_dump()
        sentiment_dict = self.sentiment.model_dump()
        decision, trace = AgentTradingEngine.decide("AAPL", market_dict, sentiment_dict, self.portfolio.model_dump(), self.position.model_dump(), recent_orders=[])
        self.assertIn(decision["decision"], ["BUY", "SELL", "HOLD"])


class TestBacktestRunner(unittest.TestCase):
    """Test BacktestRunner basic behavior with mocked data."""

    @classmethod
    def setUpClass(cls):
        Config.DB_PATH = os.path.join(os.path.dirname(__file__), "test_trading_bot.db")
        db.init_db()
        cls.original_symbols = Config.TRADING_SYMBOLS
        cls.portfolio = PortfolioSnapshot(cash=10000.0, buying_power=10000.0, total_value=10000.0, holdings_value=0.0, daily_change=0.0, open_positions=0)

    @classmethod
    def tearDownClass(cls):
        Config.TRADING_SYMBOLS = cls.original_symbols

    def test_run_empty_symbols(self):
        """BacktestRunner handles empty symbols list gracefully."""
        result = BacktestRunner.run([], period="1mo", interval="1d", initial_cash=10000.0)
        self.assertIn("trades", result)
        self.assertEqual(result["trades"], 0)
        self.assertIn("sharpe_ratio", result)
        self.assertEqual(result["sharpe_ratio"], 0.0)
        self.assertIn("id", result)

    def test_run_produces_structured_output(self):
        """BacktestRunner output contains all expected fields."""
        result = BacktestRunner.run(["AAPL"], period="1mo", interval="1d", initial_cash=10000.0)
        expected = ["trades", "wins", "losses", "win_rate", "total_return_pct", "max_drawdown_pct", "average_trade_return_pct", "rejected_trades", "sharpe_ratio", "summary", "id"]
        for field in expected:
            self.assertIn(field, result, f"Missing field: {field}")

    def test_max_drawdown_calculation(self):
        """_max_drawdown correctly computes peak-to-trough decline."""
        curve = [100.0, 110.0, 90.0, 95.0, 85.0, 100.0]
        dd = BacktestRunner._max_drawdown(curve)
        # Peak = 110, trough = 85, drawdown = (110-85)/110 = 22.72%
        self.assertAlmostEqual(dd, 22.727, places=1)

    def test_max_drawdown_flat(self):
        """_max_drawdown returns 0 for a flat equity curve."""
        curve = [100.0, 100.0, 100.0]
        dd = BacktestRunner._max_drawdown(curve)
        self.assertEqual(dd, 0.0)

    def test_max_drawdown_rising(self):
        """_max_drawdown returns 0 for a monotonically rising curve."""
        curve = [100.0, 110.0, 120.0, 130.0]
        dd = BacktestRunner._max_drawdown(curve)
        self.assertEqual(dd, 0.0)


class TestAIAgentFallbackSafety(unittest.TestCase):
    """Test that AIEngine fallback paths handle errors safely."""

    def setUp(self):
        self.tech_data = {
            "price": 180.0, "rsi": 25.0, "macd": 0.05, "macd_signal": 0.01,
            "sma_20": 182.0, "high_24h": 185.0, "low_24h": 178.0,
        }
        self.sentiment_data = {"sentiment_score": 0.8, "summary": "Bullish."}
        self.portfolio = {"cash": 10000.0, "total_value": 10000.0, "buying_power": 10000.0, "holdings_value": 0.0, "daily_change": 0.0, "open_positions": 0, "source": "local"}
        self.position = {"shares": 0.0, "average_cost": 0.0}

    def test_agent_workflow_fallback_to_rule_engine(self):
        """When AgentTradingEngine.decide() throws, fallback produces a valid decision."""
        original_decide = getattr(AgentTradingEngine, 'decide')
        try:
            def _broken_decide(*a, **kw):
                raise RuntimeError("Simulated agent engine failure")
            setattr(AgentTradingEngine, 'decide', _broken_decide)

            Config.GROQ_API_KEY = ""
            AIEngine._client = None
            AIEngine.setup()
            decision = AIEngine.get_trading_decision("AAPL", self.tech_data, self.sentiment_data, self.portfolio, self.position, recent_orders=[])
            self.assertIn(decision["decision"], ["BUY", "SELL", "HOLD"])
            self.assertIn("reasoning", decision)
            self.assertIn("risk_status", decision)
            self.assertNotEqual(decision["risk_status"], "FALLBACK_NO_RISK")
        finally:
            setattr(AgentTradingEngine, 'decide', original_decide)
            AIEngine.setup()

    def test_risk_evaluation_fallback_safety(self):
        """When RiskManager.evaluate() itself fails, fallback returns HOLD with REJECTED status.

        This is the critical safety guarantee: no RiskManager error should ever allow
        a trade through without risk evaluation.
        """
        Config.GROQ_API_KEY = ""
        AIEngine._client = None
        AIEngine.setup()

        original_decide = getattr(AgentTradingEngine, 'decide')
        try:
            def _broken_decide(*a, **kw):
                raise RuntimeError("Simulated agent engine failure")
            setattr(AgentTradingEngine, 'decide', _broken_decide)

            original_evaluate = RiskManager.evaluate
            try:
                def _broken_evaluate(*a, **kw):
                    raise RuntimeError("Simulated RiskManager crash")
                RiskManager.evaluate = _broken_evaluate

                decision = AIEngine.get_trading_decision("AAPL", self.tech_data, self.sentiment_data, self.portfolio, self.position, recent_orders=[])
                # CRITICAL: Must default to HOLD when risk evaluation fails
                self.assertEqual(decision["decision"], "HOLD")
                self.assertEqual(decision["quantity"], 0.0)
                self.assertEqual(decision["risk_status"], "REJECTED")
                self.assertIn("Risk evaluation error", decision.get("veto_reason", ""))
            finally:
                RiskManager.evaluate = original_evaluate
        finally:
            setattr(AgentTradingEngine, 'decide', original_decide)
            AIEngine.setup()


class TestAISentimentScoring(unittest.TestCase):
    """Test the keyword-based headline sentiment scorer in AIEngine."""

    def test_headline_sentiment_scoring(self):
        """Positive, negative, negated, and empty headlines score in the expected direction."""
        positive = AIEngine._fallback_news_sentiment(
            ["AAPL shares surge to record high after earnings beat"]
        )
        negative = AIEngine._fallback_news_sentiment(
            ["AAPL falls after earnings miss and analyst downgrade"]
        )
        negated = AIEngine._fallback_news_sentiment(
            ["Analysts say Apple is not bullish on growth"]
        )
        empty = AIEngine._fallback_news_sentiment([])

        self.assertGreater(positive["sentiment_score"], 0.0)
        self.assertLess(negative["sentiment_score"], 0.0)
        self.assertLess(negated["sentiment_score"], 0.0)  # negation flips polarity
        self.assertEqual(empty["sentiment_score"], 0.0)
        self.assertIn("summary", empty)


class TestMarketScreener(unittest.TestCase):
    """Test market-wide symbol discovery and its use by the agent."""

    @classmethod
    def setUpClass(cls):
        cls._orig = (
            Config.SCREENER_TYPES, Config.SCREENER_SYMBOLS_PER_TYPE,
            Config.SCREENER_TTL_MINUTES, Config.MARKET_SCREENING,
            Config.MARKET_UNIVERSE, Config.TRADING_SYMBOLS,
        )
        Config.SCREENER_TYPES = ["most_actives", "day_gainers"]
        Config.SCREENER_SYMBOLS_PER_TYPE = 3
        Config.SCREENER_TTL_MINUTES = 15

    @classmethod
    def tearDownClass(cls):
        (
            Config.SCREENER_TYPES, Config.SCREENER_SYMBOLS_PER_TYPE,
            Config.SCREENER_TTL_MINUTES, Config.MARKET_SCREENING,
            Config.MARKET_UNIVERSE, Config.TRADING_SYMBOLS,
        ) = cls._orig

    def setUp(self):
        Config.MARKET_SCREENING = True

    def tearDown(self):
        Config.MARKET_SCREENING = False

    @staticmethod
    def _features(symbol, price=100.0, sma_20=100.0, rsi=50.0, macd=0.0,
                  macd_signal=0.0, atr=2.0, volume=1_000_000, avg_volume=1_000_000,
                  trend="NEUTRAL"):
        return MarketFeatures(
            symbol=symbol, price=price, sma_20=sma_20, rsi=rsi, macd=macd,
            macd_signal=macd_signal, atr=atr, volume=volume, avg_volume=avg_volume,
            daily_trend=trend,
        )

    def test_collects_and_dedupes_screener_symbols(self):
        """Symbols from all screener types are merged, deduped, and cached."""
        calls = []
        results = {"most_actives": ["AAA", "BBB", "CCC"], "day_gainers": ["CCC", "DDD"]}

        def fake(screen_id, count):
            calls.append((screen_id, count))
            return results[screen_id]

        screener = MarketScreener(fetch_screen=fake)
        self.assertEqual(screener.symbols(), ["AAA", "BBB", "CCC", "DDD"])
        self.assertEqual(calls, [("most_actives", 3), ("day_gainers", 3)])

        # Second call is served from cache — no additional screen requests.
        screener.symbols()
        self.assertEqual(len(calls), 2)

    def test_screener_failure_is_tolerated(self):
        """A failed screener call yields no symbols instead of raising."""
        def fake(screen_id, count):
            raise RuntimeError("Yahoo unavailable")

        screener = MarketScreener(fetch_screen=fake)
        self.assertEqual(screener.symbols(), [])

    def test_agent_scans_screened_symbols(self):
        """The agent's scan includes market-screened symbols beyond its universe."""
        Config.TRADING_SYMBOLS = []
        Config.MARKET_UNIVERSE = ["AAA"]
        mapping = {
            "AAA": self._features("AAA", price=100, sma_20=100, rsi=50),
            "BBB": self._features("BBB", price=110, sma_20=100, rsi=30, macd=0.5,
                                  macd_signal=0.1, volume=1_500_000, trend="BULLISH"),
        }
        screener = MarketScreener(fetch_screen=lambda screen_id, count: ["BBB"])
        agent = AutonomousTradingAgent(
            feature_provider=lambda symbol: mapping[symbol],
            market_screener=screener,
        )

        watchlist = agent.plan(held_symbols=[], recent_orders=[])
        self.assertIn("BBB", watchlist)  # discovered via market screening
        self.assertEqual(agent.last_scan["screened_count"], 1)
        self.assertGreaterEqual(agent.last_scan["scan_size"], 2)


class TestBatchBarPrefetch(unittest.TestCase):
    """Test batched yfinance downloads used for broad market scans."""

    def test_prefetch_populates_cache_from_batch_download(self):
        index = pd.date_range(end=pd.Timestamp.now(), periods=5, freq="5min")
        columns = pd.MultiIndex.from_product(
            [["AAPL", "MSFT"], ["Open", "High", "Low", "Close", "Volume"]]
        )
        frame = pd.DataFrame(np.ones((5, 10)), index=index, columns=columns)

        service = MarketDataService(provider=YFinanceProvider())
        with patch.object(market_data_module.yf, "download", return_value=frame) as download:
            service.prefetch_bars(["AAPL", "MSFT"])
            service.prefetch_bars(["AAPL", "MSFT"])  # already cached

        download.assert_called_once()
        self.assertIn(("AAPL", "5d", "5m"), service._bars_cache)
        self.assertIn(("MSFT", "5d", "5m"), service._bars_cache)
        self.assertEqual(len(service._bars_cache[("AAPL", "5d", "5m")]), 5)


class TestNewsFeedParsing(unittest.TestCase):
    """Test RSS parsing and the yfinance-outage fallback path."""

    RSS_XML = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item><title>NVDA shares surge after AI chip demand beats expectations</title>
            <description>Nvidia reported record revenue for the quarter.</description></item>
      <item><title>Analysts upgrade NVDA to strong buy</title>
            <description>Price target raised on datacenter growth.</description></item>
    </channel></rss>"""

    def test_parse_rss_entries_uses_xml_parser(self):
        """RSS XML is parsed into (title, description) pairs."""
        entries = _parse_rss_entries(self.RSS_XML, limit=10)
        self.assertEqual(len(entries), 2)
        self.assertIn("NVDA", entries[0][0])
        self.assertIn("record revenue", entries[0][1])

    def test_news_falls_back_to_rss_when_yahoo_down(self):
        """When yfinance raises the 'Yahoo is down' error, RSS still provides headlines."""
        if not market_data_module.HAS_REQUESTS:
            self.skipTest("requests is not installed")

        provider = YFinanceProvider()
        rss_response = MagicMock(status_code=200, text=self.RSS_XML)
        with patch.object(market_data_module.yf, "Ticker",
                          side_effect=Exception("*** YAHOO! FINANCE IS CURRENTLY DOWN! ***")), \
             patch.object(market_data_module.requests, "get", return_value=rss_response), \
             self.assertLogs("trading_bot.market_data", level="DEBUG") as captured:
            headlines = provider.fetch_news_headlines("NVDA", limit=10)

        self.assertTrue(any("surge" in h for h in headlines))
        outage_warnings = [
            record for record in captured.records
            if record.levelno >= logging.WARNING and "CURRENTLY DOWN" in record.getMessage()
        ]
        self.assertEqual(outage_warnings, [], "Expected outage to be logged at DEBUG, not WARNING")


class TestAutonomousTradingAgent(unittest.TestCase):
    """Test the autonomous planning layer: scanning, learning, cadence, health."""

    @classmethod
    def setUpClass(cls):
        cls._orig_universe = Config.MARKET_UNIVERSE
        cls._orig_symbols = Config.TRADING_SYMBOLS
        cls._orig_interval = Config.TRADING_INTERVAL
        cls._orig_screening = Config.MARKET_SCREENING
        Config.DB_PATH = os.path.join(os.path.dirname(__file__), "test_trading_bot.db")
        Config.TRADING_INTERVAL = 5
        Config.MARKET_SCREENING = False  # no live screener calls in unit tests
        db.init_db()

    @classmethod
    def tearDownClass(cls):
        Config.MARKET_UNIVERSE = cls._orig_universe
        Config.TRADING_SYMBOLS = cls._orig_symbols
        Config.TRADING_INTERVAL = cls._orig_interval
        Config.MARKET_SCREENING = cls._orig_screening

    @staticmethod
    def _features(symbol, price=100.0, sma_20=100.0, rsi=50.0, macd=0.0,
                  macd_signal=0.0, atr=2.0, volume=1_000_000, avg_volume=1_000_000,
                  trend="NEUTRAL"):
        return MarketFeatures(
            symbol=symbol, price=price, sma_20=sma_20, rsi=rsi, macd=macd,
            macd_signal=macd_signal, atr=atr, volume=volume, avg_volume=avg_volume,
            daily_trend=trend,
        )

    def _agent(self, mapping):
        return AutonomousTradingAgent(feature_provider=lambda symbol: mapping[symbol])

    def test_scan_selects_opportunities_and_keeps_core_and_held(self):
        """Watchlist = core symbols + top opportunities + held positions."""
        Config.TRADING_SYMBOLS = ["AAA"]
        Config.MARKET_UNIVERSE = ["AAA", "BBB", "CCC", "DDD"]
        mapping = {
            # Core symbol with a poor setup: always included
            "AAA": self._features("AAA", price=100, sma_20=110, rsi=72,
                                  macd=-0.5, macd_signal=0.1, trend="BEARISH"),
            # Strong bullish opportunity: autonomously discovered
            "BBB": self._features("BBB", price=110, sma_20=100, rsi=30,
                                  macd=0.5, macd_signal=0.1, volume=1_500_000,
                                  trend="BULLISH"),
            # Weak setup, not held: excluded
            "CCC": self._features("CCC", price=100, sma_20=100, rsi=72,
                                  macd=-0.5, macd_signal=0.1, trend="BEARISH"),
            # Weak setup but held: included so exits are evaluated
            "DDD": self._features("DDD", price=100, sma_20=100, rsi=72,
                                  macd=-0.5, macd_signal=0.1, trend="BEARISH"),
        }

        watchlist = self._agent(mapping).plan(held_symbols=["DDD"], recent_orders=[])

        self.assertEqual(watchlist[0], "AAA")     # core symbols come first
        self.assertIn("BBB", watchlist)           # discovered opportunity
        self.assertIn("DDD", watchlist)           # held position
        self.assertNotIn("CCC", watchlist)        # weak, not held

    def test_adaptive_interval_tracks_volatility(self):
        """High-volatility markets shorten the cadence; calm markets lengthen it."""
        Config.TRADING_SYMBOLS = []

        Config.MARKET_UNIVERSE = ["VOL"]
        volatile = self._agent({"VOL": self._features("VOL", atr=6.0)})
        volatile.plan(held_symbols=[], recent_orders=[])
        self.assertLess(volatile.adaptive_interval_minutes, Config.TRADING_INTERVAL)
        self.assertEqual(volatile.last_scan["regime_heat"], "high")

        Config.MARKET_UNIVERSE = ["CALM"]
        calm = self._agent({"CALM": self._features("CALM", atr=1.0)})
        calm.plan(held_symbols=[], recent_orders=[])
        self.assertGreater(calm.adaptive_interval_minutes, Config.TRADING_INTERVAL)
        self.assertEqual(calm.last_scan["regime_heat"], "low")

    def test_scan_prefers_strategy_actionable_setups(self):
        """Scanner ranks an oversold entry above a strong but non-actionable momentum name."""
        Config.TRADING_SYMBOLS = []
        Config.MARKET_UNIVERSE = ["MOMO", "PULLBACK"]
        mapping = {
            # Strong momentum, RSI 57 — StrategyAgent will not buy this.
            "MOMO": self._features("MOMO", price=110, sma_20=100, rsi=57,
                                   macd=0.5, macd_signal=0.1, trend="BULLISH"),
            # Oversold pullback, RSI 32 — a StrategyAgent BUY trigger.
            "PULLBACK": self._features("PULLBACK", price=100, sma_20=102, rsi=32,
                                       macd=0.1, macd_signal=0.2, trend="BEARISH",
                                       volume=2_000_000),
        }

        agent = self._agent(mapping)
        agent.plan(held_symbols=[], recent_orders=[])

        self.assertEqual(agent.last_scan["top_candidates"][0]["symbol"], "PULLBACK")
        self.assertIn("PULLBACK", agent.watchlist)

    def test_learning_derives_win_rate_and_reputation(self):
        """Closed round trips produce a win rate and per-symbol reputation."""
        orders = [
            {"symbol": "AAA", "side": "BUY", "price": 100.0, "timestamp": "2026-01-01T00:00:00"},
            {"symbol": "AAA", "side": "SELL", "price": 110.0, "timestamp": "2026-01-02T00:00:00"},
            {"symbol": "BBB", "side": "BUY", "price": 50.0, "timestamp": "2026-01-03T00:00:00"},
            {"symbol": "BBB", "side": "SELL", "price": 45.0, "timestamp": "2026-01-04T00:00:00"},
        ]
        learning = AutonomousTradingAgent.derive_learning(orders)

        self.assertEqual(learning["closed_trades"], 2)
        self.assertEqual(learning["wins"], 1)
        self.assertEqual(learning["losses"], 1)
        self.assertEqual(learning["win_rate"], 0.5)
        self.assertEqual(learning["symbol_reputation"]["AAA"], 1.0)
        self.assertEqual(learning["symbol_reputation"]["BBB"], -1.0)

    def test_learning_boosts_proven_symbols_in_ranking(self):
        """Identical setups rank a historically profitable symbol first."""
        Config.TRADING_SYMBOLS = []
        Config.MARKET_UNIVERSE = ["WIN", "LOSE"]
        mapping = {
            "WIN": self._features("WIN", macd=0.5, macd_signal=0.1, trend="BULLISH"),
            "LOSE": self._features("LOSE", macd=0.5, macd_signal=0.1, trend="BULLISH"),
        }
        orders = [
            {"symbol": "WIN", "side": "BUY", "price": 100.0, "timestamp": "2026-01-01T00:00:00"},
            {"symbol": "WIN", "side": "SELL", "price": 120.0, "timestamp": "2026-01-02T00:00:00"},
            {"symbol": "LOSE", "side": "BUY", "price": 100.0, "timestamp": "2026-01-03T00:00:00"},
            {"symbol": "LOSE", "side": "SELL", "price": 80.0, "timestamp": "2026-01-04T00:00:00"},
        ]

        watchlist = self._agent(mapping).plan(held_symbols=[], recent_orders=orders)
        self.assertEqual(watchlist[:2], ["WIN", "LOSE"])

    def test_sleep_backoff_after_failures(self):
        """Sleep interval doubles per consecutive failure and caps at one hour."""
        agent = self._agent({})
        self.assertEqual(agent.suggested_sleep_seconds(0), 300.0)
        self.assertEqual(agent.suggested_sleep_seconds(2), 1200.0)
        self.assertEqual(agent.suggested_sleep_seconds(10), 3600.0)

    def test_health_tracks_failures_and_recovery(self):
        """Health state degrades on failure and recovers after a success."""
        agent = self._agent({})
        agent.record_cycle(False, error="boom")
        self.assertEqual(agent.health["state"], "degraded")
        self.assertEqual(agent.health["consecutive_failures"], 1)
        agent.record_cycle(True)
        self.assertEqual(agent.health["state"], "running")
        self.assertEqual(agent.health["consecutive_failures"], 0)
        self.assertEqual(agent.status()["mode"], "autonomous")

    def test_autostart_respects_disable_and_backtest_gate(self):
        """Auto-start honors AUTONOMOUS_START and never bypasses the safety gate."""
        from bot import TradingBot
        originals = (
            Config.AUTONOMOUS_START, Config.GATED_BY_BACKTEST,
            Config.AUTO_BOOTSTRAP_BACKTEST, Config.LIVE_TRADING,
        )
        try:
            Config.LIVE_TRADING = False

            Config.AUTONOMOUS_START = False
            ok, _reason = TradingBot.autostart()
            self.assertFalse(ok)

            conn = db.get_db_connection()
            conn.execute("DELETE FROM backtest_runs")
            conn.commit()
            conn.close()

            Config.AUTONOMOUS_START = True
            Config.GATED_BY_BACKTEST = True
            Config.AUTO_BOOTSTRAP_BACKTEST = False
            ok, reason = TradingBot.autostart()
            self.assertFalse(ok)
            self.assertIn("Safety Gate", reason or "")
        finally:
            (
                Config.AUTONOMOUS_START, Config.GATED_BY_BACKTEST,
                Config.AUTO_BOOTSTRAP_BACKTEST, Config.LIVE_TRADING,
            ) = originals


if __name__ == "__main__":
    unittest.main()
