import logging
from datetime import datetime

from config import Config

try:
    import alpaca_trade_api as alpaca
    HAS_ALPACA = True
except ImportError:
    HAS_ALPACA = False

logger = logging.getLogger("trading_bot.alpaca")

_alpaca_client = None
_client_signature = None


def _as_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _attr(obj, name, default=None):
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def is_configured():
    return HAS_ALPACA and bool(Config.ALPACA_API_KEY and Config.ALPACA_API_SECRET)


def reset_client():
    global _alpaca_client, _client_signature
    _alpaca_client = None
    _client_signature = None


def get_client():
    global _alpaca_client, _client_signature

    if not HAS_ALPACA:
        logger.warning("alpaca-trade-api is not installed.")
        return None

    if not Config.ALPACA_API_KEY or not Config.ALPACA_API_SECRET:
        return None

    signature = (Config.ALPACA_API_KEY, Config.ALPACA_API_SECRET, Config.ALPACA_PAPER)
    if _alpaca_client is None or _client_signature != signature:
        base_url = "https://paper-api.alpaca.markets" if Config.ALPACA_PAPER else "https://api.alpaca.markets"
        _alpaca_client = alpaca.REST(
            Config.ALPACA_API_KEY,
            Config.ALPACA_API_SECRET,
            base_url=base_url
        )
        _client_signature = signature
        logger.info("Alpaca %s client initialized.", "Paper" if Config.ALPACA_PAPER else "Live")

    return _alpaca_client


def get_account_snapshot(include_history=True):
    client = get_client()
    if not client:
        return None

    account = client.get_account()
    cash = _as_float(_attr(account, "cash"))
    buying_power = _as_float(_attr(account, "buying_power"), cash)
    equity = _as_float(_attr(account, "equity"))
    last_equity = _as_float(_attr(account, "last_equity"), equity)
    long_market_value = _as_float(_attr(account, "long_market_value"))
    short_market_value = _as_float(_attr(account, "short_market_value"))
    holdings_value = long_market_value + short_market_value

    history = []
    if include_history:
        try:
            portfolio_history = client.get_portfolio_history(period="1D", timeframe="5Min")
            timestamps = _attr(portfolio_history, "timestamp", []) or []
            equity_points = _attr(portfolio_history, "equity", []) or []
            history = [
                {
                    "timestamp": datetime.fromtimestamp(ts).isoformat(),
                    "total_value": _as_float(value)
                }
                for ts, value in zip(timestamps, equity_points)
                if value is not None
            ]
        except Exception as exc:
            logger.warning("Could not fetch Alpaca portfolio history: %s", exc)

    if not history:
        history = [{"timestamp": datetime.now().isoformat(), "total_value": equity}]

    return {
        "cash": buying_power,
        "alpaca_cash": cash,
        "buying_power": buying_power,
        "holdings_value": holdings_value,
        "total_value": equity,
        "last_equity": last_equity,
        "daily_change": equity - last_equity,
        "trading_blocked": bool(_attr(account, "trading_blocked", False)),
        "account_blocked": bool(_attr(account, "account_blocked", False)),
        "source": "alpaca",
        "history": history
    }


def list_positions():
    client = get_client()
    if not client:
        return None

    positions = []
    for position in client.list_positions():
        qty = _as_float(_attr(position, "qty"))
        # qty_available excludes shares reserved by open sell orders; trying to
        # sell the full qty then fails with "insufficient qty available".
        qty_available = _as_float(_attr(position, "qty_available"), qty)
        avg_cost = _as_float(_attr(position, "avg_entry_price"))
        current_price = _as_float(_attr(position, "current_price"), avg_cost)
        market_value = _as_float(_attr(position, "market_value"), qty * current_price)
        pnl = _as_float(_attr(position, "unrealized_pl"))
        pnl_pct = _as_float(_attr(position, "unrealized_plpc")) * 100

        positions.append({
            "symbol": _attr(position, "symbol", ""),
            "shares": qty,
            "available_shares": qty_available,
            "average_cost": avg_cost,
            "current_price": round(current_price, 2),
            "market_value": round(market_value, 2),
            "pnl": round(pnl, 2),
            "pnl_pct": round(pnl_pct, 2)
        })

    return positions


def list_orders(limit=50):
    client = get_client()
    if not client:
        return None

    orders = []
    for order in client.list_orders(status="all", limit=limit, direction="desc"):
        timestamp = _attr(order, "submitted_at") or _attr(order, "created_at")
        price = (
            _attr(order, "filled_avg_price")
            or _attr(order, "limit_price")
            or _attr(order, "stop_price")
            or 0
        )
        orders.append({
            "timestamp": timestamp.isoformat() if hasattr(timestamp, "isoformat") else str(timestamp),
            "symbol": _attr(order, "symbol", ""),
            "side": str(_attr(order, "side", "")).upper(),
            "qty": _as_float(_attr(order, "qty")),
            "price": _as_float(price),
            "status": str(_attr(order, "status", "")).upper()
        })

    return orders
