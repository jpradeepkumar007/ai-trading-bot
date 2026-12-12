import os
import json
import logging
from groq import Groq
from config import Config
from agent_engine import AgentTradingEngine

logger = logging.getLogger("ai_engine")

class AIEngine:
    _client = None
    _last_agent_trace = None
    
    @classmethod
    def setup(cls):
        if cls._client is None:
            api_key = Config.GROQ_API_KEY
            if api_key:
                try:
                    cls._client = Groq(api_key=api_key)
                    logger.info("Groq API successfully configured.")
                except Exception as e:
                    logger.error(f"Failed to configure Groq API: {e}")
            else:
                logger.warning("GROQ_API_KEY not found. Operating in quantitative-fallback mode.")

    # ── Domain-specific sentiment word lists with intensity weights ──────────
    _POSITIVE_STRONG: dict[str, float] = {
        "surge": 1.0, "soar": 1.0, "skyrocket": 1.0, "boom": 1.0,
        "record profit": 1.0, "record high": 1.0, "all-time high": 1.0,
        "upgrade": 0.9, "outperform": 0.9, "beat expectations": 0.9,
        "exceed": 0.85, "breakout": 0.85, "rally": 0.8, "bullish": 0.8,
    }
    _POSITIVE_MODERATE: dict[str, float] = {
        "growth": 0.7, "profit": 0.7, "gain": 0.65, "positive": 0.6,
        "strong": 0.6, "higher": 0.55, "rise": 0.55, "up": 0.5,
        "buy": 0.5, "increase": 0.55, "expansion": 0.6, "momentum": 0.6,
        "confidence": 0.55, "optimistic": 0.65, "favorable": 0.6,
        "innovation": 0.55, "partnership": 0.5, "approval": 0.5,
        "dividend": 0.6, "buyback": 0.65, "upward": 0.55,
    }
    _POSITIVE_MILD: dict[str, float] = {
        "recovery": 0.4, "stable": 0.35, "improve": 0.45, "progress": 0.4,
        "opportunity": 0.4, "potential": 0.3, "sustainable": 0.35,
        "ahead": 0.3, "green": 0.3, "beat": 0.45,
    }

    _NEGATIVE_STRONG: dict[str, float] = {
        "plunge": -1.0, "crash": -1.0, "collapse": -1.0, "downgrade": -1.0,
        "bankrupt": -1.0, "liquidation": -1.0, "investigation": -0.9,
        "lawsuit": -0.9, "subpoena": -0.9, "breach": -0.85,
        "recall": -0.8, "sell-off": -0.85, "freefall": -1.0,
        "worst": -0.8, "crisis": -0.9, "bearish": -0.8,
    }
    _NEGATIVE_MODERATE: dict[str, float] = {
        "loss": -0.7, "decline": -0.65, "fall": -0.6, "drop": -0.6,
        "miss": -0.6, "weak": -0.55, "down": -0.5, "sell": -0.5,
        "cut": -0.55, "below": -0.5, "slowdown": -0.6, "uncertainty": -0.55,
        "volatile": -0.5, "risk": -0.5, "debt": -0.55, "layoff": -0.65,
        "recession": -0.7, "inflation": -0.5, "tariff": -0.5,
        "pressure": -0.5, "struggle": -0.55,
    }
    _NEGATIVE_MILD: dict[str, float] = {
        "concern": -0.4, "caution": -0.35, "mixed": -0.3, "flat": -0.2,
        "uncertain": -0.4, "delay": -0.4, "challenge": -0.4,
        "regulation": -0.3, "scrutiny": -0.4, "probe": -0.45,
        "resist": -0.35, "lower": -0.4, "reduce": -0.35,
    }

    # True logical negators only — sentiment words like "miss"/"downside" must not
    # appear here or they flip the polarity of nearby negative words ("miss ...
    # downgrade" would read as positive).
    _NEGATION_WORDS = {"not", "no", "nor", "never", "neither", "lack", "without", "slower", "less", "unlikely"}
    _NEGATION_WINDOW = 3  # look back up to 3 words for a negation

    @classmethod
    def _build_word_map(cls) -> dict[str, float]:
        """Merge all word lists into one map: word → sentiment weight."""
        w = {}
        w.update(cls._POSITIVE_STRONG)
        w.update(cls._POSITIVE_MODERATE)
        w.update(cls._POSITIVE_MILD)
        w.update(cls._NEGATIVE_STRONG)
        w.update(cls._NEGATIVE_MODERATE)
        w.update(cls._NEGATIVE_MILD)
        return w

    @classmethod
    def _score_headline(cls, headline: str) -> float:
        """
        Score a single headline by finding known sentiment words, applying
        intensity weights, and flipping polarity when negated.
        """
        text = headline.lower()
        word_map = cls._build_word_map()
        words = text.split()
        total = 0.0
        count = 0

        for i, word in enumerate(words):
            # Check multi-word phrases first
            phrase_found = False
            for phrase_len in (3, 2):
                if i + phrase_len <= len(words):
                    phrase = " ".join(words[i:i+phrase_len])
                    if phrase in word_map:
                        weight = word_map[phrase]
                        # Check if negated (look back up to NEGATION_WINDOW words)
                        negated = any(
                            words[j] in cls._NEGATION_WORDS
                            for j in range(max(0, i - cls._NEGATION_WINDOW), i)
                        )
                        total += -weight if negated else weight
                        count += 1
                        phrase_found = True
                        break
            if phrase_found:
                continue

            # Single word match
            if word in word_map:
                weight = word_map[word]
                negated = any(
                    words[j] in cls._NEGATION_WORDS
                    for j in range(max(0, i - cls._NEGATION_WINDOW), i)
                )
                total += -weight if negated else weight
                count += 1

        return total / count if count > 0 else 0.0

    @classmethod
    def _fallback_news_sentiment(cls, headlines: list[str]) -> dict:
        """
        Enhanced domain-specific keyword sentiment analysis.

        Features:
        - 60+ financial terms with intensity weights (vs. 24 equal-weight words before)
        - Per-headline scoring with averaged results (vs. aggregate text scan)
        - Negation detection within a 3-word window (e.g. "not bullish" → negative)
        - Multi-word phrase matching (e.g. "record profit", "sell-off")
        - Positive/negative/neutral distribution in summary
        """
        if not headlines:
            return {"sentiment_score": 0.0, "summary": "No recent news headlines available."}

        scores = []
        positives = negatives = neutrals = 0

        for hl in headlines:
            s = cls._score_headline(hl)
            scores.append(s)
            if s > 0.15:
                positives += 1
            elif s < -0.15:
                negatives += 1
            else:
                neutrals += 1

        avg_score = sum(scores) / len(scores) if scores else 0.0

        # Build a richer summary
        distribution = f"{positives} positive, {negatives} negative, {neutrals} neutral"
        if not any(scores):
            summary = f"[Fallback] Analyzed {len(headlines)} headlines — all scored neutral. {distribution}."
        elif positives > negatives and avg_score > 0.3:
            summary = f"[Fallback] Predominantly positive tone across {len(headlines)} headlines. {distribution}."
        elif negatives > positives and avg_score < -0.3:
            summary = f"[Fallback] Predominantly negative tone across {len(headlines)} headlines. {distribution}."
        else:
            summary = f"[Fallback] Mixed tone in {len(headlines)} headlines. {distribution}. Net score: {avg_score:+.2f}."

        return {
            "sentiment_score": round(avg_score, 2),
            "summary": summary,
        }

    @classmethod
    def _fallback_trading_decision(cls, symbol: str, tech_data: dict, sentiment_data: dict, portfolio: dict, position: dict, base_reasoning: str) -> dict:
        """
        Fallback RSI & MACD quantitative rules if Groq is not configured or fails.
        """
        price = tech_data.get("price", 0.0)
        rsi = tech_data.get("rsi", 50.0)
        macd = tech_data.get("macd", 0.0)
        macd_signal = tech_data.get("macd_signal", 0.0)
        cash = portfolio.get("cash", Config.INITIAL_BALANCE)
        shares = position.get("shares", 0.0)
        avg_cost = position.get("average_cost", 0.0)
        
        decision = "HOLD"
        reasoning = base_reasoning
        quantity = 0.0
        stop_loss = 0.0
        take_profit = 0.0
        
        if price <= 0:
            return {"decision": "HOLD", "quantity": 0.0, "confidence": 0.0, "stop_loss": 0.0, "take_profit": 0.0, "reasoning": "Invalid price"}
        
        # Risk limits check: Stop loss & Take profit
        if shares > 0:
            unrealized_pnl_pct = (price - avg_cost) / avg_cost
            if unrealized_pnl_pct <= -Config.STOP_LOSS_PCT:
                decision = "SELL"
                quantity = shares
                reasoning += f"Risk Management: Stop Loss triggered at {unrealized_pnl_pct*100:.2f}% (Limit: -{Config.STOP_LOSS_PCT*100}%)."
                return {"decision": decision, "quantity": quantity, "confidence": 0.95, "stop_loss": 0.0, "take_profit": 0.0, "reasoning": reasoning}
            elif unrealized_pnl_pct >= Config.TAKE_PROFIT_PCT:
                decision = "SELL"
                quantity = shares
                reasoning += f"Risk Management: Take Profit triggered at {unrealized_pnl_pct*100:.2f}% (Limit: {Config.TAKE_PROFIT_PCT*100}%)."
                return {"decision": decision, "quantity": quantity, "confidence": 0.95, "stop_loss": 0.0, "take_profit": 0.0, "reasoning": reasoning}

        # Technical triggers
        sentiment_score = sentiment_data.get("sentiment_score", 0.0)
        if rsi < 35 or (rsi < 45 and macd > macd_signal):
            if cash > price:
                decision = "BUY"
                # Spend up to 10% of cash on this trade
                buy_power = cash * 0.10
                quantity = round(buy_power / price, 4)
                if quantity == 0 and cash >= price:
                    quantity = 1.0
                stop_loss = round(price * (1 - Config.STOP_LOSS_PCT), 2)
                take_profit = round(price * (1 + Config.TAKE_PROFIT_PCT), 2)
                reasoning += f"TA Buy Signal: RSI={rsi:.1f} is low (oversold threshold) and MACD is constructive. Sentiment score={sentiment_score:.2f}."
        elif rsi > 65 or (rsi > 55 and macd < macd_signal):
            if shares > 0:
                decision = "SELL"
                quantity = shares
                reasoning += f"TA Sell Signal: RSI={rsi:.1f} is high (overbought threshold) and MACD is turning down."
        
        if decision == "HOLD":
            reasoning += f"Indicators neutral. RSI={rsi:.1f}, MACD={macd:.4f}, Signal={macd_signal:.4f}."
            
        return {
            "decision": decision,
            "quantity": float(quantity),
            "confidence": 0.70,
            "stop_loss": stop_loss,
            "take_profit": take_profit,
            "reasoning": reasoning
        }

    @classmethod
    def analyze_news_sentiment(cls, symbol: str, headlines: list[str]) -> dict:
        """
        Analyze news headlines to determine sentiment.
        Returns: {"sentiment_score": float, "summary": str}
        """
        cls.setup()
        
        if not headlines:
            return {"sentiment_score": 0.0, "summary": "No recent news headlines available."}
            
        if cls._client is None:
            return cls._fallback_news_sentiment(headlines)

        try:
            prompt = f"""You are a financial sentiment analyst. Analyze the following news headlines for {symbol} and produce a sentiment score.

Rules:
- Score from -1.0 (extremely bearish) to +1.0 (extremely bullish)
- 0.0 = neutral / mixed / no material impact
- Weigh strong signals (earnings beat/miss, analyst upgrades/downgrades, regulatory actions) more heavily than routine coverage
- Consider guidance language (outlook, forecast, forward guidance)
- Consider macro context (interest rates, sector trends, competitive landscape)
- Account for hedging (e.g. "concerns remain despite growth" => slightly positive, not strongly positive)
- If the news is mixed, lean toward the net material impact

Headlines for {symbol}:
{chr(10).join(['- ' + h for h in headlines])}

Return ONLY valid JSON:
{{
    "sentiment_score": float,
    "summary": "string — one sentence explaining the primary driver(s) for the score"
}}"""
            
            response = cls._client.chat.completions.create(
                # model="llama-3.3-70b-versatile",
                # model="llama-3.1-8b-instant",
                model="qwen/qwen3.8-27b",
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"}
            )
            
            data = json.loads(response.choices[0].message.content)
            return {
                "sentiment_score": float(data.get("sentiment_score", 0.0)),
                "summary": str(data.get("summary", "Analyzed recent headlines successfully."))
            }
        except Exception as e:
            logger.error(f"Groq news sentiment analysis failed: {e}")
            fallback = cls._fallback_news_sentiment(headlines)
            fallback["summary"] = f"Groq sentiment failed: {str(e)}. Fallback: " + fallback["summary"]
            return fallback

    @classmethod
    def get_trading_decision(cls, symbol: str, tech_data: dict, sentiment_data: dict, portfolio: dict, position: dict, recent_orders: list[dict] | None = None) -> dict:
        """
        Make an autonomous trading decision via the agentic workflow.
        """
        try:
            decision, trace = AgentTradingEngine.decide(symbol, tech_data, sentiment_data, portfolio, position, recent_orders=recent_orders)
            cls._last_agent_trace = trace
            return decision
        except Exception as e:
            logger.error(f"Agentic trading decision failed: {e}")
            cls._last_agent_trace = None
            fallback = cls._fallback_trading_decision(
                symbol, tech_data, sentiment_data, portfolio, position,
                f"Agent workflow failed: {str(e)}. Quantitative Fallback active. "
            )
            
            # Ensure fallback decision is run through the RiskManager for safety
            try:
                from risk_manager import RiskManager
                from schemas import AgentDecision, MarketFeatures
                
                market_features = tech_data if isinstance(tech_data, MarketFeatures) else MarketFeatures(symbol=symbol, **{k: v for k, v in tech_data.items() if k != "symbol"})
                portfolio_snap = AgentTradingEngine._portfolio_snapshot(portfolio)
                position_snap = AgentTradingEngine._position_snapshot(symbol, position, market_features)
                
                proposed = AgentDecision(
                    symbol=symbol,
                    decision=fallback["decision"],
                    quantity=fallback["quantity"],
                    confidence=fallback["confidence"],
                    entry_price=market_features.price,
                    stop_loss=fallback["stop_loss"],
                    take_profit=fallback["take_profit"],
                    risk_reward=0.0,
                    agents_used=["FallbackRuleEngine"],
                    rationale=fallback["reasoning"],
                    risk_status="PENDING",
                )
                
                verdict = RiskManager.evaluate(proposed, market_features, portfolio_snap, position_snap, recent_orders or [])
                if verdict.status == "REJECTED":
                    proposed.decision = "HOLD"
                    proposed.quantity = 0.0
                    proposed.veto_reason = verdict.reason
                else:
                    proposed.quantity = verdict.adjusted_quantity
                    proposed.veto_reason = verdict.reason
                proposed.risk_status = verdict.status
                
                return proposed.legacy_dict()
            except Exception as re:
                logger.error(f"Risk evaluation on fallback decision failed: {re}")
                # CRITICAL SAFETY FIX: When risk evaluation itself fails,
                # default to HOLD with REJECTED status — never allow a trade
                # to bypass risk checks due to an evaluation error.
                fallback["decision"] = "HOLD"
                fallback["quantity"] = 0.0
                fallback["confidence"] = 0.0
                fallback["stop_loss"] = 0.0
                fallback["take_profit"] = 0.0
                fallback["risk_status"] = "REJECTED"
                fallback["agents_used"] = ["FallbackRuleEngine"]
                fallback["veto_reason"] = f"Risk evaluation error — trade blocked by safety default: {str(re)}"
                fallback["reasoning"] = f"Risk evaluation error: {str(re)}. Trade blocked by safety default."
                return fallback
