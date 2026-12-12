import sqlite3
import json
from datetime import datetime
from config import Config

def get_db_connection():
    conn = sqlite3.connect(Config.DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # Portfolio snapshots
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS portfolio (
        timestamp TEXT NOT NULL,
        cash REAL NOT NULL,
        holdings_value REAL NOT NULL,
        total_value REAL NOT NULL
    )
    """)
    
    # Active positions
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS positions (
        symbol TEXT PRIMARY KEY,
        shares REAL NOT NULL,
        average_cost REAL NOT NULL
    )
    """)
    
    # Executed orders
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TEXT NOT NULL,
        symbol TEXT NOT NULL,
        side TEXT NOT NULL,
        qty REAL NOT NULL,
        price REAL NOT NULL,
        status TEXT NOT NULL
    )
    """)
    
    # AI Decisions & Reasoning
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS decisions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TEXT NOT NULL,
        symbol TEXT NOT NULL,
        decision TEXT NOT NULL,
        confidence REAL NOT NULL,
        sentiment_score REAL NOT NULL,
        technical_data TEXT NOT NULL,
        reasoning TEXT NOT NULL
    )
    """)
    _ensure_column(cursor, "decisions", "agent_trace", "TEXT")
    _ensure_column(cursor, "decisions", "risk_status", "TEXT")
    _ensure_column(cursor, "decisions", "veto_reason", "TEXT")

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS backtest_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TEXT NOT NULL,
        symbols TEXT NOT NULL,
        period TEXT NOT NULL,
        trades INTEGER NOT NULL,
        wins INTEGER NOT NULL,
        losses INTEGER NOT NULL,
        win_rate REAL NOT NULL,
        total_return_pct REAL NOT NULL,
        max_drawdown_pct REAL NOT NULL,
        average_trade_return_pct REAL NOT NULL,
        rejected_trades INTEGER NOT NULL,
        summary TEXT NOT NULL
    )
    """)
    _ensure_column(cursor, "backtest_runs", "sharpe_ratio", "REAL DEFAULT 0.0")
    
    # Application logs
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TEXT NOT NULL,
        level TEXT NOT NULL,
        message TEXT NOT NULL
    )
    """)

    # Autonomous agent memory (watchlist, learning state, scan summaries)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS agent_state (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """)

    # Seed initial portfolio if empty
    cursor.execute("SELECT COUNT(*) FROM portfolio")
    if cursor.fetchone()[0] == 0:
        cursor.execute(
            "INSERT INTO portfolio (timestamp, cash, holdings_value, total_value) VALUES (?, ?, ?, ?)",
            (datetime.now().isoformat(), Config.INITIAL_BALANCE, 0.0, Config.INITIAL_BALANCE)
        )
        
    conn.commit()
    conn.close()

def _ensure_column(cursor, table, column, ddl):
    cursor.execute(f"PRAGMA table_info({table})")
    existing = {row[1] for row in cursor.fetchall()}
    if column not in existing:
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")

def get_portfolio():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM portfolio ORDER BY timestamp DESC LIMIT 1")
    latest = cursor.fetchone()
    
    # Fetch historical value points for charts
    cursor.execute("SELECT timestamp, total_value FROM portfolio ORDER BY timestamp ASC")
    history = [dict(row) for row in cursor.fetchall()]
    
    conn.close()
    
    if latest:
        return {
            "cash": latest["cash"],
            "holdings_value": latest["holdings_value"],
            "total_value": latest["total_value"],
            "history": history
        }
    return {
        "cash": Config.INITIAL_BALANCE,
        "holdings_value": 0.0,
        "total_value": Config.INITIAL_BALANCE,
        "history": []
    }

def save_portfolio_snapshot(cash, holdings_value):
    conn = get_db_connection()
    cursor = conn.cursor()
    total = cash + holdings_value
    cursor.execute(
        "INSERT INTO portfolio (timestamp, cash, holdings_value, total_value) VALUES (?, ?, ?, ?)",
        (datetime.now().isoformat(), cash, holdings_value, total)
    )
    conn.commit()
    conn.close()

def get_positions():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM positions WHERE shares > 0")
    rows = cursor.fetchall()
    conn.close()
    return [dict(row) for row in rows]

def update_position(symbol, shares, average_cost):
    conn = get_db_connection()
    cursor = conn.cursor()
    if shares <= 0:
        cursor.execute("DELETE FROM positions WHERE symbol = ?", (symbol,))
    else:
        cursor.execute(
            "INSERT INTO positions (symbol, shares, average_cost) VALUES (?, ?, ?) "
            "ON CONFLICT(symbol) DO UPDATE SET shares=excluded.shares, average_cost=excluded.average_cost",
            (symbol, shares, average_cost)
        )
    conn.commit()
    conn.close()

def add_order(symbol, side, qty, price, status="FILLED"):
    conn = get_db_connection()
    cursor = conn.cursor()
    timestamp = datetime.now().isoformat()
    
    # 1. Record the order in the orders table
    cursor.execute(
        "INSERT INTO orders (timestamp, symbol, side, qty, price, status) VALUES (?, ?, ?, ?, ?, ?)",
        (timestamp, symbol, side, qty, price, status)
    )
    
    # 2. For simulated trading, we need to manually update the portfolio cash balance
    # if the order is marked as FILLED.
    if status == "FILLED":
        # Fetch the most recent portfolio state to calculate the new balance
        cursor.execute("SELECT cash, holdings_value FROM portfolio ORDER BY timestamp DESC LIMIT 1")
        latest = cursor.fetchone()
        
        if latest:
            current_cash = latest["cash"]
            current_holdings = latest["holdings_value"]
            transaction_cost = qty * price
            
            if side.upper() == "BUY":
                new_cash = current_cash - transaction_cost
                new_holdings = current_holdings + transaction_cost
            else:  # SELL
                new_cash = current_cash + transaction_cost
                new_holdings = max(0, current_holdings - transaction_cost)
            
            # Save the new state as a snapshot so the UI picks it up
            total = new_cash + new_holdings
            cursor.execute(
                "INSERT INTO portfolio (timestamp, cash, holdings_value, total_value) VALUES (?, ?, ?, ?)",
                (timestamp, new_cash, new_holdings, total)
            )

    conn.commit()
    conn.close()

def get_orders(limit=50):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM orders ORDER BY timestamp DESC LIMIT ?", (limit,))
    rows = cursor.fetchall()
    conn.close()
    return [dict(row) for row in rows]

def add_decision(symbol, decision, confidence, sentiment_score, technical_data, reasoning, agent_trace=None, risk_status=None, veto_reason=None):
    conn = get_db_connection()
    cursor = conn.cursor()
    timestamp = datetime.now().isoformat()
    tech_str = json.dumps(technical_data)
    trace_str = json.dumps(agent_trace) if agent_trace is not None else None
    cursor.execute(
        "INSERT INTO decisions (timestamp, symbol, decision, confidence, sentiment_score, technical_data, reasoning, agent_trace, risk_status, veto_reason) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (timestamp, symbol, decision, confidence, sentiment_score, tech_str, reasoning, trace_str, risk_status, veto_reason)
    )
    conn.commit()
    conn.close()

def get_decisions(limit=50):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM decisions ORDER BY timestamp DESC LIMIT ?", (limit,))
    rows = cursor.fetchall()
    conn.close()
    
    result = []
    for r in rows:
        d = dict(r)
        d["technical_data"] = json.loads(d["technical_data"])
        d["agent_trace"] = json.loads(d["agent_trace"]) if d.get("agent_trace") else None
        result.append(d)
    return result

def add_backtest_run(run):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO backtest_runs (timestamp, symbols, period, trades, wins, losses, win_rate, total_return_pct, max_drawdown_pct, average_trade_return_pct, rejected_trades, sharpe_ratio, summary) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            run["timestamp"],
            json.dumps(run["symbols"]),
            run["period"],
            run["trades"],
            run["wins"],
            run["losses"],
            run["win_rate"],
            run["total_return_pct"],
            run["max_drawdown_pct"],
            run["average_trade_return_pct"],
            run["rejected_trades"],
            run.get("sharpe_ratio", 0.0),
            run["summary"],
        )
    )
    run_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return run_id

def get_backtest_runs(limit=10):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM backtest_runs ORDER BY timestamp DESC LIMIT ?", (limit,))
    rows = cursor.fetchall()
    conn.close()
    result = []
    for row in rows:
        item = dict(row)
        item["symbols"] = json.loads(item["symbols"])
        result.append(item)
    return result

def add_log(level, message):
    conn = get_db_connection()
    cursor = conn.cursor()
    timestamp = datetime.now().isoformat()
    cursor.execute(
        "INSERT INTO logs (timestamp, level, message) VALUES (?, ?, ?)",
        (timestamp, level, message)
    )
    conn.commit()
    conn.close()

def get_logs(limit=100):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM logs ORDER BY timestamp DESC LIMIT ?", (limit,))
    rows = cursor.fetchall()
    conn.close()
    return [dict(row) for row in rows]

def clear_logs():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM logs")
    conn.commit()
    conn.close()

def set_agent_state(key, value):
    """Persist autonomous agent memory (value is a JSON string)."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO agent_state (key, value, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
        (key, value, datetime.now().isoformat())
    )
    conn.commit()
    conn.close()

def get_agent_state(key, default=None):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT value FROM agent_state WHERE key = ?", (key,))
    row = cursor.fetchone()
    conn.close()
    return row["value"] if row else default

def reset_simulation(initial_balance=None):
    balance = initial_balance if initial_balance is not None else Config.INITIAL_BALANCE
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM portfolio")
    cursor.execute("DELETE FROM positions")
    cursor.execute("DELETE FROM orders")
    cursor.execute("DELETE FROM decisions")
    cursor.execute("DELETE FROM logs")
    cursor.execute("DELETE FROM agent_state")
    cursor.execute(
        "INSERT INTO portfolio (timestamp, cash, holdings_value, total_value) VALUES (?, ?, ?, ?)",
        (datetime.now().isoformat(), balance, 0.0, balance)
    )
    conn.commit()
    conn.close()
