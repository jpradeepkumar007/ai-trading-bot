import logging
import xml.etree.ElementTree as ET
from typing import Optional

import pandas as pd
import yfinance as yf
from ta.momentum import RSIIndicator
from ta.trend import EMAIndicator, MACD
from ta.volatility import AverageTrueRange

try:
    import requests
    HAS_REQUESTS = True
except ImportError:
    HAS_REQUESTS = False

from schemas import MarketFeatures, SentimentSnapshot

logger = logging.getLogger("trading_bot.market_data")


def _parse_rss_entries(xml_text: str, limit: int) -> list[tuple[str, str]]:
    """Parse RSS/Atom XML into (title, description) pairs.

    Yahoo and Google News feeds return XML. Parsing them with an HTML parser
    triggers XMLParsedAsHTMLWarning and can mangle the markup, so use the
    stdlib XML parser instead (no lxml dependency needed).
    """
    entries: list[tuple[str, str]] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return entries

    def _local_name(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    def _child_text(node, *names: str) -> str:
        for child in node:
            if _local_name(child.tag) in names:
                return (child.text or "").strip()
        return ""

    for node in root.iter():
        if _local_name(node.tag) not in ("item", "entry"):
            continue
        title = _child_text(node, "title")
        description = _child_text(node, "description", "summary", "content")
        if title or description:
            entries.append((title, description))
        if len(entries) >= limit:
            break
    return entries


class BaseDataProvider:
    def fetch_bars(self, symbol: str, period: str, interval: str) -> pd.DataFrame:
        raise NotImplementedError

    def fetch_news_headlines(self, symbol: str, limit: int) -> list[str]:
        raise NotImplementedError


class YFinanceProvider(BaseDataProvider):
    def fetch_bars(self, symbol: str, period: str, interval: str) -> pd.DataFrame:
        ticker = yf.Ticker(symbol)
        df = ticker.history(period=period, interval=interval)
        if df.empty and interval != "1h":
            df = ticker.history(period="1mo", interval="1h")
        return df

    def fetch_batch_bars(self, symbols: list[str], period: str, interval: str) -> dict[str, pd.DataFrame]:
        """Fetch bars for many symbols in one batched yfinance request."""
        if not symbols:
            return {}
        try:
            data = yf.download(
                tickers=list(symbols),
                period=period,
                interval=interval,
                group_by="ticker",
                auto_adjust=False,
                progress=False,
                threads=True,
            )
        except Exception as exc:
            logger.debug("Batch download failed for %d symbols: %s", len(symbols), exc)
            return {}
        if data is None or data.empty:
            return {}

        frames: dict[str, pd.DataFrame] = {}
        if isinstance(data.columns, pd.MultiIndex):
            for symbol in symbols:
                try:
                    frame = data[symbol].dropna(how="all")
                except KeyError:
                    continue
                if not frame.empty:
                    frames[symbol] = frame
        elif len(symbols) == 1:
            frames[symbols[0]] = data.dropna(how="all")
        return frames

    def fetch_news_headlines(self, symbol: str, limit: int) -> list[str]:
        """Fetch news headlines from multiple sources with fallbacks."""
        headlines: list[str] = []
        seen: set[str] = set()

        def _dedup_and_add(items: list[str]) -> None:
            for h in items:
                h_norm = h.lower().strip().rstrip(".!")
                if h_norm not in seen and len(h_norm) > 10:
                    seen.add(h_norm)
                    headlines.append(h)

        # 1. Try yfinance's .news attribute (primary source)
        try:
            ticker = yf.Ticker(symbol)
            news_items = ticker.news or []
            for item in news_items[:limit]:
                title = item.get("title", "")
                if title:
                    _dedup_and_add([title])
                desc = (item.get("description", "") or item.get("summary", "") or item.get("text", ""))
                if desc and desc != title and len(desc) > 20:
                    _dedup_and_add([desc])
        except Exception as exc:
            # Yahoo Finance being down is a known transient outage, not a code
            # problem — log quietly and let the RSS fallbacks take over.
            if "CURRENTLY DOWN" in str(exc).upper() or "503" in str(exc):
                logger.debug("Yahoo Finance unavailable for %s news: %s", symbol, exc)
            else:
                logger.warning("Failed to fetch yfinance news for %s: %s", symbol, exc)

        # 2. If yfinance returned very few headlines, try ticker.info
        if len(headlines) < 5:
            try:
                info = yf.Ticker(symbol).info or {}
                longform = info.get("newsLongform", []) or info.get("news", []) or []
                if isinstance(longform, list):
                    for item in longform:
                        if isinstance(item, dict):
                            for key in ("title", "headline", "summary", "description"):
                                val = item.get(key, "")
                                if val:
                                    _dedup_and_add([val])
            except Exception:
                pass

        # 3. RSS/Fallback: try Yahoo Finance RSS feed as secondary source
        if len(headlines) < limit and HAS_REQUESTS:
            rss_urls = [
                f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={symbol}&region=US&lang=en-US",
                f"https://finance.yahoo.com/rss/headline?s={symbol}",
            ]
            for rss_url in rss_urls:
                if len(headlines) >= limit:
                    break
                try:
                    resp = requests.get(rss_url, timeout=5, headers={"User-Agent": "Mozilla/5.0"})
                    if resp.status_code != 200:
                        continue
                    for title, desc in _parse_rss_entries(resp.text, limit):
                        if title:
                            _dedup_and_add([title])
                        if desc and desc != title and len(desc) > 20:
                            _dedup_and_add([desc[:500]])
                except Exception as exc:
                    logger.debug("RSS feed failed for %s: %s", symbol, exc)

        # 4. Last resort: try Google News RSS for broader coverage
        if len(headlines) < 3 and HAS_REQUESTS:
            try:
                google_url = f"https://news.google.com/rss/search?q={symbol}+stock&hl=en-US&gl=US&ceid=US:en"
                resp = requests.get(google_url, timeout=5, headers={"User-Agent": "Mozilla/5.0"})
                if resp.status_code == 200:
                    for title, _desc in _parse_rss_entries(resp.text, limit):
                        if title:
                            _dedup_and_add([title])
            except Exception:
                pass

        return headlines[:limit]


class MarketDataService:
    def __init__(self, provider: Optional[BaseDataProvider] = None):
        self._provider = provider or YFinanceProvider()
        self._bars_cache: dict[tuple[str, str, str], pd.DataFrame] = {}
        self._news_cache: dict[str, list[str]] = {}

    def set_provider(self, provider: BaseDataProvider):
        self._provider = provider
        self.reset_loop_cache()

    def reset_loop_cache(self):
        self._bars_cache.clear()
        self._news_cache.clear()

    def get_bars(self, symbol: str, period: str = "5d", interval: str = "5m") -> pd.DataFrame:
        key = (symbol, period, interval)
        if key not in self._bars_cache:
            self._bars_cache[key] = self._provider.fetch_bars(symbol, period, interval)
        return self._bars_cache[key]

    def prefetch_bars(self, symbols: list[str], period: str = "5d", interval: str = "5m") -> None:
        """Warm the bars cache for many symbols in one batched request (best effort)."""
        pending = [s for s in symbols if (s, period, interval) not in self._bars_cache]
        if not pending:
            return
        fetch_batch = getattr(self._provider, "fetch_batch_bars", None)
        if not callable(fetch_batch):
            return
        try:
            frames = fetch_batch(pending, period, interval) or {}
        except Exception as exc:
            logger.debug("Batch prefetch failed: %s", exc)
            return
        for symbol, frame in frames.items():
            if frame is not None and not frame.empty:
                self._bars_cache[(symbol, period, interval)] = frame

    def get_news_headlines(self, symbol: str, limit: int = 20) -> list[str]:
        if symbol not in self._news_cache:
            self._news_cache[symbol] = self._provider.fetch_news_headlines(symbol, limit)
        return self._news_cache[symbol]

    def build_features(self, symbol: str, bars: Optional[pd.DataFrame] = None) -> MarketFeatures:
        df = bars if bars is not None else self.get_bars(symbol)
        if df.empty:
            return MarketFeatures(symbol=symbol)

        if len(df) < 30:
            logger.warning("Limited market data for %s: only %s bars.", symbol, len(df))

        close = df["Close"]
        high = df["High"]
        low = df["Low"]
        volume = df["Volume"] if "Volume" in df else pd.Series([0] * len(df), index=df.index)
        price = float(close.iloc[-1])

        rsi_series = RSIIndicator(close=close, window=14).rsi()
        rsi_now = float(rsi_series.iloc[-1]) if not pd.isna(rsi_series.iloc[-1]) else 50.0
        rsi_prev = float(rsi_series.iloc[-2]) if len(rsi_series) > 1 and not pd.isna(rsi_series.iloc[-2]) else rsi_now
        macd_obj = MACD(close=close)
        macd_series = macd_obj.macd()
        macd_signal_series = macd_obj.macd_signal()
        ema_20 = EMAIndicator(close=close, window=20).ema_indicator()
        ema_50 = EMAIndicator(close=close, window=50).ema_indicator()
        atr_series = AverageTrueRange(high=high, low=low, close=close, window=14).average_true_range()

        recent = df.tail(min(30, len(df)))
        return MarketFeatures(
            symbol=symbol,
            price=price,
            rsi=rsi_now,
            rsi_trend="rising" if rsi_now > rsi_prev else "falling" if rsi_now < rsi_prev else "flat",
            macd=float(macd_series.iloc[-1]) if not pd.isna(macd_series.iloc[-1]) else 0.0,
            macd_signal=float(macd_signal_series.iloc[-1]) if not pd.isna(macd_signal_series.iloc[-1]) else 0.0,
            sma_20=float(ema_20.iloc[-1]) if not pd.isna(ema_20.iloc[-1]) else price,
            ema_50=float(ema_50.iloc[-1]) if not pd.isna(ema_50.iloc[-1]) else price,
            high_24h=float(recent["High"].max()),
            low_24h=float(recent["Low"].min()),
            atr=float(atr_series.iloc[-1]) if not pd.isna(atr_series.iloc[-1]) else 0.0,
            volume=float(volume.iloc[-1]) if len(volume) else 0.0,
            avg_volume=float(volume.tail(min(30, len(volume))).mean()) if len(volume) else 0.0,
            daily_trend="BULLISH" if price >= float(ema_50.iloc[-1]) else "BEARISH",
        )

    def build_sentiment_snapshot(self, symbol: str, sentiment: dict) -> SentimentSnapshot:
        return SentimentSnapshot(
            sentiment_score=float(sentiment.get("sentiment_score", 0.0)),
            summary=str(sentiment.get("summary", "No recent news headlines available.")),
            headlines=self.get_news_headlines(symbol),
        )


market_data_service = MarketDataService()
