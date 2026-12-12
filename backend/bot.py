import time
import threading
import logging
import traceback
from decimal import Decimal, ROUND_FLOOR
from datetime import datetime
from ta.volatility import AverageTrueRange
import yfinance as yf
import pandas as pd
from ta.momentum import RSIIndicator
from ta.trend import MACD, EMAIndicator
from config import Config
import database as db
import alpaca_service
from market_data_service import market_data_service
from ai_engine import AIEngine
from autonomous_agent import autonomous_agent

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("trading_bot")

class TradingBot:
    _thread = None
    _stop_event = threading.Event()
    
    @classmethod
    def _get_alpaca(cls):
        return alpaca_service.get_client()

    @classmethod
    def _get_portfolio(cls):
        if alpaca_service.is_configured():
            try:
                return alpaca_service.get_account_snapshot(include_history=False)
            except Exception as exc:
                db.add_log("ERROR", f"Alpaca account sync failed: {exc}")
                logger.error("Alpaca account sync failed: %s", exc)
        return db.get_portfolio()

    @staticmethod
    def _is_crypto_symbol(symbol: str) -> bool:
        upper = str(symbol).upper()
        return upper.endswith("USD") or upper in ("BTC", "ETH", "LTC", "BCH")

    @staticmethod
    def _floor_fractional_qty(qty: float) -> float:
        """Floor to Alpaca's six-decimal quantity precision without rounding over available shares."""
        try:
            value = Decimal(str(qty)).quantize(Decimal("0.000001"), rounding=ROUND_FLOOR)
            return max(0.0, float(value))
        except Exception:
            return 0.0

    @classmethod
    def _order_time_in_force(cls, symbol: str, qty: float) -> str:
        """Alpaca rejects fractional equity orders unless the TIF is DAY."""
        qty = float(qty)
        if not cls._is_crypto_symbol(symbol) and not qty.is_integer():
            return "day"
        return "gtc"

    @classmethod
    def _submit_exit_order(cls, symbol: str, shares: float, available_shares: float,
                           reason: str) -> float:
        """Liquidate a position, returning the sellable quantity (0 = skipped).

        Uses Alpaca's available quantity so we never request shares already
        reserved by open sell orders, and tolerates dust positions instead of
        raising (and logging an error) on every cycle.
        """
        shares = float(shares)
        if not Config.LIVE_TRADING:
            db.update_position(symbol, 0.0, 0.0)
            return shares

        available = float(available_shares)
        order_qty = cls._floor_fractional_qty(min(shares, available))
        if order_qty <= 0:
            if available < shares:
                msg = (f"{reason} exit for {symbol} pending: {shares - available:.6f} shares "
                       f"are reserved by open orders; skipping this cycle.")
                db.add_log("INFO", msg)
                logger.info(msg)
            else:
                msg = (f"{reason} exit for {symbol} skipped: position {shares:.8f} is below "
                       f"Alpaca's minimum sellable quantity.")
                db.add_log("WARNING", msg)
                logger.warning(msg)
            return 0.0

        client = cls._get_alpaca()
        if not client:
            raise RuntimeError("Alpaca client not initialized")
        try:
            client.submit_order(
                symbol=symbol.replace("-USD", ""),
                qty=order_qty,
                side="sell",
                type="market",
                time_in_force=cls._order_time_in_force(symbol, order_qty),
            )
        except Exception as exc:
            message = str(exc).lower()
            if "insufficient qty" in message or "too small" in message:
                msg = f"{reason} exit for {symbol} rejected by Alpaca ({exc}); will retry next cycle."
                db.add_log("WARNING", msg)
                logger.warning(msg)
                return 0.0
            raise
        return order_qty

    # Alpaca fractional dust below ~$1 (or under its 6-decimal precision) can
    # never be sold, so it must not count toward the max-open-positions cap.
    MIN_TRADABLE_POSITION_VALUE = 1.0

    @classmethod
    def _is_meaningful_position(cls, position: dict) -> bool:
        try:
            shares = abs(float(position.get("shares", 0.0) or 0.0))
            price = float(position.get("current_price") or position.get("average_cost") or 0.0)
        except (TypeError, ValueError):
            return False
        return shares >= 1e-6 and shares * price >= cls.MIN_TRADABLE_POSITION_VALUE

    @classmethod
    def _get_positions(cls):
        if alpaca_service.is_configured():
            try:
                positions = alpaca_service.list_positions()
                if positions is not None:
                    tradable = []
                    for p in positions:
                        if not cls._is_meaningful_position(p):
                            logger.debug("Ignoring dust position %s (shares=%s)", p.get("symbol"), p.get("shares"))
                            continue
                        tradable.append({
                            "symbol": p["symbol"],
                            "shares": p["shares"],
                            "available_shares": p.get("available_shares", p["shares"]),
                            "average_cost": p["average_cost"],
                            "current_price": p["current_price"]
                        })
                    return tradable
            except Exception as exc:
                db.add_log("ERROR", f"Alpaca positions sync failed: {exc}")
                logger.error("Alpaca positions sync failed: %s", exc)
        return [p for p in db.get_positions() if cls._is_meaningful_position(p)]

    @classmethod
    def start(cls):
        if cls._thread and cls._thread.is_alive():
            logger.info("Bot is already running.")
            return True, None

        if Config.LIVE_TRADING and not Config.ALPACA_PAPER:
            msg = "Live autonomous execution is disabled by the paper-first safety policy."
            db.add_log("ERROR", msg)
            logger.error(msg)
            return False, msg
        
        db.init_db()

        # Check backtesting threshold safety gate
        if Config.GATED_BY_BACKTEST:
            runs = db.get_backtest_runs(limit=20)
            passed_gate = False
            for run in runs:
                if run.get("win_rate", 0.0) >= 45.0 and run.get("max_drawdown_pct", 100.0) <= 20.0:
                    passed_gate = True
                    break
            
            if not passed_gate:
                err_msg = ("Safety Gate active: Run a backtest first. "
                           "The bot requires at least one passing backtest run "
                           "(Win Rate ≥ 45% and Max Drawdown ≤ 20%). "
                           "Go to the Backtest Lab tab and click 'Execute Historical Replay'.")
                db.add_log("ERROR", err_msg)
                logger.error(err_msg)
                return False, err_msg

        Config.BOT_ACTIVE = True
        cls._stop_event.clear()
        cls._thread = threading.Thread(target=cls._loop, daemon=True)
        cls._thread.start()
        db.add_log("INFO", "Autonomous trading bot loop started.")
        if Config.LIVE_TRADING:
            db.add_log("WARNING", "Bot started in Live/Paper mode. Ensure local database positions align with your Alpaca account.")
        logger.info("Autonomous trading bot loop started.")
        return True, None
        
    @classmethod
    def stop(cls):
        if not cls._thread or not cls._thread.is_alive():
            logger.info("Bot is not running.")
            return False

        Config.BOT_ACTIVE = False
        cls._stop_event.set()
        autonomous_agent.record_stop()
        db.add_log("INFO", "Stopping autonomous trading bot loop...")
        logger.info("Stopping autonomous trading bot loop...")
        cls._thread = None
        return True

    @classmethod
    def autostart(cls):
        """Launch the agent without human intervention when enabled.

        If the backtest gate blocks startup and AUTO_BOOTSTRAP_BACKTEST is on,
        the agent first runs a backtest against its core symbols to satisfy the
        gate, then starts itself if the run passes.
        """
        if not Config.AUTONOMOUS_START:
            logger.info("Autonomous start disabled (AUTONOMOUS_START=false).")
            return False, "Autonomous start disabled."
        if cls.is_running():
            return True, None

        if Config.GATED_BY_BACKTEST:
            runs = db.get_backtest_runs(limit=20)
            passed = any(
                run.get("win_rate", 0.0) >= 45.0 and run.get("max_drawdown_pct", 100.0) <= 20.0
                for run in runs
            )
            if not passed and Config.AUTO_BOOTSTRAP_BACKTEST:
                db.add_log("INFO", "No passing backtest found. Autonomous agent is bootstrapping one.")
                logger.info("No passing backtest found. Autonomous agent is bootstrapping one.")
                try:
                    from backtest_runner import BacktestRunner
                    BacktestRunner.run(
                        Config.TRADING_SYMBOLS,
                        period="3mo",
                        interval="1d",
                        initial_cash=Config.INITIAL_BALANCE,
                    )
                except Exception as exc:
                    db.add_log("ERROR", f"Autonomous bootstrap backtest failed: {exc}")
                    logger.error("Autonomous bootstrap backtest failed: %s", exc)

        return cls.start()

    @classmethod
    def is_running(cls):
        return cls._thread is not None and cls._thread.is_alive()

    @classmethod
    def _loop(cls):
        consecutive_failures = 0
        while not cls._stop_event.is_set():
            try:
                cls.run_iteration()
                consecutive_failures = 0
                autonomous_agent.record_cycle(success=True)
            except Exception as e:
                consecutive_failures += 1
                err_msg = f"Error in bot loop: {str(e)}\n{traceback.format_exc()}"
                logger.error(err_msg)
                db.add_log("ERROR", err_msg[:500])
                autonomous_agent.record_cycle(success=False, error=str(e))

            # Adaptive cadence: volatility-adjusted interval with exponential
            # backoff after consecutive failures (capped at 1 hour).
            interval_seconds = autonomous_agent.suggested_sleep_seconds(consecutive_failures)
            elapsed = 0.0
            while elapsed < interval_seconds and not cls._stop_event.is_set():
                time.sleep(min(10, interval_seconds - elapsed))
                elapsed += 10

    @classmethod
    def run_iteration(cls, symbols=None):
        db.add_log("INFO", "Starting trading iteration...")
        logger.info("Starting trading iteration...")
        market_data_service.reset_loop_cache()

        portfolio = cls._get_portfolio()
        cash = portfolio["cash"]

        # 1. First run Risk Management / Stop Loss / Take Profit checks for all open positions
        positions = cls._get_positions()
        holdings_value = 0.0

        # Autonomous planning: the agent selects its own watchlist for this
        # cycle (core symbols + strongest opportunities + all held positions).
        if symbols is None:
            try:
                symbols = autonomous_agent.plan(held_symbols=[p["symbol"] for p in positions])
            except Exception as exc:
                db.add_log("ERROR", f"Autonomous market scan failed; using configured symbols: {exc}")
                logger.error("Autonomous market scan failed; using configured symbols: %s", exc)
                symbols = Config.TRADING_SYMBOLS
        db.add_log("INFO", f"Watchlist: {', '.join(symbols) if symbols else 'none'}")
        
        updated_cash = cash
        
        for pos in positions:
            symbol = pos["symbol"]
            shares = pos["shares"]
            avg_cost = pos["average_cost"]
            
            try:
                # Fetch latest price
                ticker = yf.Ticker(symbol)
                history = ticker.history(period="1d")
                if history.empty:
                    logger.warning(f"Could not fetch current price for {symbol} risk check.")
                    # Keep existing valuation
                    holdings_value += shares * avg_cost
                    continue

                current_price = float(history["Close"].iloc[-1])
                current_val = shares * current_price
                holdings_value += current_val

                # Compute ATR-based dynamic stop/take-profit thresholds
                try:
                    atr_features = market_data_service.build_features(symbol)
                    atr_pct = atr_features.atr / atr_features.price if atr_features.price > 0 else 0.0
                except Exception:
                    atr_pct = 0.0

                # Dynamic thresholds: at minimum the fixed Config percentages,
                # but wider for volatile assets to avoid whipsaw stops
                dynamic_stop_pct = max(Config.STOP_LOSS_PCT, atr_pct * 1.5)
                dynamic_take_pct = max(Config.TAKE_PROFIT_PCT, atr_pct * 2.2)

                # Check Stop Loss & Take Profit thresholds
                pnl_pct = (current_price - avg_cost) / avg_cost

                if pnl_pct <= -dynamic_stop_pct or pnl_pct >= dynamic_take_pct:
                    is_stop = pnl_pct <= -dynamic_stop_pct
                    reason = "Stop Loss" if is_stop else "Take Profit"
                    order_qty = cls._submit_exit_order(
                        symbol,
                        shares,
                        pos.get("available_shares", shares),
                        reason,
                    )
                    if order_qty <= 0:
                        # Exit already pending (shares reserved by open orders)
                        # or position is dust; nothing to do this cycle.
                        continue

                    proceeds = order_qty * current_price
                    updated_cash += proceeds
                    holdings_value -= proceeds
                    status = "STOP_LOSS_TRIGGERED" if is_stop else "TAKE_PROFIT_TRIGGERED"
                    db.add_order(symbol, "SELL", order_qty, current_price, status)
                    if is_stop:
                        msg = (f"RISK TRIGGER: Stop Loss hit for {symbol} at {current_price} "
                               f"({pnl_pct*100:.2f}%). Sell submitted for {order_qty} shares. "
                               f"(Dynamic threshold: -{dynamic_stop_pct*100:.1f}%)")
                        db.add_log("WARNING", msg)
                        logger.warning(msg)
                    else:
                        msg = (f"RISK TRIGGER: Take Profit hit for {symbol} at {current_price} "
                               f"(+{pnl_pct*100:.2f}%). Sell submitted for {order_qty} shares. "
                               f"(Dynamic threshold: +{dynamic_take_pct*100:.1f}%)")
                        db.add_log("INFO", msg)
                        logger.info(msg)
                    
            except Exception as e:
                logger.error(f"Error checking risk limits for {symbol}: {e}")

        # Save risk management updates
        if updated_cash != cash:
            db.save_portfolio_snapshot(updated_cash, holdings_value)
            cash = updated_cash

        # 2. Main analysis loop for each symbol
        for symbol in symbols:
            # Prevent operations if bot stopped during loop
            if cls._stop_event.is_set():
                break
                
            try:
                db.add_log("INFO", f"Analyzing symbol: {symbol}")
                logger.info(f"Analyzing symbol: {symbol}")
                
                features = market_data_service.build_features(symbol)
                if features.price <= 0:
                    err_msg = f"No historical data found for symbol {symbol}."
                    logger.warning(err_msg)
                    db.add_log("WARNING", err_msg)
                    continue

                current_price = features.price
                tech_data = features.model_dump()

                # Run pre-risk checks to see if we can skip LLM sentiment calls
                portfolio_data = cls._get_portfolio()
                positions_list = cls._get_positions()
                portfolio_data["open_positions"] = len(positions_list)
                
                from agent_engine import AgentTradingEngine
                from risk_manager import RiskManager
                
                portfolio_snap = AgentTradingEngine._portfolio_snapshot(portfolio_data)
                pos_dict = {p["symbol"]: p for p in positions_list}
                position_data = pos_dict.get(symbol, {"shares": 0.0, "average_cost": 0.0})
                position_snap = AgentTradingEngine._position_snapshot(symbol, position_data, features)
                
                skip_reason = RiskManager.should_skip_analysis(
                    symbol,
                    portfolio_snap,
                    position_snap,
                    recent_orders=db.get_orders(limit=20),
                    price=current_price
                )
                
                if skip_reason:
                    msg = f"Skipping LLM sentiment & trading decision for {symbol}: {skip_reason}"
                    db.add_log("INFO", msg)
                    logger.info(msg)
                    
                    # Log a HOLD decision in database directly, bypassing the LLM
                    db.add_decision(
                        symbol,
                        "HOLD",
                        0.0,
                        0.0,
                        tech_data,
                        skip_reason,
                        agent_trace={
                            "symbol": symbol,
                            "workflow": "skipped",
                            "stages": [{"agent": "RiskManagerAgent", "status": "SKIPPED", "summary": skip_reason}]
                        },
                        risk_status="REJECTED",
                        veto_reason=skip_reason
                    )
                    continue

                headlines = market_data_service.get_news_headlines(symbol)
                
                # Analyze sentiment
                sentiment_data = AIEngine.analyze_news_sentiment(symbol, headlines)
                
                # Portfolio context
                portfolio = cls._get_portfolio()
                portfolio["open_positions"] = len(cls._get_positions())
                cash = portfolio["cash"]
                portfolio_value = portfolio["total_value"]
                
                # Position context
                pos_list = cls._get_positions()
                pos_dict = {p["symbol"]: p for p in pos_list}
                position = pos_dict.get(symbol, {"shares": 0.0, "average_cost": 0.0})
                
                # Get trading decision
                decision_res = AIEngine.get_trading_decision(
                    symbol, tech_data, sentiment_data, portfolio, position, recent_orders=db.get_orders(limit=20)
                )
                agent_trace = AIEngine._last_agent_trace
                
                decision = decision_res["decision"]
                quantity = decision_res["quantity"]
                confidence = decision_res["confidence"]
                reasoning = decision_res["reasoning"]
                
                db.add_decision(
                    symbol,
                    decision,
                    confidence,
                    sentiment_data["sentiment_score"],
                    tech_data,
                    reasoning,
                    agent_trace=agent_trace,
                    risk_status=decision_res.get("risk_status"),
                    veto_reason=decision_res.get("veto_reason")
                )
                
                # --- Trade Execution Logic ---
                if Config.LIVE_TRADING:
                    # Alpaca Brokerage Execution
                    alpaca_client = cls._get_alpaca()
                    if decision == "BUY" and quantity * current_price > cash:
                        db.add_log("WARNING", f"Skipping Alpaca BUY for {symbol}; buying power ${cash:.2f} is below estimated cost ${quantity * current_price:.2f}.")
                        logger.warning("Skipping Alpaca BUY for %s due to insufficient buying power.", symbol)
                    elif alpaca_client and decision in ["BUY", "SELL"] and quantity > 0:
                        try:
                            side = "buy" if decision == "BUY" else "sell"
                            alpaca_symbol = symbol.replace("-USD", "")  # Alpaca uses crypto symbols without -USD suffix

                            # Alpaca requires integer qty for equities, but accepts fractional for crypto.
                            # Use notional (dollar amount) for BUY orders to handle fractional shares.
                            is_crypto = cls._is_crypto_symbol(symbol)
                            base_kwargs = {"symbol": alpaca_symbol, "side": side, "type": "market"}
                            if decision == "BUY" and not is_crypto:
                                # Use dollar-based notional to buy fractional shares via Alpaca
                                # Note: Alpaca requires time_in_force="day" for notional/fractional orders
                                notional = round(quantity * current_price, 2)
                                if notional >= 1.0:
                                    base_kwargs["notional"] = min(notional, cash)
                                    base_kwargs["time_in_force"] = "day"
                                    order = alpaca_client.submit_order(**base_kwargs)
                                    exec_qty = quantity  # track original for logging
                                else:
                                    db.add_log("WARNING", f"Notional ${notional:.2f} for {symbol} is below $1 minimum. Skipping.")
                                    continue
                            else:
                                # SELL or crypto: keep fractional quantities intact and
                                # never exceed shares not reserved by open orders.
                                # Alpaca requires DAY TIF for fractional equity orders.
                                available = float(position.get("available_shares", position["shares"]))
                                order_qty = cls._floor_fractional_qty(min(float(quantity), available))
                                if order_qty <= 0:
                                    if available < float(position["shares"]):
                                        db.add_log("INFO", f"Sell for {symbol} skipped: shares are reserved by open orders.")
                                    else:
                                        db.add_log("WARNING", f"Sell quantity for {symbol} is below Alpaca precision minimum. Skipping.")
                                    continue
                                base_kwargs["qty"] = order_qty
                                base_kwargs["time_in_force"] = cls._order_time_in_force(symbol, order_qty)
                                order = alpaca_client.submit_order(**base_kwargs)
                                exec_qty = order_qty

                            msg = f"Alpaca {side.upper()} order submitted for {exec_qty} {symbol}. Order ID: {order.id}"
                            db.add_log("INFO", msg)
                            logger.info(msg)
                            db.add_order(symbol, decision, exec_qty, current_price, "SUBMITTED")
                        except Exception as ae:
                            if "insufficient qty" in str(ae).lower():
                                # Race with an open order reserving these shares;
                                # it will retry next cycle once Alpaca updates.
                                logger.warning("Alpaca sell for %s skipped: %s", symbol, ae)
                                db.add_log("WARNING", f"Alpaca sell for {symbol} skipped: {ae}")
                            else:
                                logger.error(f"Alpaca trade execution failed: {ae}")
                                db.add_log("ERROR", f"Alpaca Error: {str(ae)}")
                    elif not alpaca_client:
                        logger.error("Alpaca client not initialized. Check API keys.")
                else:
                    # Local Simulated Paper Trading
                    if decision == "BUY" and quantity > 0:
                        total_cost = quantity * current_price
                        if cash >= total_cost:
                            # Update Portfolio Cash
                            new_cash = cash - total_cost
                            
                            # Update Position
                            curr_shares = position["shares"]
                            curr_avg_cost = position["average_cost"]
                            
                            new_shares = curr_shares + quantity
                            new_avg_cost = ((curr_shares * curr_avg_cost) + total_cost) / new_shares
                            
                            db.update_position(symbol, new_shares, new_avg_cost)
                            db.add_order(symbol, "BUY", quantity, current_price, "FILLED")
                            
                            # Recalculate holdings value
                            new_holdings = sum(
                                p["shares"] * (current_price if p["symbol"] == symbol else p.get("current_price", p["average_cost"]))
                                for p in db.get_positions()
                            )
                            db.save_portfolio_snapshot(new_cash, new_holdings)
                            
                            msg = f"BUY order executed: {quantity} shares of {symbol} at ${current_price:.2f}."
                            db.add_log("INFO", msg)
                            logger.info(msg)
                        else:
                            db.add_log("WARNING", f"Insufficient cash to execute BUY order for {symbol}. Needed ${total_cost:.2f}, had ${cash:.2f}")
                            
                    elif decision == "SELL" and quantity > 0:
                        curr_shares = position["shares"]
                        if curr_shares > 0:
                            sell_qty = min(quantity, curr_shares)
                            proceeds = sell_qty * current_price
                            new_cash = cash + proceeds
                            
                            new_shares = curr_shares - sell_qty
                            new_avg_cost = position["average_cost"] if new_shares > 0 else 0.0
                            
                            db.update_position(symbol, new_shares, new_avg_cost)
                            db.add_order(symbol, "SELL", sell_qty, current_price, "FILLED")
                            
                            # Recalculate holdings value
                            new_holdings = sum(
                                p["shares"] * (current_price if p["symbol"] == symbol else p.get("current_price", p["average_cost"]))
                                for p in db.get_positions()
                            )
                            db.save_portfolio_snapshot(new_cash, new_holdings)
                            
                            msg = f"SELL order executed: {sell_qty} shares of {symbol} at ${current_price:.2f}."
                            db.add_log("INFO", msg)
                            logger.info(msg)
                        else:
                            db.add_log("WARNING", f"Attempted to SELL {symbol} but owned 0 shares.")

                    else: # HOLD or quantity is 0
                        logger.info(f"Decision for {symbol}: HOLD. Reasoning: {reasoning[:100]}...")
                    
            except Exception as e:
                err_msg = f"Error processing {symbol}: {str(e)}\n{traceback.format_exc()}"
                logger.error(err_msg)
                db.add_log("ERROR", err_msg[:500])
                
        # 3. Save final snapshot of the current state at the end of iteration
        try:
            positions = cls._get_positions()
            current_holdings_val = 0.0
            portfolio = cls._get_portfolio()
            for p in positions:
                ticker = yf.Ticker(p["symbol"])
                history = ticker.history(period="1d")
                if not history.empty:
                    current_holdings_val += p["shares"] * float(history["Close"].iloc[-1])
                else:
                    current_holdings_val += p["shares"] * p["average_cost"]
            db.save_portfolio_snapshot(portfolio["cash"], current_holdings_val)
        except Exception as e:
            logger.error(f"Error finishing iteration snapshot: {e}")
            
        db.add_log("INFO", "Trading iteration completed.")
        logger.info("Trading iteration completed.")
