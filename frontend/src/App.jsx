import React, { useState, useEffect, useCallback } from 'react';
import { 
  Play, 
  Square, 
  Settings, 
  DollarSign, 
  Briefcase, 
  TrendingUp, 
  Activity, 
  Percent, 
  Cpu, 
  RefreshCw,
  Terminal,
  Shield,
  PlayCircle,
  History,
  AlertTriangle
} from 'lucide-react';

import StatCard from './components/StatCard';
import PortfolioChart from './components/PortfolioChart';
import PositionsTable from './components/PositionsTable';
import BrainFeed from './components/BrainFeed';
import OrderHistory from './components/OrderHistory';
import SettingsPanel from './components/SettingsPanel';

const API_BASE = 'http://localhost:8000';

export default function App() {
  const [status, setStatus] = useState('STOPPED');
  const [config, setConfig] = useState(null);
  const [portfolio, setPortfolio] = useState({ cash: 0, holdings_value: 0, total_value: 0, history: [] });
  const [positions, setPositions] = useState([]);
  const [orders, setOrders] = useState([]);
  const [decisions, setDecisions] = useState([]);
  const [isSettingsOpen, setIsSettingsOpen] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [botError, setBotError] = useState(null);
  
  // New States
  const [activeTab, setActiveTab] = useState('live');
  const [risk, setRisk] = useState(null);
  const [backtests, setBacktests] = useState([]);
  const [runningBacktest, setRunningBacktest] = useState(false);

  const tradingModeLabel = config?.has_alpaca_keys
    ? (config?.alpaca_paper ? 'Alpaca Paper' : 'Alpaca Live')
    : 'Simulated';

  // Fetch all dashboard data
  const fetchDashboardData = useCallback(async (showIndicator = false) => {
    if (showIndicator) setRefreshing(true);
    try {
      // 1. Fetch bot status and configurations
      const statusRes = await fetch(`${API_BASE}/api/status`);
      const statusData = await statusRes.json();
      setStatus(statusData.status);
      setConfig(statusData.config);

      // 2. Fetch portfolio stats
      const portRes = await fetch(`${API_BASE}/api/portfolio`);
      const portData = await portRes.json();
      setPortfolio(portData);

      // 3. Fetch active positions
      const posRes = await fetch(`${API_BASE}/api/positions`);
      const posData = await posRes.json();
      setPositions(posData);

      // 4. Fetch orders
      const ordRes = await fetch(`${API_BASE}/api/orders`);
      const ordData = await ordRes.json();
      setOrders(ordData);

      // 5. Fetch AI decisions
      const decRes = await fetch(`${API_BASE}/api/decisions`);
      const decData = await decRes.json();
      setDecisions(decData);

      // 6. Fetch Risk Manager status
      const riskRes = await fetch(`${API_BASE}/api/risk`);
      const riskData = await riskRes.json();
      setRisk(riskData);

      // 7. Fetch Backtests summary
      const btRes = await fetch(`${API_BASE}/api/backtests`);
      const btData = await btRes.json();
      setBacktests(btData);

    } catch (error) {
      console.error("Error fetching dashboard data:", error);
    } finally {
      if (showIndicator) setRefreshing(false);
    }
  }, []);

  // Poll data periodically
  useEffect(() => {
    fetchDashboardData(true);
    const interval = setInterval(() => {
      fetchDashboardData(false);
    }, 5000); // Poll every 5s

    return () => clearInterval(interval);
  }, [fetchDashboardData]);

  // Start / Stop Bot controller
  const toggleBot = async () => {
    const endpoint = status === 'RUNNING' ? 'stop' : 'start';
    setBotError(null);
    try {
      const res = await fetch(`${API_BASE}/api/${endpoint}`, { method: 'POST' });
      if (!res.ok) {
        const errData = await res.json();
        setBotError(errData.detail || 'Bot failed to start.');
        fetchDashboardData(false);
        return;
      }
      fetchDashboardData(true);
    } catch (e) {
      console.error(`Failed to ${endpoint} bot:`, e);
      setBotError('Network error: could not reach the trading backend.');
    }
  };

  // Update configuration
  const handleSaveConfig = async (payload) => {
    try {
      const res = await fetch(`${API_BASE}/api/settings`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      fetchDashboardData(true);
    } catch (e) {
      console.error("Failed to save configuration settings:", e);
    }
  };

  // Reset simulation
  const handleResetSimulation = async () => {
    try {
      const res = await fetch(`${API_BASE}/api/reset`, { method: 'POST' });
      const data = await res.json();
      fetchDashboardData(true);
    } catch (e) {
      console.error("Failed to reset simulation:", e);
    }
  };

  // Run backtesting
  const handleRunBacktest = async () => {
    setRunningBacktest(true);
    try {
      const res = await fetch(`${API_BASE}/api/backtests/run`, { method: 'POST' });
      const data = await res.json();
      fetchDashboardData(true);
    } catch (e) {
      console.error("Failed to execute backtest:", e);
    } finally {
      setRunningBacktest(false);
    }
  };

  // Computations for portfolio metrics
  const initialBalance = config?.initial_balance || 100000;
  const totalValue = portfolio.total_value;
  const totalReturnDollar = totalValue - initialBalance;
  const totalReturnPct = (totalReturnDollar / initialBalance) * 100;

  // Calculate Win Rate based on Stop Loss / Take Profit logs
  const winRate = React.useMemo(() => {
    const tpCount = orders.filter(o => o.status === 'TAKE_PROFIT_TRIGGERED').length;
    const slCount = orders.filter(o => o.status === 'STOP_LOSS_TRIGGERED').length;
    const totalTriggers = tpCount + slCount;
    if (totalTriggers === 0) return 100.0; // Start with 100% baseline if no failures
    return (tpCount / totalTriggers) * 100;
  }, [orders]);

  // Compute number of successful trades
  const totalTrades = orders.filter(o => o.side === 'SELL').length;

  return (
    <div className="app-container">
      {/* Header */}
      <header className="glass-panel dashboard-header">
        <div className="logo-container">
          <div className="logo-glow" style={{ 
            backgroundColor: status === 'RUNNING' ? 'var(--color-green)' : 'var(--color-purple)',
            boxShadow: status === 'RUNNING' ? '0 0 12px 4px var(--color-green-glow)' : '0 0 12px 4px var(--color-purple-glow)'
          }} />
          <span className="logo-text">Aegis Trading Bot</span>
          <span className="badge badge-yellow" style={{ fontSize: '9px', verticalAlign: 'middle' }}>{tradingModeLabel}</span>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
          <span style={{ fontSize: '13px', color: 'var(--text-secondary)' }}>
            AI Engine: {status === 'RUNNING' ? (
              <span className="glow-text-green" style={{ fontWeight: 'bold' }}>ACTIVE</span>
            ) : (
              <span className="glow-text-red" style={{ fontWeight: 'bold' }}>INACTIVE</span>
            )}
          </span>
          
          <button className="btn btn-secondary" onClick={() => fetchDashboardData(true)} disabled={refreshing}>
            <RefreshCw size={14} className={refreshing ? 'animate-spin' : ''} />
          </button>

          <button className="btn btn-secondary" onClick={() => setIsSettingsOpen(true)}>
            <Settings size={14} />
            <span>Settings</span>
          </button>

          <button 
            className={`btn ${status === 'RUNNING' ? 'btn-danger' : 'btn-primary'}`} 
            onClick={toggleBot}
          >
            {status === 'RUNNING' ? (
              <>
                <Square size={14} fill="white" />
                <span>Stop Bot</span>
              </>
            ) : (
              <>
                <Play size={14} fill="white" />
                <span>Start Bot</span>
              </>
            )}
          </button>
        </div>
      </header>

      {/* Bot Error Banner */}
      {botError && (
        <div style={{
          background: 'rgba(239, 68, 68, 0.12)',
          border: '1px solid rgba(239, 68, 68, 0.4)',
          borderRadius: '12px',
          padding: '14px 20px',
          display: 'flex',
          alignItems: 'flex-start',
          justifyContent: 'space-between',
          gap: '16px',
        }}>
          <div style={{ display: 'flex', gap: '12px', alignItems: 'flex-start' }}>
            <AlertTriangle size={20} style={{ color: 'var(--color-red)', flexShrink: 0, marginTop: '2px' }} />
            <div>
              <div style={{ fontWeight: 'bold', color: 'var(--color-red)', marginBottom: '4px', fontSize: '14px' }}>Bot Failed to Start</div>
              <div style={{ color: '#fca5a5', fontSize: '13px', lineHeight: '1.5' }}>{botError}</div>
              {botError.includes('Backtest') && (
                <button
                  onClick={() => { setActiveTab('backtest'); setBotError(null); }}
                  style={{
                    marginTop: '10px',
                    background: 'rgba(239,68,68,0.2)',
                    border: '1px solid rgba(239,68,68,0.5)',
                    borderRadius: '8px',
                    color: '#fca5a5',
                    padding: '6px 14px',
                    fontSize: '12px',
                    cursor: 'pointer',
                    fontWeight: '600'
                  }}
                >
                  → Go to Backtest Lab
                </button>
              )}
            </div>
          </div>
          <button
            onClick={() => setBotError(null)}
            style={{ background: 'none', border: 'none', color: 'var(--color-red)', cursor: 'pointer', fontSize: '18px', lineHeight: 1, padding: '0' }}
            aria-label="Dismiss"
          >✕</button>
        </div>
      )}

      {/* Metrics Row */}
      <section className="stats-row">
        <StatCard 
          title="Portfolio Valuation" 
          value={`$${totalValue.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`}
          change={totalReturnPct}
          isPercent={true}
          icon={DollarSign}
          accentColor="var(--color-purple)"
        />
        <StatCard 
          title="Cash Available" 
          value={`$${portfolio.cash.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`}
          icon={Briefcase}
          accentColor="var(--color-teal)"
        />
        <StatCard 
          title="Win Rate (TP vs SL)" 
          value={`${winRate.toFixed(1)}%`}
          icon={Percent}
          accentColor="var(--color-green)"
        />
        <StatCard 
          title="Total Closed Trades" 
          value={totalTrades.toString()}
          icon={Activity}
          accentColor="var(--color-yellow)"
        />
      </section>

      {/* Risk Guard Widget */}
      {risk && (
        <section className="glass-panel" style={{ padding: '16px 24px', display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '16px' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
            <div style={{ 
              display: 'flex', 
              alignItems: 'center', 
              justifyContent: 'center', 
              width: '36px', 
              height: '36px', 
              borderRadius: '10px', 
              background: 'rgba(20, 184, 166, 0.1)', 
              color: 'var(--color-teal)' 
            }}>
              <Shield size={20} />
            </div>
            <div>
              <div style={{ fontSize: '14px', fontWeight: 'bold' }}>Deterministic Risk Guard</div>
              <div style={{ fontSize: '11px', color: 'var(--text-secondary)' }}>
                Exposure limit: 85% | Single Position Max: 20% | Max Open Positions: 8
              </div>
            </div>
          </div>
          
          <div style={{ display: 'flex', gap: '24px', flexWrap: 'wrap' }}>
            <div>
              <div style={{ fontSize: '11px', color: 'var(--text-muted)' }}>PORTFOLIO EXPOSURE</div>
              <div style={{ fontSize: '15px', fontWeight: 'bold', color: risk.exposure_pct > 0.70 ? 'var(--color-yellow)' : 'white' }}>
                {(risk.exposure_pct * 100).toFixed(1)}%
              </div>
            </div>
            <div>
              <div style={{ fontSize: '11px', color: 'var(--text-muted)' }}>DAILY DRAWDOWN</div>
              <div style={{ fontSize: '15px', fontWeight: 'bold', color: risk.daily_loss_pct > 0.02 ? 'var(--color-red)' : 'white' }}>
                {(risk.daily_loss_pct * 100).toFixed(2)}%
              </div>
            </div>
            <div>
              <div style={{ fontSize: '11px', color: 'var(--text-muted)' }}>LOSS GUARD LIMIT</div>
              <div style={{ fontSize: '15px', fontWeight: 'bold', display: 'flex', alignItems: 'center', gap: '6px' }}>
                <span>3.0%</span>
                <span className={`badge ${risk.daily_loss_guard_active ? 'badge-red' : 'badge-green'}`} style={{ fontSize: '9px', padding: '2px 6px' }}>
                  {risk.daily_loss_guard_active ? 'ACTIVE' : 'SAFE'}
                </span>
              </div>
            </div>
            <div>
              <div style={{ fontSize: '11px', color: 'var(--text-muted)' }}>TRADE COOLDOWN</div>
              <div style={{ fontSize: '15px', fontWeight: 'bold' }}>{risk.cooldown_minutes} min</div>
            </div>
            <div>
              <div style={{ fontSize: '11px', color: 'var(--text-muted)' }}>VETOED TRADES</div>
              <div style={{ fontSize: '15px', fontWeight: 'bold', color: 'var(--color-yellow)' }}>
                {decisions.filter(d => d.risk_status === 'REJECTED').length}
              </div>
            </div>
          </div>
        </section>
      )}

      {/* View Tabs */}
      <div style={{ display: 'flex', gap: '8px', borderBottom: '1px solid rgba(255,255,255,0.05)', paddingBottom: '8px' }}>
        <button 
          className={`btn ${activeTab === 'live' ? 'btn-primary' : 'btn-secondary'}`} 
          onClick={() => setActiveTab('live')}
          style={{ padding: '8px 16px', borderRadius: '8px' }}
        >
          <Activity size={14} />
          <span>Live Operations</span>
        </button>
        <button 
          className={`btn ${activeTab === 'backtest' ? 'btn-primary' : 'btn-secondary'}`} 
          onClick={() => setActiveTab('backtest')}
          style={{ padding: '8px 16px', borderRadius: '8px' }}
        >
          <PlayCircle size={14} />
          <span>Backtest Lab</span>
        </button>
      </div>

      {/* Main Grid (Live) */}
      {activeTab === 'live' && (
        <div className="dashboard-grid">
          {/* Chart Column */}
          <div className="col-8 glass-panel" style={{ padding: '24px' }}>
            <h2>
              <TrendingUp size={18} style={{ color: 'var(--color-purple)' }} />
              <span>Equity Growth Curve</span>
            </h2>
            <PortfolioChart history={portfolio.history} />
          </div>

          {/* Positions Column */}
          <div className="col-4 glass-panel" style={{ padding: '24px', display: 'flex', flexDirection: 'column' }}>
            <h2>
              <Briefcase size={18} style={{ color: 'var(--color-teal)' }} />
              <span>Active Holdings</span>
            </h2>
            <PositionsTable positions={positions} />
          </div>

          {/* Brain Feed Column */}
          <div className="col-8 glass-panel" style={{ padding: '0', overflow: 'hidden' }}>
            <BrainFeed decisions={decisions} />
          </div>

          {/* Orders Column */}
          <div className="col-4 glass-panel" style={{ padding: '24px' }}>
            <h2>
              <Terminal size={18} style={{ color: 'var(--color-yellow)' }} />
              <span>Trade Order Logs</span>
            </h2>
            <OrderHistory orders={orders} />
          </div>
        </div>
      )}

      {/* Backtesting View */}
      {activeTab === 'backtest' && (
        <div className="dashboard-grid">
          {/* Backtest Controller */}
          <div className="col-4 glass-panel" style={{ padding: '24px' }}>
            <h2>
              <PlayCircle size={18} style={{ color: 'var(--color-teal)' }} />
              <span>Configure Backtest</span>
            </h2>
            
            <div style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
              <div className="form-group" style={{ margin: 0 }}>
                <label>Backtest Targets</label>
                <input 
                  type="text" 
                  disabled 
                  value={config?.trading_symbols?.join(', ') || ''} 
                  style={{ background: 'rgba(255,255,255,0.02)', borderColor: 'rgba(255,255,255,0.05)', color: 'var(--text-secondary)' }}
                />
                <span style={{ fontSize: '11px', color: 'var(--text-muted)' }}>
                  Uses the current assets configured in settings.
                </span>
              </div>

              <div className="form-group" style={{ margin: 0 }}>
                <label>History Replay Window</label>
                <select disabled style={{ background: 'rgba(255,255,255,0.02)', borderColor: 'rgba(255,255,255,0.05)', color: 'var(--text-secondary)' }}>
                  <option>Past 3 Months (Daily Bars)</option>
                </select>
              </div>

              <button 
                className="btn btn-primary" 
                style={{ width: '100%', justifyContent: 'center', marginTop: '12px' }}
                onClick={handleRunBacktest}
                disabled={runningBacktest}
              >
                <PlayCircle size={16} />
                <span>{runningBacktest ? 'Running Replay...' : 'Execute Historical Replay'}</span>
              </button>
            </div>
          </div>

          {/* Backtest Runs History */}
          <div className="col-8 glass-panel" style={{ padding: '24px' }}>
            <h2>
              <History size={18} style={{ color: 'var(--color-purple)' }} />
              <span>Historical Runs Summary</span>
            </h2>

            {backtests.length === 0 ? (
              <div style={{ color: 'var(--text-muted)', textAlign: 'center', padding: '60px 0' }}>
                No backtest runs recorded yet. Execute a replay on the left to generate metrics.
              </div>
            ) : (
              <div className="table-container">
                <table>
                  <thead>
                    <tr>
                      <th>Timestamp</th>
                      <th>Symbols</th>
                      <th>Trades</th>
                      <th>Win Rate</th>
                      <th>Total Return</th>
                      <th>Max Drawdown</th>
                      <th>Verdict</th>
                    </tr>
                  </thead>
                  <tbody>
                    {backtests.map((bt) => {
                      const isPass = bt.win_rate >= 45 && bt.max_drawdown_pct <= 20;
                      return (
                        <tr key={bt.id}>
                          <td style={{ fontSize: '12px', color: 'var(--text-secondary)' }}>
                            {new Date(bt.timestamp).toLocaleString([], { dateStyle: 'short', timeStyle: 'short' })}
                          </td>
                          <td style={{ fontSize: '12px', fontWeight: 'bold', color: '#c084fc' }}>
                            {bt.symbols?.join(', ')}
                          </td>
                          <td>{bt.trades}</td>
                          <td style={{ color: bt.win_rate >= 50 ? 'var(--color-green)' : 'white' }}>
                            {bt.win_rate.toFixed(1)}%
                          </td>
                          <td style={{ color: bt.total_return_pct >= 0 ? 'var(--color-green)' : 'var(--color-red)', fontWeight: 'bold' }}>
                            {bt.total_return_pct >= 0 ? '+' : ''}{bt.total_return_pct.toFixed(2)}%
                          </td>
                          <td style={{ color: bt.max_drawdown_pct > 20 ? 'var(--color-red)' : 'white' }}>
                            {bt.max_drawdown_pct.toFixed(2)}%
                          </td>
                          <td>
                            <span className={`badge ${isPass ? 'badge-green' : 'badge-red'}`} style={{ fontSize: '9px' }}>
                              {isPass ? 'PASSED' : 'FAILED'}
                            </span>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Settings Modal */}
      <SettingsPanel 
        isOpen={isSettingsOpen}
        onClose={() => setIsSettingsOpen(false)}
        currentConfig={config}
        onSave={handleSaveConfig}
        onReset={handleResetSimulation}
      />
    </div>
  );
}
